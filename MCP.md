# Intellign MCP Server Guide

The MCP server lets any MCP-compatible client (Claude Desktop, Claude.ai
connectors, agents built on the MCP SDK) discover and call Intellign's
optimization engine as tools. It ships inside the SDK package and is a thin
wrapper over the same public API.

## Install & run

```bash
pip install "intellign[mcp]"

# stdio (desktop clients spawn it):
INTELLIGN_API_KEY=ik_live_... intellign-mcp

# Streamable HTTP (remote / hosted):
INTELLIGN_API_KEY=ik_live_... intellign-mcp --transport http --port 8001
# → MCP endpoint at http://host:8001/mcp
```

Environment:

| var | required | default |
|---|---|---|
| `INTELLIGN_API_KEY` | yes | — |
| `INTELLIGN_BASE_URL` | no | `https://api.intellign.ai` |

## Claude Desktop

`claude_desktop_config.json` (see `examples/mcp/`):

```json
{
  "mcpServers": {
    "intellign": {
      "command": "intellign-mcp",
      "env": {"INTELLIGN_API_KEY": "ik_live_..."}
    }
  }
}
```

If `intellign-mcp` isn't on Claude Desktop's PATH, use the absolute path to
the console script (e.g. `~/.venvs/tools/bin/intellign-mcp`).

## Tools

| tool | arguments | returns |
|---|---|---|
| `create_problem` | `spec: dict` (ProblemSpec v1) | `{problem_id}` or `{error}` with the validation detail |
| `solve_problem` | `problem_id`, `wait=true`, `timeout_s=60` | with wait: `{job_id, assignments, metrics, best_fitness}`; without: `{job_id}`; on timeout: `{job_id, status: "running", note}` |
| `get_status` | `job_id` | `{job_id, status, progress}` |
| `get_result` | `job_id` | `{assignments, metrics, best_fitness}` |
| `list_templates` | — | `{templates: [...]}` |
| `get_template` | `name` | `{name, title, description, spec}` |

Design notes for LLM callers:
- Tools return `{"error": ...}` dicts instead of raising, so the model can
  read the failure and self-correct (e.g. fix a bad constraint expression).
- The intended flow for models is `get_template` → edit → `create_problem`
  → `solve_problem`; templates dramatically improve spec-construction
  reliability vs writing a spec from scratch.
- Long solves: call `solve_problem` with `wait=false`, then poll
  `get_status`, fetch with `get_result`.

## Resources

| URI | content |
|---|---|
| `intellign://schema/spec` | full JSON schema of ProblemSpec v1 |
| `intellign://capabilities` | live objective catalog, constraint grammar, solvers, limits (proxied from the API) |

Point models at `intellign://schema/spec` before free-form spec construction.

## Transports

One codebase, two transports:

- **stdio** — spawned per client session; right for desktop installs and
  local agents. State: none (every tool call is an independent API call).
- **Streamable HTTP** — a single hosted process at `/mcp`; right for
  claude.ai connectors, shared team deployments, and remote agents. Put it
  behind TLS in production. The API key is currently the server's own
  (env var) — per-user keys/OAuth is a roadmap item; until then treat a
  hosted deployment as a single-tenant integration.

## Verifying an install

```bash
# stdio smoke: boots and idles without traceback
INTELLIGN_API_KEY=ik_test_... timeout 3 intellign-mcp; echo $?   # 124 = ran until timeout, good

# HTTP smoke with the MCP python client:
python - << 'EOF'
import asyncio
from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client

async def main():
    async with streamablehttp_client("http://127.0.0.1:8001/mcp") as (r, w, _):
        async with ClientSession(r, w) as s:
            await s.initialize()
            print([t.name for t in (await s.list_tools()).tools])

asyncio.run(main())
EOF
```

Example prompts that exercise each tool: `examples/mcp/example_prompts.md`.

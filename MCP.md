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
| `INTELLIGN_API_KEY` | stdio: yes · http: leave UNSET (see Auth) | — |
| `INTELLIGN_BASE_URL` | no | `https://api.intellign.ai` |

## Auth

- **stdio** — single-tenant: the env key is used for every call.
- **Streamable HTTP** — multi-tenant: each request's
  `Authorization: Bearer ik_...` header is forwarded to the Intellign API,
  so quota/rate limits/data scoping apply per caller. If no header is
  present the env key is the fallback — on a public deployment leave
  `INTELLIGN_API_KEY` unset so anonymous callers fail cleanly instead of
  riding a shared key. Hosted deployment guide: `DEPLOYMENT.md`.
- **Sign-in for Claude web and desktop** (`intellign/mcp/oauth.py`) — custom
  connectors cannot send headers, so the HTTP server also speaks the MCP
  authorization flow (OAuth 2.1, dynamic registration, PKCE). A request with
  no key gets `401` pointing at `/.well-known/oauth-protected-resource/mcp`;
  Claude registers, opens `/connect`, the person pastes an API key once (it is
  checked against the API), and Claude receives sealed tokens (7-day access,
  1-year refresh) that carry the key. Nothing is stored but in-memory client
  registrations; a client lost in a restart is recognised again by its Claude
  callback. `Bearer ik_...` still works directly.
  Env: `INTELLIGN_MCP_SECRET` (set it and keep it — tokens are sealed with
  it; unset means everyone reconnects after a restart),
  `INTELLIGN_MCP_PUBLIC_URL` (default `https://mcp.intellign.ai`),
  `INTELLIGN_MCP_OAUTH=0` to turn sign-in off,
  `INTELLIGN_MCP_OAUTH_CALLBACKS` (extra allowed callbacks, comma-separated),
  `INTELLIGN_MCP_LOG_LEVEL` (default `WARNING`; the library logs every request
  at INFO, which Railway shows as errors). A `400` on `/mcp` is now logged
  with its reason.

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
| `solve_problem` | `problem_id`, `wait=true`, `timeout_s=60` | with wait: `{job_id, assignments, metrics, best_fitness, routes, arrivals}`; without: `{job_id}`; on timeout: `{job_id, status: "running", note}` |
| `get_status` | `job_id` | `{job_id, status, progress}` |
| `get_result` | `job_id` | `{assignments, metrics, best_fitness, routes, arrivals}` |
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
  shared team deployments and remote agents. Multi-tenant via per-request
  Bearer headers (see Auth); run with `--stateless` for >1 replica, bind
  `--host 0.0.0.0` in containers, probe `/health` for liveness. Full
  production directives: `DEPLOYMENT.md`. OAuth for claude.ai's connector
  directory is a separate roadmap item.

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

# Deploying the MCP server at mcp.intellign.ai

Directives for running `intellign-mcp` as a hosted Streamable HTTP service.
Written for Railway (the existing Intellign infra); the shape is identical on
Fly/Render/any container host.

## 0. What you are deploying

One stateless container running:

```
intellign-mcp --transport http --host 0.0.0.0 --port $PORT --stateless
```

- MCP endpoint: `https://mcp.intellign.ai/mcp`
- Liveness: `https://mcp.intellign.ai/health` → `{"status": "ok"}`
- **Auth is multi-tenant**: each MCP request carries the caller's own
  `Authorization: Bearer ik_live_.../ik_test_...` header; the server forwards
  it to the public API, so quota, rate limits, sandbox caps, and data scoping
  all apply per caller key. The server itself holds NO Intellign key.
  (`INTELLIGN_API_KEY` env, if set, becomes a fallback for header-less
  clients — do NOT set it on the public deployment; that would let anonymous
  callers ride one shared key.)

## 1. Container

**Use the `Dockerfile` at the repo root — not Railpack/Nixpacks with a custom
`pip install` build command.** Railpack installs into a build-stage
environment whose script bin dir is not on the runtime PATH, so the service
dies with `intellign-mcp: command not found`. The Dockerfile installs into
the image's system Python where `/usr/local/bin/intellign-mcp` is always on
PATH. (Emergency fallback if you must stay on Railpack: start command
`python -m intellign.mcp --transport http --host 0.0.0.0 --port $PORT --stateless`.)

Repo `Dockerfile` (already present):

```dockerfile
FROM python:3.12-slim

# Install from PyPI once published; until then: COPY . /app && pip install /app[mcp]
RUN pip install --no-cache-dir "intellign[mcp]"

ENV PORT=8001
EXPOSE 8001

# --stateless: no in-process session affinity → safe to run >1 replica
CMD intellign-mcp --transport http --host 0.0.0.0 --port ${PORT} --stateless
```

Pin the version in production: `pip install "intellign[mcp]==0.1.0"`.

## 2. Railway service

1. Same Railway project as the API. **New Service → Deploy from repo**
   (this repo, Dockerfile builder) or **Docker image** once you publish one.
2. Variables:
   - `INTELLIGN_BASE_URL` — the API's URL. Use **Railway private networking**
     (`http://<api-service>.railway.internal:<port>`) so MCP→API hops skip
     the public internet; fall back to `https://api.intellign.ai` if the API
     lives elsewhere.
   - Do NOT set `INTELLIGN_API_KEY` (see §0).
3. Settings → Networking:
   - Health check path: `/health`.
   - Public networking on; note the generated domain.
4. Settings → Domains → Custom Domain: `mcp.intellign.ai`. Railway shows the
   CNAME target; create `CNAME mcp → <target>` at your DNS. TLS is issued
   automatically once DNS propagates.
5. Replicas: 1 is plenty to start (the service is a thin proxy; the API does
   the work). `--stateless` already makes >1 replica safe — no sticky
   sessions needed.

## 3. Post-deploy verification

```bash
# 1. Liveness
curl https://mcp.intellign.ai/health
# → {"status":"ok","service":"intellign-mcp"}

# 2. Full MCP handshake + solve with a real key
python - << 'EOF'
import asyncio, json
from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client

async def main():
    headers = {"Authorization": "Bearer ik_test_YOUR_KEY"}
    async with streamablehttp_client("https://mcp.intellign.ai/mcp",
                                     headers=headers) as (r, w, _):
        async with ClientSession(r, w) as s:
            await s.initialize()
            print([t.name for t in (await s.list_tools()).tools])
            out = await s.call_tool("list_templates", {})
            print(json.loads(out.content[0].text)["templates"][0]["name"])

asyncio.run(main())
EOF

# 3. Missing key must fail cleanly (tool returns an error dict, not a crash)
#    — same probe without the header; expect "No Intellign API key" in output.
```

The same three checks, run against localhost, exist as
`tests/test_mcp_server.py` + the probe scripts used during development.

## 4. Connecting clients

**Claude Code / MCP-capable agents (header auth — preferred):**

```bash
claude mcp add --transport http intellign https://mcp.intellign.ai/mcp \
  --header "Authorization: Bearer ik_live_..."
```

**Claude Desktop** (no native header support for remote servers yet) — bridge
via `mcp-remote`:

```json
{
  "mcpServers": {
    "intellign": {
      "command": "npx",
      "args": ["-y", "mcp-remote", "https://mcp.intellign.ai/mcp",
               "--header", "Authorization: Bearer ${INTELLIGN_API_KEY}"],
      "env": {"INTELLIGN_API_KEY": "ik_live_..."}
    }
  }
}
```

(Local stdio remains the zero-infra alternative: `pip install "intellign[mcp]"`
+ `intellign-mcp` with the env key — see MCP.md.)

**Claude.ai web connectors:** the connector directory currently expects
OAuth or no-auth for remote servers. Header-key auth works for API/SDK/CLI
clients today; full OAuth (authorization server + dynamic client
registration) is the known follow-up before listing mcp.intellign.ai as a
public claude.ai connector. Track as a separate work item.

## 5. Security & ops notes

- **TLS only.** Railway custom domains are TLS-terminated by default; never
  expose the plain HTTP port publicly (keys travel in headers).
- **No key logging.** The server never logs Authorization headers; keep it
  that way in any middleware you add. Client instances are cached by
  sha256(key) — raw keys are not retained beyond the httpx client's header.
- **Rate limiting / quotas** are enforced by the API per caller key
  (free 30/min, pro 120, enterprise 600) — the MCP layer adds none, so a
  noisy tenant cannot exhaust other tenants beyond API limits.
- **Capacity:** each in-flight tool call holds one outbound HTTP request;
  `solve_problem(wait=true)` polls every 2 s up to `timeout_s`. Default
  worker handles hundreds of concurrent sessions; scale replicas before
  tuning anything else.
- **Upgrades:** bump the pinned package version, redeploy; the service is
  stateless so rolling deploys are safe. Verify with §3 after every deploy.
- **Monitoring:** alert on `/health` non-200 and on Railway restart loops;
  API-side, MCP-originated traffic is visible by key + `User-Agent:
  intellign-python/<version>`.

## 6. Checklist

- [ ] Package published to PyPI (or Dockerfile switched to `COPY .` install)
- [ ] Railway service up, health check green
- [ ] `INTELLIGN_BASE_URL` points at the API (private networking if co-located)
- [ ] `INTELLIGN_API_KEY` NOT set on the service
- [ ] DNS CNAME `mcp.intellign.ai` → Railway domain, TLS active
- [ ] §3 verification: health + authed tool call + clean unauthed failure
- [ ] Client docs updated with the production URL (README.md, MCP.md already
      reference `mcp.intellign.ai` patterns)

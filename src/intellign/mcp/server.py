"""
Intellign MCP server — wraps the SDK AsyncClient, exposes solve tools to any
MCP client. Two transports from one codebase:
  stdio:  intellign-mcp                      (desktop / local; key from env)
  http:   intellign-mcp --transport http     (remote, Streamable HTTP)

Auth model:
  - HTTP transport is MULTI-TENANT: each request's `Authorization: Bearer
    ik_...` header selects the caller's Intellign API key. The env key, if
    set, is only a fallback for clients that cannot send headers.
  - stdio is single-tenant: INTELLIGN_API_KEY env var.

Env: INTELLIGN_API_KEY (required for stdio; optional fallback for http),
     INTELLIGN_BASE_URL (default https://api.intellign.ai).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from typing import Any, Dict, Optional

from mcp.server.fastmcp import Context, FastMCP
from mcp.server.transport_security import TransportSecuritySettings
from pydantic import ValidationError

from intellign.client import AsyncClient
from intellign.errors import IntelligError
from intellign.job import AsyncJob
from intellign.mcp.plans import PlanGateway, plan_summary
from intellign.mcp.plans import error_out as plan_error
from intellign.spec import ProblemSpec

# The MCP SDK's DNS-rebinding protection only allows localhost Hosts by
# default, which 421s every request on a public domain. Allow the deployment
# host(s) via env; localhost stays allowed for probes and local runs.
_DEFAULT_ALLOWED_HOSTS = "mcp.intellign.ai,mcp.intellign.ai:443,localhost:*,127.0.0.1:*"
_allowed_hosts = [
    h.strip() for h in
    os.environ.get("INTELLIGN_MCP_ALLOWED_HOSTS", _DEFAULT_ALLOWED_HOSTS).split(",")
    if h.strip()
]

mcp = FastMCP(
    "intellign",
    transport_security=TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=_allowed_hosts,
        allowed_origins=[f"https://{h}" for h in _allowed_hosts if "*" not in h]
        + ["http://localhost:*", "http://127.0.0.1:*"],
    ),
)

# One AsyncClient per distinct API key (bounded; keys hashed, never stored raw).
_clients: Dict[str, AsyncClient] = {}
_MAX_CLIENTS = 256

# Kept for tests / backwards compatibility with the env-only mode.
_client_instance: Optional[AsyncClient] = None


def _base_url() -> str:
    url = os.environ.get("INTELLIGN_BASE_URL", "https://api.intellign.ai").strip()
    # Tolerate scheme-less values (e.g. Railway private hostnames like
    # "backend.railway.internal:8080") — httpx requires an explicit scheme.
    if not url.startswith(("http://", "https://")):
        url = ("http://" if (".internal" in url or url.startswith(("localhost", "127.0.0.1")))
               else "https://") + url
    return url


def _key_from_ctx(ctx: Optional[Context]) -> Optional[str]:
    """Extract the caller's Bearer key from the HTTP request, if any."""
    try:
        request = ctx.request_context.request  # Starlette Request under streamable HTTP
        auth = request.headers.get("authorization") or ""
        scheme, _, token = auth.partition(" ")
        if scheme.lower() == "bearer" and token:
            return token.strip()
    except AttributeError:
        pass  # stdio transport or no request in scope
    return None


def _client(ctx: Optional[Context] = None) -> AsyncClient:
    global _client_instance
    api_key = None
    if ctx is not None:
        api_key = _key_from_ctx(ctx)
    if api_key is None:
        api_key = os.environ.get("INTELLIGN_API_KEY")
    if not api_key:
        raise RuntimeError(
            "No Intellign API key: send 'Authorization: Bearer ik_...' with the "
            "request (HTTP transport) or set INTELLIGN_API_KEY (stdio)."
        )

    digest = hashlib.sha256(api_key.encode()).hexdigest()
    cached = _clients.get(digest)
    if cached is not None:
        return cached
    if len(_clients) >= _MAX_CLIENTS:
        _clients.clear()  # simplest bound; clients are cheap to rebuild
    client = AsyncClient(api_key=api_key, base_url=_base_url())
    _clients[digest] = client
    _client_instance = client
    return client


def _err(exc: Exception) -> Dict[str, Any]:
    if isinstance(exc, IntelligError):
        return {"error": str(exc), "code": exc.code, "request_id": exc.request_id}
    return {"error": str(exc)}


@mcp.tool()
async def create_problem(spec: dict, ctx: Context = None) -> Dict[str, Any]:
    """Register a structured optimization problem (ProblemSpec v1).

    Read intellign://schema/spec for the exact format, or start from a
    template via get_template. Returns a problem_id to pass to solve_problem.
    """
    try:
        validated = ProblemSpec.model_validate(spec)
    except ValidationError as exc:
        return {"error": f"Invalid spec: {exc}"}
    try:
        problem_id = await _client(ctx).create_problem(validated)
        return {"problem_id": problem_id}
    except Exception as exc:
        return _err(exc)


@mcp.tool()
async def solve_problem(problem_id: str, wait: bool = True,
                        timeout_s: int = 60, ctx: Context = None) -> Dict[str, Any]:
    """Solve a registered problem. With wait=True (default) blocks up to
    timeout_s and returns the solution; otherwise returns a job_id to poll
    via get_status / get_result."""
    try:
        job = await _client(ctx).solve_problem(problem_id)
    except Exception as exc:
        return _err(exc)
    if not wait:
        return {"job_id": job.id}
    try:
        result = await job.wait(timeout=timeout_s, poll_interval=2.0)
        return {"job_id": job.id, "assignments": result.assignments,
                "metrics": result.metrics, "best_fitness": result.best_fitness,
                # Order and timing: a routing solve answers "in what sequence"
                # and "by when", which `assignments` alone cannot express.
                "routes": result.routes, "arrivals": result.arrivals}
    except TimeoutError:
        return {"job_id": job.id, "status": "running",
                "note": f"Not finished within {timeout_s}s — poll get_status."}
    except Exception as exc:
        return _err(exc)


@mcp.tool()
async def get_status(job_id: str, ctx: Context = None) -> Dict[str, Any]:
    """Check progress of a solve job."""
    try:
        return (await _client(ctx)._request("GET", f"/jobs/{job_id}")).json()
    except Exception as exc:
        return _err(exc)


@mcp.tool()
async def get_result(job_id: str, ctx: Context = None) -> Dict[str, Any]:
    """Fetch the solution of a completed job."""
    try:
        result = await AsyncJob(_client(ctx), job_id).result()
        return {"assignments": result.assignments, "metrics": result.metrics,
                "best_fitness": result.best_fitness,
                "routes": result.routes, "arrivals": result.arrivals}
    except Exception as exc:
        return _err(exc)


@mcp.tool()
async def list_templates(ctx: Context = None) -> Dict[str, Any]:
    """List named starter problem templates."""
    try:
        return {"templates": await _client(ctx).templates()}
    except Exception as exc:
        return _err(exc)


@mcp.tool()
async def get_template(name: str, ctx: Context = None) -> Dict[str, Any]:
    """Fetch a full starter ProblemSpec by template name — edit its rows and
    columns to match your data, then pass it to create_problem."""
    try:
        return await _client(ctx).template(name)
    except Exception as exc:
        return _err(exc)


# ---- the plan flow (/v1/plans): words in, sample or real data, preview or full solve, the answer ----------------
def _plan_key(ctx: Optional[Context]) -> str:
    key = (_key_from_ctx(ctx) if ctx is not None else None) or os.environ.get("INTELLIGN_API_KEY")
    if not key:
        raise RuntimeError("No Intellign API key: send 'Authorization: Bearer ik_...' with the request (HTTP) "
                           "or set INTELLIGN_API_KEY (stdio). The key needs the 'plans' scope.")
    return key


def _assistant(ctx: Optional[Context]) -> str:
    """The assistant's own name and version from its MCP hello ("claude-ai/0.1.0"), for the key owner's log."""
    try:
        info = ctx.session.client_params.clientInfo
        return f"{info.name}/{info.version}" if info.version else info.name
    except AttributeError:
        return ""


def _gateway(ctx: Optional[Context], tool: str) -> PlanGateway:
    return PlanGateway(_base_url(), _plan_key(ctx), client=_assistant(ctx), tool=tool)


@mcp.tool()
async def plan_create(name: str, description: str, ctx: Context = None) -> Dict[str, Any]:
    """Start a plan from the person's own words: who is assigned (people, vehicles, rooms), to what (shifts,
    routes, sites) and the rules. Returns what is still missing. Nothing runs until the person says go
    (pass their words to plan_tell)."""
    try:
        async with _gateway(ctx, "plan_create") as g:
            return plan_summary(await g.create(name, description))
    except Exception as exc:
        return plan_error(exc)


@mcp.tool()
async def plan_tell(plan_id: str, words: str, ctx: Context = None) -> Dict[str, Any]:
    """Pass on what the person said about the plan: answers, a new rule, a correction, or that they want it run
    ("yes, go ahead"). Use their words, never your own: a plan only runs once they have said go."""
    try:
        async with _gateway(ctx, "plan_tell") as g:
            return plan_summary(await g.tell(plan_id, words))
    except Exception as exc:
        return plan_error(exc)


@mcp.tool()
async def plan_get(plan_id: str, ctx: Context = None) -> Dict[str, Any]:
    """The plan as it stands: the rules read so far, what is missing, whether it is ready to run."""
    try:
        async with _gateway(ctx, "plan_get") as g:
            return plan_summary(await g.get(plan_id))
    except Exception as exc:
        return plan_error(exc)


@mcp.tool()
async def plan_sample_data(plan_id: str, ctx: Context = None) -> Dict[str, Any]:
    """Make sample data that fits the plan, to try it before real data is ready. A plan solved on sample data
    can be previewed but never approved."""
    try:
        async with _gateway(ctx, "plan_sample_data") as g:
            return plan_summary(await g.sample_data(plan_id))
    except Exception as exc:
        return plan_error(exc)


@mcp.tool()
async def plan_solve(plan_id: str, preview: bool = True, wait: bool = True, timeout_s: int = 90,
                     ctx: Context = None) -> Dict[str, Any]:
    """Solve the plan. preview=True (default) is free and quick; preview=False is a full run, which counts
    against the plan's monthly runs. With wait=True, returns the answer when done (or the run_id to check later)."""
    try:
        async with _gateway(ctx, "plan_solve") as g:
            run = await g.start(plan_id, preview=preview)
            if wait:
                run = await g.wait(run["id"], timeout_s=max(5, min(timeout_s, 300)))
            out: Dict[str, Any] = {"run_id": run["id"], "status": run["status"], "kind": run["kind"]}
            if run["status"] == "succeeded":
                out["result"] = await g.result(run["id"])
            elif run["status"] == "failed":
                out["error"] = run.get("error")
            else:
                out["note"] = "Still solving: call plan_result with this run_id."
            return out
    except Exception as exc:
        return plan_error(exc)


@mcp.tool()
async def plan_result(run_id: str, ctx: Context = None) -> Dict[str, Any]:
    """The answer of a finished run: who goes where, how well each rule is met, what is broken and why."""
    try:
        async with _gateway(ctx, "plan_result") as g:
            run = await g.run(run_id)
            if run["status"] != "succeeded":
                return {"run_id": run_id, "status": run["status"], "error": run.get("error")}
            return {"run_id": run_id, "status": run["status"], "result": await g.result(run_id)}
    except Exception as exc:
        return plan_error(exc)


@mcp.tool()
async def plan_templates(ctx: Context = None) -> Dict[str, Any]:
    """Ready-made plans (shift rosters, delivery routes, ward staffing, ...): the columns each needs and its rules.
    Start one with plan_from_template, then add data."""
    try:
        async with _gateway(ctx, "plan_templates") as g:
            return {"templates": await g.templates()}
    except Exception as exc:
        return plan_error(exc)


@mcp.tool()
async def plan_from_template(template_id: str, name: str, ctx: Context = None) -> Dict[str, Any]:
    """Start a plan from a template: its rules are already in; add data (or sample data) and solve."""
    try:
        async with _gateway(ctx, "plan_from_template") as g:
            return plan_summary(await g.from_template(template_id, name))
    except Exception as exc:
        return plan_error(exc)


@mcp.resource("intellign://schema/spec")
def spec_schema() -> str:
    """JSON schema of ProblemSpec v1 — the format create_problem accepts."""
    return json.dumps(ProblemSpec.model_json_schema(), indent=2)


@mcp.resource("intellign://capabilities")
async def capabilities() -> str:
    """Live server capabilities: objectives, constraint grammar, solvers, limits."""
    return json.dumps(await _client().capabilities(), indent=2)


@mcp.custom_route("/health", methods=["GET"])
async def health(_request):
    """Liveness probe for load balancers / Railway health checks."""
    from starlette.responses import JSONResponse
    return JSONResponse({"status": "ok", "service": "intellign-mcp"})


_INDEX_HTML = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Intellign MCP Server</title>
<style>
  :root { color-scheme: light dark; }
  body { font-family: ui-sans-serif, system-ui, sans-serif; max-width: 720px;
         margin: 3rem auto; padding: 0 1.25rem; line-height: 1.6; }
  code, pre { font-family: ui-monospace, monospace; background: rgba(127,127,127,.12);
              border-radius: 6px; }
  code { padding: .1em .35em; }
  pre { padding: .75rem 1rem; overflow-x: auto; }
  h1 { margin-bottom: .25rem; }
  .muted { opacity: .7; }
  table { border-collapse: collapse; width: 100%; }
  td, th { text-align: left; padding: .3rem .6rem .3rem 0; vertical-align: top; }
  a { color: inherit; }
</style>
</head>
<body>
<h1>Intellign MCP Server</h1>
<p class="muted">Optimization as tools for LLMs — assignment, scheduling, routing,
allocation, matching. Wraps the <a href="https://intellign.ai">Intellign</a> public API.</p>

<h2>Connect</h2>
<pre>MCP endpoint (Streamable HTTP):  POST /mcp
Authorization: Bearer ik_live_...   (your Intellign API key, per request)</pre>
<p>Claude Code: <code>claude mcp add --transport http intellign {base}/mcp
--header "Authorization: Bearer ik_..."</code></p>

<h2>Tools</h2>
<p>The plan flow (an API key with the <code>plans</code> scope):</p>
<table>
<tr><td><code>plan_create</code> / <code>plan_tell</code></td><td>describe the problem in words; pass on answers and "go"</td></tr>
<tr><td><code>plan_templates</code> / <code>plan_from_template</code></td><td>start from a ready-made plan</td></tr>
<tr><td><code>plan_sample_data</code></td><td>sample data that fits the plan</td></tr>
<tr><td><code>plan_solve</code> / <code>plan_result</code></td><td>preview or full solve, and the explained answer</td></tr>
</table>
<p>Structured problems (ProblemSpec v1):</p>
<table>
<tr><td><code>list_templates</code></td><td>named starter problems</td></tr>
<tr><td><code>get_template</code></td><td>full ProblemSpec to edit</td></tr>
<tr><td><code>create_problem</code></td><td>register a ProblemSpec v1 &rarr; problem_id</td></tr>
<tr><td><code>solve_problem</code></td><td>solve (waits by default) &rarr; assignments</td></tr>
<tr><td><code>get_status</code> / <code>get_result</code></td><td>poll async jobs</td></tr>
</table>

<h2>Resources</h2>
<table>
<tr><td><code>intellign://schema/spec</code></td><td>ProblemSpec JSON schema</td></tr>
<tr><td><code>intellign://capabilities</code></td><td>objectives, constraint grammar, solvers, limits</td></tr>
</table>

<h2>More</h2>
<p><a href="https://github.com/DataBacked-Africa/intellign-python">SDK + docs on GitHub</a>
 &middot; <code>pip install intellign</code>
 &middot; <a href="/health">health</a></p>
</body>
</html>"""


@mcp.custom_route("/", methods=["GET"])
async def index(_request):
    """Human-facing landing page: what this is, how to connect, tool list."""
    from starlette.responses import HTMLResponse
    return HTMLResponse(_INDEX_HTML)


def main() -> None:
    parser = argparse.ArgumentParser(description="Intellign MCP server")
    parser.add_argument("--transport", choices=["stdio", "http"], default="stdio")
    parser.add_argument("--port", type=int, default=8001)
    parser.add_argument("--host", default="127.0.0.1",
                        help="bind address for http transport (0.0.0.0 in containers)")
    parser.add_argument("--stateless", action="store_true",
                        help="stateless streamable HTTP — required for >1 replica")
    args = parser.parse_args()
    if args.transport == "http":
        mcp.settings.host = args.host
        mcp.settings.port = args.port
        if args.stateless:
            mcp.settings.stateless_http = True
        mcp.run(transport="streamable-http")
    else:
        mcp.run(transport="stdio")


if __name__ == "__main__":
    main()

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
import logging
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

# OAuth for clients that cannot send headers (see oauth.py); set up by http_app().
_bridge = None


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
            token = token.strip()
            # A token from the sign-in page (Claude web and desktop) carries the API key inside it.
            return _bridge.api_key_for(token) if _bridge is not None else token
    except AttributeError:
        pass  # stdio transport or no request in scope
    return None


def _client(ctx: Optional[Context] = None, tool: str = "") -> AsyncClient:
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
    client = _clients.get(digest)
    if client is None:
        if len(_clients) >= _MAX_CLIENTS:
            _clients.clear()  # simplest bound; clients are cheap to rebuild
        client = AsyncClient(api_key=api_key, base_url=_base_url())
        _clients[digest] = client
        _client_instance = client
    _label(client, ctx, tool)
    return client


def _label(client: AsyncClient, ctx: Optional[Context], tool: str) -> None:
    """Mark the calls as the MCP server's, with the assistant's name and the tool, so the key owner sees in the
    workspace (Settings, Assistants; a plan's activity) what the assistant did. Best effort: the client is shared
    per key, so two assistants on one key at the same instant may swap labels."""
    http = getattr(client, "_http", None)
    if http is None:
        return
    http.headers["X-Intellign-Channel"] = "mcp"
    assistant = _assistant(ctx) if ctx is not None else ""
    for header, value in (("X-Intellign-Client", assistant), ("X-Intellign-Tool", tool)):
        if value:
            http.headers[header] = value[:80]
        else:
            http.headers.pop(header, None)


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
        problem_id = await _client(ctx, "create_problem").create_problem(validated)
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
        job = await _client(ctx, "solve_problem").solve_problem(problem_id)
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
        return (await _client(ctx, "get_status")._request("GET", f"/jobs/{job_id}")).json()
    except Exception as exc:
        return _err(exc)


@mcp.tool()
async def get_result(job_id: str, ctx: Context = None) -> Dict[str, Any]:
    """Fetch the solution of a completed job."""
    try:
        result = await AsyncJob(_client(ctx, "get_result"), job_id).result()
        return {"assignments": result.assignments, "metrics": result.metrics,
                "best_fitness": result.best_fitness,
                "routes": result.routes, "arrivals": result.arrivals}
    except Exception as exc:
        return _err(exc)


@mcp.tool()
async def list_templates(ctx: Context = None) -> Dict[str, Any]:
    """List named starter problem templates."""
    try:
        return {"templates": await _client(ctx, "list_templates").templates()}
    except Exception as exc:
        return _err(exc)


@mcp.tool()
async def get_template(name: str, ctx: Context = None) -> Dict[str, Any]:
    """Fetch a full starter ProblemSpec by template name — edit its rows and
    columns to match your data, then pass it to create_problem."""
    try:
        return await _client(ctx, "get_template").template(name)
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


_STATIC = os.path.join(os.path.dirname(__file__), "static")
_ICONS = {  # path -> (file, media type); the brand's icon set (docs/brand/logo/icon/intellign)
    "/favicon.ico": ("favicon.ico", "image/x-icon"),
    "/apple-touch-icon.png": ("apple-touch-icon.png", "image/png"),
    "/icon.svg": ("intellign-icon.svg", "image/svg+xml"),
    "/icon-192.png": ("intellign-icon-192.png", "image/png"),
    "/icon-512.png": ("intellign-icon-512.png", "image/png"),
}


def _wordmark() -> str:
    """The plain wordmark (no icon, no full stop), inline so it takes the page's colour."""
    try:
        with open(os.path.join(_STATIC, "intellign-wordmark-maroon.svg"), encoding="utf-8") as f:
            svg = f.read()
    except OSError:
        return "Intellign"
    return svg.replace('fill="#3E0E1A"', 'fill="currentColor"').replace(
        "<svg ", '<svg class="mark" ', 1)


_TOOLS_PLAN = [
    ("plan_create / plan_tell", "describe the problem in words; pass on answers and “go”"),
    ("plan_templates / plan_from_template", "start from a ready-made plan"),
    ("plan_sample_data", "sample data that fits the plan"),
    ("plan_solve / plan_result", "a preview or a full solve, and the explained answer"),
]
_TOOLS_SPEC = [
    ("list_templates / get_template", "named starter problems, as a ProblemSpec to edit"),
    ("create_problem", "register a ProblemSpec v1 and get its problem_id"),
    ("solve_problem", "solve it (waits by default) and get the assignments"),
    ("get_status / get_result", "follow a job that runs in the background"),
]
_RESOURCES = [
    ("intellign://schema/spec", "the ProblemSpec JSON schema"),
    ("intellign://capabilities", "objectives, constraint grammar, solvers, limits"),
]

_PAGE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Intellign MCP server</title>
<meta name="description" content="Intellign as tools for AI assistants: plans, schedules, routes and allocations, proven.">
<link rel="icon" href="/favicon.ico" sizes="any">
<link rel="icon" href="/icon.svg" type="image/svg+xml">
<link rel="apple-touch-icon" href="/apple-touch-icon.png">
<meta name="theme-color" content="#5C1427">
<link rel="preconnect" href="https://fonts.googleapis.com">
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Instrument+Serif&family=Inter+Tight:wght@400;600&family=JetBrains+Mono:wght@500&display=swap">
<style>
  :root {{ --maroon: #5C1427; --deep: #3E0E1A; --rich: #731931; --bone: #F4EFE7; --bone-deep: #E8E0D2; --ink: #14110F;
          --bg: var(--bone); --fg: var(--ink); --line: #D9CFBF; --card: #FFFFFF; --accent: var(--maroon); --mark: var(--deep); }}
  @media (prefers-color-scheme: dark) {{
    :root {{ --bg: var(--deep); --fg: var(--bone); --line: #5A2633; --card: #2E0A14; --accent: var(--bone); --mark: var(--bone); }}
  }}
  * {{ box-sizing: border-box; border-radius: 0; }}
  body {{ margin: 0; background: var(--bg); color: var(--fg); font: 400 16px/1.6 "Inter Tight", system-ui, sans-serif; }}
  main {{ max-width: 760px; margin: 0 auto; padding: 56px 24px 72px; }}
  .mark {{ width: 132px; height: auto; color: var(--mark); display: block; margin-bottom: 40px; }}
  .label {{ font: 500 12px/1 "JetBrains Mono", ui-monospace, monospace; letter-spacing: .14em; text-transform: uppercase;
           color: var(--accent); margin: 44px 0 14px; }}
  h1 {{ font: 400 52px/1.05 "Instrument Serif", Georgia, serif; letter-spacing: -.01em; margin: 0 0 16px; }}
  .lede {{ font-size: 18px; max-width: 600px; opacity: .85; margin: 0; }}
  .card {{ background: var(--card); border: 1px solid var(--line); padding: 18px 20px; margin: 10px 0; }}
  .card b {{ font-weight: 600; }}
  code, pre {{ font: 500 13.5px/1.55 "JetBrains Mono", ui-monospace, monospace; }}
  pre {{ margin: 8px 0 0; white-space: pre-wrap; word-break: break-all; }}
  .endpoint {{ font: 500 15px/1.4 "JetBrains Mono", ui-monospace, monospace; color: var(--accent); }}
  table {{ width: 100%; border-collapse: collapse; }}
  td {{ padding: 10px 12px 10px 0; border-top: 1px solid var(--line); vertical-align: top; font-size: 15px; }}
  td:first-child {{ width: 42%; }}
  td code {{ font-size: 13px; }}
  a {{ color: var(--accent); text-underline-offset: 3px; }}
  footer {{ margin-top: 56px; padding-top: 18px; border-top: 1px solid var(--line); font-size: 14px; opacity: .8; }}
  @media (max-width: 560px) {{ h1 {{ font-size: 40px; }} td:first-child {{ width: auto; }} td {{ display: block; padding: 8px 0 0; border: 0; }}
                               tr {{ display: block; border-top: 1px solid var(--line); padding-bottom: 8px; }} }}
</style>
</head>
<body>
<main>
{wordmark}
<h1>The MCP server</h1>
<p class="lede">Intellign as tools for Claude and any MCP client: describe a plan in plain words, give it data, and get the
best plan, proven, with every rule kept or explained.</p>

<p class="label">Connect</p>
<div class="card">
  <span class="endpoint">{base}/mcp</span>
  <p style="margin:8px 0 0">Streamable HTTP. Send your Intellign API key on every request:
  <code>Authorization: Bearer ik_live_…</code> (create one in Settings, API keys).</p>
</div>
<div class="card"><b>Claude Code</b>
<pre>claude mcp add --transport http intellign {base}/mcp \\
  --header "Authorization: Bearer ik_live_…"</pre></div>
<div class="card"><b>Claude (desktop and web)</b>
<p style="margin:8px 0 0">Settings, Connectors, Add custom connector, with the URL <code>{base}/mcp</code>. Choose
Connect: a page opens where you paste your API key once, then you are sent back to Claude.</p></div>
<div class="card"><b>Any other MCP client</b>
<pre>{{
  "mcpServers": {{
    "intellign": {{
      "url": "{base}/mcp",
      "headers": {{ "Authorization": "Bearer ik_live_…" }}
    }}
  }}
}}</pre></div>

<p class="label">Tools: the plan flow</p>
<p style="margin:0 0 6px;opacity:.8;font-size:15px">An API key with the <code>plans</code> scope.</p>
<table>{plan_rows}</table>

<p class="label">Tools: structured problems</p>
<table>{spec_rows}</table>

<p class="label">Resources</p>
<table>{resource_rows}</table>

<footer><a href="https://intellign.ai">intellign.ai</a> &nbsp;·&nbsp; <code>pip install intellign</code> &nbsp;·&nbsp;
<a href="https://github.com/DataBacked-Africa/intellign-python">SDK and docs</a> &nbsp;·&nbsp; <a href="/health">health</a></footer>
</main>
</body>
</html>"""


def _rows(items) -> str:
    from html import escape
    return "".join(f"<tr><td><code>{escape(a)}</code></td><td>{escape(b)}</td></tr>" for a, b in items)


def landing_page(base: str) -> str:
    """The page at /: what this is and how to connect, with this server's own address filled in."""
    from html import escape
    return _PAGE.format(wordmark=_wordmark(), base=escape(base.rstrip("/")), plan_rows=_rows(_TOOLS_PLAN),
                        spec_rows=_rows(_TOOLS_SPEC), resource_rows=_rows(_RESOURCES))


def _public_base(request) -> str:
    """The address people use: the proxy's scheme and host when there is one (Railway, Cloudflare)."""
    proto = request.headers.get("x-forwarded-proto", request.url.scheme).split(",")[0].strip()
    host = request.headers.get("x-forwarded-host") or request.headers.get("host") or request.url.netloc
    return f"{proto}://{host.split(',')[0].strip()}"


@mcp.custom_route("/", methods=["GET"])
async def index(request):
    """Human-facing landing page: what this is, how to connect, tool list."""
    from starlette.responses import HTMLResponse
    return HTMLResponse(landing_page(_public_base(request)))


def _icon_route(path: str, filename: str, media: str) -> None:
    async def serve(_request):
        from starlette.responses import FileResponse, Response
        full = os.path.join(_STATIC, filename)
        if not os.path.exists(full):
            return Response(status_code=404)
        return FileResponse(full, media_type=media, headers={"Cache-Control": "public, max-age=86400"})
    mcp.custom_route(path, methods=["GET"])(serve)


for _path, (_file, _media) in _ICONS.items():
    _icon_route(_path, _file, _media)


class BrowserToLanding:
    """`/mcp` is for MCP clients: they POST, or GET asking for an event stream, and reach it untouched. A person who
    opens /mcp in a browser (or a link preview, or a plain uptime check) is sent to the page at / instead of seeing a
    raw protocol error."""

    def __init__(self, app, path: str = "/mcp"):
        self.app, self.path = app, path.rstrip("/") or "/mcp"

    async def __call__(self, scope, receive, send):
        if (scope.get("type") == "http" and scope.get("method") in ("GET", "HEAD")
                and scope.get("path", "").rstrip("/") == self.path):
            accept = dict(scope.get("headers") or []).get(b"accept", b"").decode("latin-1").lower()
            if "text/event-stream" not in accept:
                from starlette.responses import RedirectResponse
                await RedirectResponse("/", status_code=307)(scope, receive, send)
                return
        if scope.get("type") == "http" and scope.get("path", "").rstrip("/") == self.path:
            send = _log_bad_requests(scope, send)
        await self.app(scope, receive, send)


def _log_bad_requests(scope, send):
    """Wrap `send` so a 400 from the MCP endpoint is logged with its reason (the library answers 400 for an
    unsupported protocol version, a missing session id or unparseable JSON, and logs none of them)."""
    state = {"status": 0, "body": b""}

    async def wrapped(message):
        if message["type"] == "http.response.start":
            state["status"] = message.get("status", 0)
        elif message["type"] == "http.response.body" and state["status"] == 400 and len(state["body"]) < 600:
            state["body"] += message.get("body", b"")
            if not message.get("more_body"):
                headers = dict(scope.get("headers") or [])
                logging.getLogger("intellign.mcp").warning(
                    "400 on %s %s (protocol %s, accept %s): %s", scope.get("method"), scope.get("path"),
                    headers.get(b"mcp-protocol-version", b"-").decode("latin-1"),
                    headers.get(b"accept", b"-").decode("latin-1")[:80],
                    state["body"][:300].decode("utf-8", "replace"))
        await send(message)
    return wrapped


async def _check_key(api_key: str) -> Optional[str]:
    """Is this API key accepted by Intellign? A message for the person when it is not."""
    from intellign.errors import AuthenticationError
    client = AsyncClient(api_key=api_key, base_url=_base_url())
    try:
        await client.capabilities()
    except AuthenticationError:
        return "Intellign did not accept that key. Check it was copied whole and has not been revoked."
    except Exception as exc:  # noqa: BLE001 -- the API is unreachable: let the person through, the first tool call will say
        logging.getLogger(__name__).warning("Could not check an API key on connect: %s", exc)
    finally:
        await client.aclose()
    return None


@mcp.custom_route("/connect", methods=["GET", "POST"])
async def connect(request):
    """The sign-in step of OAuth: paste an API key, go back to the assistant."""
    from starlette.responses import HTMLResponse, RedirectResponse
    if _bridge is None:
        return HTMLResponse("Sign-in is not enabled on this server.", status_code=404)
    headers = {"Cache-Control": "no-store", "Referrer-Policy": "no-referrer", "X-Frame-Options": "DENY"}
    if request.method == "GET":
        html = _bridge.page(request.query_params.get("req", ""))
        if html is None:
            return HTMLResponse("This sign-in link has expired. Start connecting again from your assistant.",
                                status_code=400, headers=headers)
        return HTMLResponse(html, headers=headers)
    form = await request.form()
    req, key = str(form.get("req", "")), str(form.get("api_key", ""))
    target, problem = await _bridge.complete(req, key)
    if target:
        return RedirectResponse(target, status_code=302, headers=headers)
    html = _bridge.page(req, problem)
    if html is None:
        return HTMLResponse(problem, status_code=400, headers=headers)
    return HTMLResponse(html, status_code=400, headers=headers)


def enable_oauth(base_url: Optional[str] = None, secret: Optional[str] = None) -> None:
    """Turn on the MCP authorization flow: /mcp then answers 401 with a pointer to the sign-in, as Claude (web and
    desktop) expects, and still accepts `Authorization: Bearer ik_...` directly."""
    global _bridge
    from mcp.server.auth.provider import ProviderTokenVerifier
    from mcp.server.auth.settings import (
        AuthSettings,
        ClientRegistrationOptions,
        RevocationOptions,
    )

    from intellign.mcp.oauth import KeyBridge, public_url
    base = (base_url or public_url()).rstrip("/")
    extra = tuple(u.strip() for u in os.environ.get("INTELLIGN_MCP_OAUTH_CALLBACKS", "").split(",") if u.strip())
    _bridge = KeyBridge(base, secret if secret is not None else os.environ.get("INTELLIGN_MCP_SECRET"),
                        check_key=_check_key, extra_callbacks=extra)
    mcp.settings.auth = AuthSettings(
        issuer_url=base, resource_server_url=f"{base}{mcp.settings.streamable_http_path}",
        service_documentation_url=base,
        client_registration_options=ClientRegistrationOptions(enabled=True),
        revocation_options=RevocationOptions(enabled=True), validate_token_resource=False)
    mcp._auth_server_provider = _bridge
    mcp._token_verifier = ProviderTokenVerifier(_bridge)


def http_app():
    """The ASGI app for the HTTP transport: the MCP endpoint at /mcp, the page and icons at /.
    INTELLIGN_MCP_JSON_RESPONSE=1 answers each request with plain JSON, for clients that never accept event streams.
    INTELLIGN_MCP_OAUTH=0 turns off the sign-in flow (then only clients that send a bearer API key can use tools)."""
    if os.environ.get("INTELLIGN_MCP_JSON_RESPONSE", "").strip() == "1":
        mcp.settings.json_response = True
    if os.environ.get("INTELLIGN_MCP_OAUTH", "1").strip() != "0" and _bridge is None:
        enable_oauth()
    return BrowserToLanding(mcp.streamable_http_app(), mcp.settings.streamable_http_path)


def _quiet_protocol_logs() -> None:
    """The MCP library logs every request at INFO ("Processing request of type ...", "Terminating session: None" in
    stateless mode). On stderr those read as errors in Railway. Keep warnings and errors; INTELLIGN_MCP_LOG_LEVEL=DEBUG
    or INFO brings the chatter back."""
    level = os.environ.get("INTELLIGN_MCP_LOG_LEVEL", "WARNING").upper()
    for name in ("mcp.server.streamable_http", "mcp.server.streamable_http_manager", "mcp.server.lowlevel.server"):
        logging.getLogger(name).setLevel(level)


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
        _quiet_protocol_logs()
        import uvicorn
        uvicorn.run(http_app(), host=args.host, port=args.port, proxy_headers=True, forwarded_allow_ips="*")
    else:
        mcp.run(transport="stdio")


if __name__ == "__main__":
    main()

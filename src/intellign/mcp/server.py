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
from pydantic import ValidationError

from intellign.client import AsyncClient
from intellign.errors import IntelligError
from intellign.job import AsyncJob
from intellign.spec import ProblemSpec

mcp = FastMCP("intellign")

# One AsyncClient per distinct API key (bounded; keys hashed, never stored raw).
_clients: Dict[str, AsyncClient] = {}
_MAX_CLIENTS = 256

# Kept for tests / backwards compatibility with the env-only mode.
_client_instance: Optional[AsyncClient] = None


def _base_url() -> str:
    return os.environ.get("INTELLIGN_BASE_URL", "https://api.intellign.ai")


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
                "metrics": result.metrics, "best_fitness": result.best_fitness}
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
                "best_fitness": result.best_fitness}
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

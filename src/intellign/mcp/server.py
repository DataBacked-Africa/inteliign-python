"""
Intellign MCP server — wraps the SDK AsyncClient, exposes solve tools to any
MCP client. Two transports from one codebase:
  stdio:  intellign-mcp                      (desktop / local)
  http:   intellign-mcp --transport http     (remote, Streamable HTTP)
Env: INTELLIGN_API_KEY (required), INTELLIGN_BASE_URL (default prod).
"""
from __future__ import annotations

import argparse
import json
import os
from typing import Any, Dict, Optional

from mcp.server.fastmcp import FastMCP
from pydantic import ValidationError

from intellign.client import AsyncClient
from intellign.errors import IntelligError
from intellign.job import AsyncJob
from intellign.spec import ProblemSpec

mcp = FastMCP("intellign")

_client_instance: Optional[AsyncClient] = None


def _client() -> AsyncClient:
    global _client_instance
    if _client_instance is None:
        api_key = os.environ.get("INTELLIGN_API_KEY")
        if not api_key:
            raise RuntimeError("Set INTELLIGN_API_KEY to use the Intellign MCP server.")
        _client_instance = AsyncClient(
            api_key=api_key,
            base_url=os.environ.get("INTELLIGN_BASE_URL", "https://api.intellign.ai"),
        )
    return _client_instance


def _err(exc: Exception) -> Dict[str, Any]:
    if isinstance(exc, IntelligError):
        return {"error": str(exc), "code": exc.code, "request_id": exc.request_id}
    return {"error": str(exc)}


@mcp.tool()
async def create_problem(spec: dict) -> Dict[str, Any]:
    """Register a structured optimization problem (ProblemSpec v1).

    Read intellign://schema/spec for the exact format, or start from a
    template via get_template. Returns a problem_id to pass to solve_problem.
    """
    try:
        validated = ProblemSpec.model_validate(spec)
    except ValidationError as exc:
        return {"error": f"Invalid spec: {exc}"}
    try:
        problem_id = await _client().create_problem(validated)
        return {"problem_id": problem_id}
    except Exception as exc:
        return _err(exc)


@mcp.tool()
async def solve_problem(problem_id: str, wait: bool = True,
                        timeout_s: int = 60) -> Dict[str, Any]:
    """Solve a registered problem. With wait=True (default) blocks up to
    timeout_s and returns the solution; otherwise returns a job_id to poll
    via get_status / get_result."""
    try:
        job = await _client().solve_problem(problem_id)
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
async def get_status(job_id: str) -> Dict[str, Any]:
    """Check progress of a solve job."""
    try:
        return (await _client()._request("GET", f"/jobs/{job_id}")).json()
    except Exception as exc:
        return _err(exc)


@mcp.tool()
async def get_result(job_id: str) -> Dict[str, Any]:
    """Fetch the solution of a completed job."""
    try:
        result = await AsyncJob(_client(), job_id).result()
        return {"assignments": result.assignments, "metrics": result.metrics,
                "best_fitness": result.best_fitness}
    except Exception as exc:
        return _err(exc)


@mcp.tool()
async def list_templates() -> Dict[str, Any]:
    """List named starter problem templates."""
    try:
        return {"templates": await _client().templates()}
    except Exception as exc:
        return _err(exc)


@mcp.tool()
async def get_template(name: str) -> Dict[str, Any]:
    """Fetch a full starter ProblemSpec by template name — edit its rows and
    columns to match your data, then pass it to create_problem."""
    try:
        return await _client().template(name)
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


def main() -> None:
    parser = argparse.ArgumentParser(description="Intellign MCP server")
    parser.add_argument("--transport", choices=["stdio", "http"], default="stdio")
    parser.add_argument("--port", type=int, default=8001)
    args = parser.parse_args()
    if args.transport == "http":
        mcp.settings.port = args.port
        mcp.run(transport="streamable-http")
    else:
        mcp.run(transport="stdio")


if __name__ == "__main__":
    main()

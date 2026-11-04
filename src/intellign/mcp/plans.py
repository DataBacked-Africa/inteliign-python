"""
MCP tools on the plan flow (`/v1/plans`): describe the problem in words, add
sample data or your own, solve as a preview or in full, read the answer.

Every call carries the caller's API key (`Authorization: ApiKey ...`, a key with
the `plans` scope) and three labels the gateway records in its call log, so the
key's owner can see which assistant ran what:

  X-Intellign-Channel: mcp
  X-Intellign-Client:  the assistant's own name/version from its MCP hello
  X-Intellign-Tool:    the tool that made the call
"""
from __future__ import annotations

import asyncio
import time
from typing import Any, Dict, Optional

import httpx

from intellign._version import __version__

DONE = {"succeeded", "failed", "discarded", "approved"}


class PlanError(Exception):
    def __init__(self, status: int, code: str, message: str, request_id: Optional[str]):
        super().__init__(message)
        self.status, self.code, self.request_id = status, code, request_id


class PlanGateway:
    """A thin client for the plan routes, labelled for the call log."""

    def __init__(self, base_url: str, api_key: str, *, client: str = "", tool: str = "",
                 transport: Optional[httpx.AsyncBaseTransport] = None, timeout: float = 30.0):
        headers = {
            "Authorization": f"ApiKey {api_key}",
            "X-Intellign-Channel": "mcp",
            "User-Agent": f"intellign-mcp/{__version__}",
        }
        if client:
            headers["X-Intellign-Client"] = client[:80]
        if tool:
            headers["X-Intellign-Tool"] = tool[:80]
        self._http = httpx.AsyncClient(base_url=base_url.rstrip("/"), headers=headers, timeout=timeout,
                                       transport=transport, follow_redirects=False)

    async def __aenter__(self) -> "PlanGateway":
        return self

    async def __aexit__(self, *exc) -> None:
        await self._http.aclose()

    async def _call(self, method: str, path: str, **kw) -> Any:
        r = await self._http.request(method, path, **kw)
        if r.status_code >= 400:
            try:
                err = r.json().get("error", {})
            except ValueError:
                err = {}
            raise PlanError(r.status_code, err.get("code", "error"), err.get("message", r.text[:200]),
                            r.headers.get("X-Request-ID"))
        return r.json() if r.content else None

    async def create(self, name: str, description: str) -> Dict[str, Any]:
        plan = await self._call("POST", "/v1/plans", json={"name": name[:120]})
        if description.strip():
            await self._call("POST", f"/v1/plans/{plan['id']}/extract", json={"text": description[:8000]})
            plan = await self.get(plan["id"])
        return plan

    async def tell(self, plan_id: str, words: str) -> Dict[str, Any]:
        await self._call("POST", f"/v1/plans/{plan_id}/extract", json={"text": words[:8000]})
        return await self.get(plan_id)

    async def get(self, plan_id: str) -> Dict[str, Any]:
        return await self._call("GET", f"/v1/plans/{plan_id}")

    async def sample_data(self, plan_id: str) -> Dict[str, Any]:
        return await self._call("POST", f"/v1/plans/{plan_id}/sample-data")

    async def start(self, plan_id: str, *, preview: bool) -> Dict[str, Any]:
        return await self._call("POST", f"/v1/plans/{plan_id}/runs", json={"preview": preview})

    async def run(self, run_id: str) -> Dict[str, Any]:
        return await self._call("GET", f"/v1/plans/runs/{run_id}")

    async def result(self, run_id: str) -> Dict[str, Any]:
        return await self._call("GET", f"/v1/plans/runs/{run_id}/result")

    async def wait(self, run_id: str, *, timeout_s: float, poll_s: float = 2.0) -> Dict[str, Any]:
        deadline = time.monotonic() + timeout_s
        while True:
            run = await self.run(run_id)
            if run["status"] in DONE or time.monotonic() >= deadline:
                return run
            await asyncio.sleep(poll_s)

    async def templates(self) -> Any:
        return await self._call("GET", "/v1/templates")

    async def from_template(self, template_id: str, name: str) -> Dict[str, Any]:
        return await self._call("POST", f"/v1/templates/{template_id}/plans", json={"name": name[:120]})


def plan_summary(plan: Dict[str, Any]) -> Dict[str, Any]:
    """What an assistant needs to decide the next step, without the whole spec."""
    spec = plan.get("spec") or {}
    return {
        "plan_id": plan["id"], "name": plan["name"], "ready_to_run": plan.get("ready_to_run", False),
        "missing": plan.get("missing", []), "current_run_id": plan.get("current_run_id"),
        "resources": (spec.get("resources") or {}).get("name"), "targets": (spec.get("targets") or {}).get("name"),
        "rules": [r.get("text") or r.get("kind") for r in spec.get("rules", []) if isinstance(r, dict)],
        "next": "plan_sample_data or upload data, then plan_solve" if not plan.get("ready_to_run") else "plan_solve",
    }


def error_out(exc: Exception) -> Dict[str, Any]:
    if isinstance(exc, PlanError):
        return {"error": str(exc), "code": exc.code, "status": exc.status, "request_id": exc.request_id}
    if isinstance(exc, httpx.HTTPError):
        return {"error": f"Could not reach Intellign: {type(exc).__name__}"}
    return {"error": str(exc)}

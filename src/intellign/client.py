"""Sync and async clients. Thin HTTP wrappers — no solver logic."""
from __future__ import annotations

import asyncio
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple, Union

import httpx

from intellign._http import MAX_RETRIES, RETRY_STATUS, USER_AGENT, backoff_delay, raise_for_error
from intellign.builders import Problem
from intellign.job import AsyncJob, Job
from intellign.spec import ProblemSpec

_PREFIX = "/api/public/v1"
SpecLike = Union[ProblemSpec, Problem]


def _to_spec(spec: SpecLike) -> ProblemSpec:
    return spec.build() if isinstance(spec, Problem) else spec


def _headers(api_key: str) -> Dict[str, str]:
    return {"Authorization": f"Bearer {api_key}", "User-Agent": USER_AGENT}


class Client:
    def __init__(self, api_key: str, base_url: str = "https://api.intellign.ai",
                 timeout: float = 30.0, retries: int = MAX_RETRIES):
        self._api_key = api_key
        self._retries = retries
        self._http = httpx.Client(base_url=base_url.rstrip("/") + _PREFIX,
                                  timeout=timeout, headers=_headers(api_key))

    # ── plumbing ─────────────────────────────────────────────────
    def _request(self, method: str, path: str, *, idempotency_key: Optional[str] = None,
                 **kw) -> httpx.Response:
        headers = kw.pop("headers", {})
        if idempotency_key:
            headers["Idempotency-Key"] = idempotency_key
        attempt = 0
        while True:
            response = self._http.request(method, path, headers=headers, **kw)
            if response.status_code in RETRY_STATUS and attempt < self._retries:
                retry_after = response.headers.get("Retry-After")
                time.sleep(backoff_delay(attempt, int(retry_after) if retry_after else None))
                attempt += 1
                continue
            raise_for_error(response)
            return response

    def close(self) -> None:
        self._http.close()

    def __enter__(self) -> "Client":
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    # ── discovery ────────────────────────────────────────────────
    def capabilities(self) -> Dict[str, Any]:
        return self._request("GET", "/capabilities").json()

    def templates(self) -> List[Dict[str, Any]]:
        return self._request("GET", "/templates").json()["templates"]

    def template(self, name: str) -> Dict[str, Any]:
        return self._request("GET", f"/templates/{name}").json()

    # ── datasets ─────────────────────────────────────────────────
    def upload_dataset(self, path: Union[str, Path]) -> Dict[str, Any]:
        p = Path(path)
        with p.open("rb") as f:
            response = self._request("POST", "/datasets", files={"file": (p.name, f)})
        return response.json()

    def get_dataset(self, dataset_id: str) -> Dict[str, Any]:
        return self._request("GET", f"/datasets/{dataset_id}").json()

    # ── problems / solving ───────────────────────────────────────
    def create_problem(self, spec: SpecLike, idempotency_key: Optional[str] = None) -> str:
        body = {"spec": _to_spec(spec).model_dump(mode="json")}
        return self._request("POST", "/problems", json=body,
                             idempotency_key=idempotency_key).json()["problem_id"]

    def get_problem(self, problem_id: str) -> Dict[str, Any]:
        return self._request("GET", f"/problems/{problem_id}").json()

    def solve_problem(self, problem_id: str, idempotency_key: Optional[str] = None) -> Job:
        job_id = self._request("POST", f"/problems/{problem_id}/solve",
                               idempotency_key=idempotency_key).json()["job_id"]
        return Job(self, job_id)

    def submit(self, spec: SpecLike) -> Job:
        return self.solve_problem(self.create_problem(spec))

    def solve_nl(self, problem: str, entities_dataset_id: str, targets_dataset_id: str,
                 quality_mode: str = "balanced") -> Job:
        body = {"problem": problem, "entities_dataset_id": entities_dataset_id,
                "targets_dataset_id": targets_dataset_id, "quality_mode": quality_mode}
        job_id = self._request("POST", "/solve", json=body).json()["job_id"]
        return Job(self, job_id)

    # ── webhooks ─────────────────────────────────────────────────
    def create_webhook(self, url: str, events: Optional[List[str]] = None) -> Dict[str, Any]:
        body: Dict[str, Any] = {"url": url}
        if events is not None:
            body["events"] = events
        return self._request("POST", "/webhooks", json=body).json()

    def list_webhooks(self) -> List[Dict[str, Any]]:
        return self._request("GET", "/webhooks").json()["webhooks"]

    def delete_webhook(self, webhook_id: str) -> None:
        self._request("DELETE", f"/webhooks/{webhook_id}")

    def webhook_deliveries(self, webhook_id: str) -> List[Dict[str, Any]]:
        return self._request("GET", f"/webhooks/{webhook_id}/deliveries").json()["deliveries"]

    # ── sessions ─────────────────────────────────────────────────
    def create_session(self) -> str:
        return self._request("POST", "/sessions").json()["session_id"]

    def send_message(self, session_id: str, message: str) -> Dict[str, Any]:
        return self._request("POST", f"/sessions/{session_id}/messages",
                             json={"message": message}).json()

    def session_state(self, session_id: str) -> Dict[str, Any]:
        return self._request("GET", f"/sessions/{session_id}").json()

    def optimize_session(self, session_id: str) -> Job:
        job_id = self._request("POST", f"/sessions/{session_id}/optimize").json()["job_id"]
        return Job(self, job_id)

    def export_session(self, session_id: str) -> Tuple[ProblemSpec, List[str]]:
        data = self._request("GET", f"/sessions/{session_id}/export").json()
        return ProblemSpec.model_validate(data["spec"]), data.get("warnings", [])


class AsyncClient:
    def __init__(self, api_key: str, base_url: str = "https://api.intellign.ai",
                 timeout: float = 30.0, retries: int = MAX_RETRIES):
        self._api_key = api_key
        self._retries = retries
        self._http = httpx.AsyncClient(base_url=base_url.rstrip("/") + _PREFIX,
                                       timeout=timeout, headers=_headers(api_key))

    async def _request(self, method: str, path: str, *,
                       idempotency_key: Optional[str] = None, **kw) -> httpx.Response:
        headers = kw.pop("headers", {})
        if idempotency_key:
            headers["Idempotency-Key"] = idempotency_key
        attempt = 0
        while True:
            response = await self._http.request(method, path, headers=headers, **kw)
            if response.status_code in RETRY_STATUS and attempt < self._retries:
                retry_after = response.headers.get("Retry-After")
                await asyncio.sleep(backoff_delay(attempt, int(retry_after) if retry_after else None))
                attempt += 1
                continue
            raise_for_error(response)
            return response

    async def aclose(self) -> None:
        await self._http.aclose()

    async def __aenter__(self) -> "AsyncClient":
        return self

    async def __aexit__(self, *exc) -> None:
        await self.aclose()

    async def capabilities(self) -> Dict[str, Any]:
        return (await self._request("GET", "/capabilities")).json()

    async def templates(self) -> List[Dict[str, Any]]:
        return (await self._request("GET", "/templates")).json()["templates"]

    async def template(self, name: str) -> Dict[str, Any]:
        return (await self._request("GET", f"/templates/{name}")).json()

    async def upload_dataset(self, path: Union[str, Path]) -> Dict[str, Any]:
        p = Path(path)
        with p.open("rb") as f:
            response = await self._request("POST", "/datasets", files={"file": (p.name, f)})
        return response.json()

    async def get_dataset(self, dataset_id: str) -> Dict[str, Any]:
        return (await self._request("GET", f"/datasets/{dataset_id}")).json()

    async def create_problem(self, spec: SpecLike,
                             idempotency_key: Optional[str] = None) -> str:
        body = {"spec": _to_spec(spec).model_dump(mode="json")}
        response = await self._request("POST", "/problems", json=body,
                                       idempotency_key=idempotency_key)
        return response.json()["problem_id"]

    async def get_problem(self, problem_id: str) -> Dict[str, Any]:
        return (await self._request("GET", f"/problems/{problem_id}")).json()

    async def solve_problem(self, problem_id: str,
                            idempotency_key: Optional[str] = None) -> AsyncJob:
        response = await self._request("POST", f"/problems/{problem_id}/solve",
                                       idempotency_key=idempotency_key)
        return AsyncJob(self, response.json()["job_id"])

    async def submit(self, spec: SpecLike) -> AsyncJob:
        return await self.solve_problem(await self.create_problem(spec))

    async def solve_nl(self, problem: str, entities_dataset_id: str,
                       targets_dataset_id: str, quality_mode: str = "balanced") -> AsyncJob:
        body = {"problem": problem, "entities_dataset_id": entities_dataset_id,
                "targets_dataset_id": targets_dataset_id, "quality_mode": quality_mode}
        response = await self._request("POST", "/solve", json=body)
        return AsyncJob(self, response.json()["job_id"])

    async def create_webhook(self, url: str,
                             events: Optional[List[str]] = None) -> Dict[str, Any]:
        body: Dict[str, Any] = {"url": url}
        if events is not None:
            body["events"] = events
        return (await self._request("POST", "/webhooks", json=body)).json()

    async def list_webhooks(self) -> List[Dict[str, Any]]:
        return (await self._request("GET", "/webhooks")).json()["webhooks"]

    async def delete_webhook(self, webhook_id: str) -> None:
        await self._request("DELETE", f"/webhooks/{webhook_id}")

    async def webhook_deliveries(self, webhook_id: str) -> List[Dict[str, Any]]:
        return (await self._request("GET", f"/webhooks/{webhook_id}/deliveries")).json()["deliveries"]

    async def create_session(self) -> str:
        return (await self._request("POST", "/sessions")).json()["session_id"]

    async def send_message(self, session_id: str, message: str) -> Dict[str, Any]:
        return (await self._request("POST", f"/sessions/{session_id}/messages",
                                    json={"message": message})).json()

    async def session_state(self, session_id: str) -> Dict[str, Any]:
        return (await self._request("GET", f"/sessions/{session_id}")).json()

    async def optimize_session(self, session_id: str) -> AsyncJob:
        response = await self._request("POST", f"/sessions/{session_id}/optimize")
        return AsyncJob(self, response.json()["job_id"])

    async def export_session(self, session_id: str) -> Tuple[ProblemSpec, List[str]]:
        data = (await self._request("GET", f"/sessions/{session_id}/export")).json()
        return ProblemSpec.model_validate(data["spec"]), data.get("warnings", [])

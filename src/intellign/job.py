"""Job handles: polling, waiting, SSE progress streaming."""
from __future__ import annotations

import asyncio
import json
import time
from typing import Any, AsyncIterator, Dict, Iterator, Optional

from intellign.errors import SolveFailedError
from intellign.result import Result

_TERMINAL = {"completed", "failed"}


def _is_terminal(status: Optional[str]) -> bool:
    return (status or "").lower() in _TERMINAL


def _parse_sse_line(line: str) -> Optional[Dict[str, Any]]:
    if not line.startswith("data:"):
        return None
    try:
        return json.loads(line[len("data:"):].strip())
    except ValueError:
        return None


def _event_is_terminal(event: Dict[str, Any]) -> bool:
    return event.get("type") == "end" or _is_terminal(event.get("status"))


class Job:
    def __init__(self, client, job_id: str):
        self._client = client
        self.id = job_id

    def status(self) -> Dict[str, Any]:
        return self._client._request("GET", f"/jobs/{self.id}").json()

    def result(self) -> Result:
        data = self._client._request("GET", f"/jobs/{self.id}/result").json()
        if (data.get("status") or "").lower() == "failed":
            raise SolveFailedError(data.get("error") or "Solve failed.",
                                   code="solve_failed")
        return Result(data.get("result") or {})

    def wait(self, timeout: float = 300, poll_interval: float = 2.0) -> Result:
        deadline = time.monotonic() + timeout
        while True:
            status = self.status().get("status")
            if _is_terminal(status):
                return self.result()
            if time.monotonic() >= deadline:
                raise TimeoutError(f"Job {self.id} not finished after {timeout}s.")
            time.sleep(poll_interval)

    def stream_progress(self) -> Iterator[Dict[str, Any]]:
        with self._client._http.stream("GET", f"/jobs/{self.id}/stream") as response:
            for line in response.iter_lines():
                event = _parse_sse_line(line)
                if event is None or event.get("type") == "heartbeat":
                    continue
                yield event
                if _event_is_terminal(event):
                    return


class AsyncJob:
    def __init__(self, client, job_id: str):
        self._client = client
        self.id = job_id

    async def status(self) -> Dict[str, Any]:
        return (await self._client._request("GET", f"/jobs/{self.id}")).json()

    async def result(self) -> Result:
        data = (await self._client._request("GET", f"/jobs/{self.id}/result")).json()
        if (data.get("status") or "").lower() == "failed":
            raise SolveFailedError(data.get("error") or "Solve failed.",
                                   code="solve_failed")
        return Result(data.get("result") or {})

    async def wait(self, timeout: float = 300, poll_interval: float = 2.0) -> Result:
        deadline = time.monotonic() + timeout
        while True:
            status = (await self.status()).get("status")
            if _is_terminal(status):
                return await self.result()
            if time.monotonic() >= deadline:
                raise TimeoutError(f"Job {self.id} not finished after {timeout}s.")
            await asyncio.sleep(poll_interval)

    async def stream_progress(self) -> AsyncIterator[Dict[str, Any]]:
        async with self._client._http.stream("GET", f"/jobs/{self.id}/stream") as response:
            async for line in response.aiter_lines():
                event = _parse_sse_line(line)
                if event is None or event.get("type") == "heartbeat":
                    continue
                yield event
                if _event_is_terminal(event):
                    return

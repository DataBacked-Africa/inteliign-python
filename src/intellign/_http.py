"""Shared HTTP plumbing: envelope→exception mapping and retry policy."""
from __future__ import annotations

from typing import Optional

import httpx

from intellign._version import __version__
from intellign.errors import ERROR_CODE_MAP, IntelligError, RateLimitError, ServerError

USER_AGENT = f"intellign-python/{__version__}"
RETRY_STATUS = {429, 502, 503, 504}
MAX_RETRIES = 2


def backoff_delay(attempt: int, retry_after: Optional[int]) -> float:
    if retry_after is not None:
        return float(retry_after)
    return 0.5 * (2 ** attempt)


def _retry_after_header(response: httpx.Response) -> Optional[int]:
    value = response.headers.get("Retry-After")
    try:
        return int(value) if value is not None else None
    except ValueError:
        return None


def raise_for_error(response: httpx.Response) -> None:
    if response.is_success:
        return
    code = None
    message = f"HTTP {response.status_code}"
    request_id = None
    try:
        err = response.json().get("error") or {}
        code = err.get("code")
        message = err.get("message") or message
        request_id = err.get("request_id")
    except Exception:
        pass

    kwargs = dict(code=code, request_id=request_id, status_code=response.status_code)
    exc_cls = ERROR_CODE_MAP.get(code or "")
    if exc_cls is RateLimitError:
        raise RateLimitError(message, retry_after=_retry_after_header(response), **kwargs)
    if exc_cls is not None:
        raise exc_cls(message, **kwargs)
    if response.status_code >= 500:
        raise ServerError(message, **kwargs)
    raise IntelligError(message, **kwargs)

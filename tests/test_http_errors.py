from intellign.errors import (
    ERROR_CODE_MAP,
    AuthenticationError,
    IntelligError,
    RateLimitError,
)


def test_hierarchy():
    e = AuthenticationError("bad key", code="invalid_api_key", status_code=401)
    assert isinstance(e, IntelligError)
    assert e.code == "invalid_api_key"
    assert e.status_code == 401


def test_rate_limit_carries_retry_after():
    e = RateLimitError("slow down", code="rate_limited", status_code=429, retry_after=29)
    assert e.retry_after == 29


def test_code_map_covers_server_codes():
    for code in ["invalid_api_key", "insufficient_scope", "invalid_spec",
                 "dataset_not_found", "problem_not_found", "job_not_found",
                 "job_not_finished", "quota_exceeded", "rate_limited",
                 "sandbox_limit_exceeded", "template_not_found",
                 "webhook_not_found", "session_not_found", "session_not_ready"]:
        assert code in ERROR_CODE_MAP, code


import httpx
import pytest

from intellign.errors import NotFoundError, ServerError
from intellign._http import backoff_delay, raise_for_error


def _resp(status, json_body=None, headers=None, text=""):
    request = httpx.Request("GET", "http://t/x")
    if json_body is not None:
        return httpx.Response(status, json=json_body, headers=headers or {}, request=request)
    return httpx.Response(status, text=text, headers=headers or {}, request=request)


def test_2xx_is_noop():
    raise_for_error(_resp(200, {"ok": True}))


def test_envelope_maps_to_exception():
    body = {"error": {"code": "problem_not_found", "message": "nope", "request_id": "rid1"}}
    with pytest.raises(NotFoundError) as exc:
        raise_for_error(_resp(404, body))
    assert exc.value.request_id == "rid1"
    assert exc.value.status_code == 404


def test_429_parses_retry_after():
    body = {"error": {"code": "rate_limited", "message": "slow", "request_id": "r"}}
    with pytest.raises(RateLimitError) as exc:
        raise_for_error(_resp(429, body, headers={"Retry-After": "17"}))
    assert exc.value.retry_after == 17


def test_non_json_500_is_server_error():
    with pytest.raises(ServerError):
        raise_for_error(_resp(500, text="boom"))


def test_backoff_prefers_retry_after():
    assert backoff_delay(0, 9) == 9.0
    assert backoff_delay(1, None) == 1.0

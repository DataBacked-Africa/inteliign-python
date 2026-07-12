"""Exception hierarchy. Every API error maps to a subclass via ERROR_CODE_MAP."""
from __future__ import annotations

from typing import Optional


class IntelligError(Exception):
    def __init__(self, message: str, *, code: Optional[str] = None,
                 request_id: Optional[str] = None, status_code: Optional[int] = None):
        self.code = code
        self.request_id = request_id
        self.status_code = status_code
        super().__init__(message)


class AuthenticationError(IntelligError): ...
class ScopeError(IntelligError): ...
class NotFoundError(IntelligError): ...
class InvalidSpecError(IntelligError): ...
class QuotaError(IntelligError): ...
class ConflictError(IntelligError): ...
class SandboxLimitError(IntelligError): ...
class ServerError(IntelligError): ...
class SolveFailedError(IntelligError): ...
class ExportError(IntelligError): ...


class RateLimitError(IntelligError):
    def __init__(self, message: str, *, retry_after: Optional[int] = None, **kw):
        self.retry_after = retry_after
        super().__init__(message, **kw)


ERROR_CODE_MAP: dict[str, type[IntelligError]] = {
    "invalid_api_key": AuthenticationError,
    "insufficient_scope": ScopeError,
    "invalid_spec": InvalidSpecError,
    "dataset_not_found": NotFoundError,
    "dataset_too_large": InvalidSpecError,
    "problem_not_found": NotFoundError,
    "job_not_found": NotFoundError,
    "job_not_finished": ConflictError,
    "quota_exceeded": QuotaError,
    "rate_limited": RateLimitError,
    "sandbox_limit_exceeded": SandboxLimitError,
    "idempotency_conflict": ConflictError,
    "template_not_found": NotFoundError,
    "webhook_not_found": NotFoundError,
    "webhook_limit_exceeded": ConflictError,
    "session_not_found": NotFoundError,
    "session_not_ready": ConflictError,
    "internal_error": ServerError,
}

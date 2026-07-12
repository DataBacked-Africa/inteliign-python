"""Error handling: the exception taxonomy, retries, and sandbox limits.

Covers: typed exceptions, request_id capture, RateLimitError.retry_after,
idempotency keys, sandbox (ik_test_) behavior.
Run: INTELLIGN_API_KEY=ik_... python examples/08_error_handling.py
"""
import uuid

from _common import get_config

from intellign import (
    Client,
    IntelligError,
    InvalidSpecError,
    NotFoundError,
    Problem,
    RateLimitError,
)


def main() -> None:
    api_key, base_url = get_config()

    with Client(api_key=api_key, base_url=base_url) as client:
        # 1. Not-found: every error carries code + request_id for support.
        try:
            client.get_problem("does-not-exist")
        except NotFoundError as exc:
            print(f"NotFoundError: code={exc.code} request_id={exc.request_id}")

        # 2. Invalid specs fail fast at build() — before any network call.
        try:
            Problem.assignment().build()
        except InvalidSpecError as exc:
            print(f"InvalidSpecError (local): {exc}")

        # 3. Bad constraint expressions fail at create with the reason.
        try:
            bad = (Problem.assignment()
                   .entities(rows=[{"id": "r1"}])
                   .targets(rows=[{"id": "t1"}])
                   .maximize("attribute_match", weight=50)
                   .require("entity.x ~~ target.y"))
            client.create_problem(bad)
        except InvalidSpecError as exc:
            print(f"InvalidSpecError (server): {exc}")

        # 4. Idempotency: same key → same problem, no duplicate.
        spec = (Problem.assignment()
                .entities(rows=[{"id": "r1", "skills": "a"}])
                .targets(rows=[{"id": "t1", "required_skills": "a"}])
                .maximize("skill_match", weight=50,
                          entity_column="skills", target_column="required_skills"))
        key = f"example-{uuid.uuid4().hex[:8]}"
        first = client.create_problem(spec, idempotency_key=key)
        second = client.create_problem(spec, idempotency_key=key)
        print(f"idempotent create: {first == second} (both {first})")

        # 5. Rate limits: the client already retries 429s with Retry-After;
        #    if the budget is exhausted you get RateLimitError:
        try:
            for _ in range(200):
                client.capabilities()
        except RateLimitError as exc:
            print(f"RateLimitError: retry after {exc.retry_after}s")
        except IntelligError as exc:
            print(f"other API error: {exc}")


if __name__ == "__main__":
    main()

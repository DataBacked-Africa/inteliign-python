# Intellign Python SDK Guide

`pip install intellign` — a typed sync + async client for the Intellign
public API. Pure HTTP; all optimization runs server-side.

## Installation

```bash
pip install intellign                  # core (httpx + pydantic)
pip install "intellign[pandas]"        # Result.to_dataframe()
pip install "intellign[ical]"          # Result.export_ical()
pip install "intellign[mcp]"           # intellign-mcp server (see mcp.md)
```

Python ≥3.10.

## Clients

```python
from intellign import Client, AsyncClient

client = Client(
    api_key="ik_live_...",                 # or ik_test_ (sandbox)
    base_url="https://api.intellign.ai",   # your deployment
    timeout=30.0,                          # per-request seconds
    retries=2,                             # automatic on 429/502/503/504
)
```

Both clients are context managers (`with` / `async with`) and expose the
same method surface — `AsyncClient` methods are awaited. The client retries
transient failures automatically, honoring the server's `Retry-After` on 429.

## Defining problems

### Fluent builder

```python
from intellign import Problem

problem = (
    Problem.assignment(name="Nurse assignment")   # .scheduling() .routing() .allocation() .matching()
    # Two concerns at once — the solver answers both halves, not the dominant verb:
    Problem.scheduling_and_routing(name="Tractor week")  # .assignment_and_routing() .assignment_and_scheduling()
    .entities(rows=[...])            # who does the work (or dataset_id="ds_...")
    .targets(rows=[...])             # what receives it
    .maximize("skill_match", weight=70, entity_column="skills", target_column="required_skills")
    .minimize("cost", weight=30, entity_column="hourly_cost")
    .require("entity.skills superset_of target.required_skills")   # hard constraint
    .require("entity.hours <= 40", hard=False)                     # soft constraint
    .quality("balanced")             # fast | balanced | best
    .time_budget(120)                # seconds
    .generations(100)                # GA tuning (optional)
    .describe("free-text context used in result narration")
)
spec = problem.build()               # validates; raises InvalidSpecError listing gaps
```

### Objectives (metric catalog)

| metric | meaning | needs columns |
|---|---|---|
| `skill_match` | entity's set covers target's requirements | entity_column, target_column |
| `distance` | prefer geographically closer pairs (lat/lon columns) | — |
| `workload_balance` | penalize uneven load vs target capacity | target_column (default `capacity`) |
| `attribute_match` | exact categorical match | entity_column, target_column |
| `cost` | minimize a numeric entity column | entity_column |
| `preference_match` | scheduling preference alignment | — |

The live catalog (with descriptions) is `client.capabilities()["objectives"]`.

### Constraint expressions

Formal grammar — anything else is rejected with a structured reason:

```
entity.{a} superset_of target.{b}       # skills cover requirements
entity.{a} <= target.{b}                # also >= == < >
entity.{a} >= 21                        # numeric literal
sum(entity.{a}) <= target.{b}           # aggregate per target
haversine(entity.{a}, target.{b}) <= 25 # km radius
entity.{a} in ['north', 'east']         # membership
```

`hard=True` (default) makes violation weight 100; `hard=False` weight 60.

### Data

Two ways to attach data, per side:

- **Inline rows** (≤2000): `.entities(rows=[{"id": "r1", ...}, ...])`
- **Uploaded dataset**: `ds = client.upload_dataset("officers.csv")` (CSV/XLSX,
  ≤10 MB, ≤50k rows) then `.entities(dataset_id=ds["dataset_id"])`. Datasets
  live 7 days and are scoped to your account.

## Solving

```python
job = client.submit(problem)          # create + solve in one call
job = client.solve_problem(problem_id)  # or solve an existing problem

result = job.wait(timeout=300, poll_interval=2.0)   # blocks until done
status = job.status()                  # {"job_id", "status", "progress"}
result = job.result()                  # raises ConflictError if still running
```

Live progress (SSE):

```python
async with AsyncClient(api_key=key) as client:
    job = await client.submit(problem)
    async for event in job.stream_progress():
        print(event.get("current_generation"), event.get("best_fitness"))
    result = await job.result()
```

(Sync `job.stream_progress()` exists too — a plain generator.)

### Natural-language one-shot

```python
job = client.solve_nl(
    "Assign vans to zones matching preferred zone, respect capacity",
    entities_dataset_id="ds_a", targets_dataset_id="ds_b",
    quality_mode="fast",
)
```

The server compiles your sentence into structured goals (LLM) and solves.
Inspect what it compiled: the POST response's `compiled_goals` — resubmit as
a structured spec if you want to correct it.

## Results

```python
result.assignments      # [{"resource_id", "target_id", "score", "rationale", ...}]
result.metrics          # solver metrics dict
result.best_fitness     # float | None
result.raw              # full server payload
result.to_dataframe()   # pandas DataFrame            [pandas extra]
result.export_ical("roster.ics")  # RFC 5545 calendar [ical extra]
                        # needs scheduling results with start/end timestamps
```

## Templates

```python
client.templates()                       # [{"name", "title", "description", "problem_type"}]
t = client.template("nurse_clinic_assignment")
spec = ProblemSpec.model_validate(t["spec"])
spec.entities.rows = my_rows             # swap data, keep objectives
client.submit(spec)
```

## Webhooks

```python
hook = client.create_webhook("https://myapp.com/hooks/intellign",
                             events=["job.completed", "job.failed"])
secret = hook["secret"]                  # shown ONCE — store securely
client.list_webhooks()
client.webhook_deliveries(hook["webhook_id"])   # last 50 attempts
client.delete_webhook(hook["webhook_id"])
```

Verify deliveries in your receiver (see `API.md` for the payload):

```python
import hmac, hashlib

def verify(secret: str, body: bytes, signature_header: str) -> bool:
    expected = "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature_header)
```

## Conversational sessions

Programmatic access to the guided chat flow (goal discovery → data →
optimization), plus export to a reusable spec:

```python
sid = client.create_session()
reply = client.send_message(sid, "I need to assign 20 nurses to 5 clinics")
# reply: {"reply", "phase", "is_complete", "action_taken", "suggested_responses"}
client.session_state(sid)                # full session state
job = client.optimize_session(sid)       # once the session is ready
spec, warnings = client.export_session(sid)   # session → ProblemSpec
```

Each message is a server-side LLM turn — allow several seconds; raise the
client `timeout` for session-heavy code.

## Errors

All API failures raise a typed subclass of `IntelligError` with `.code`,
`.request_id` (quote it in support requests), `.status_code`:

| exception | codes |
|---|---|
| `AuthenticationError` | invalid_api_key |
| `ScopeError` | insufficient_scope |
| `InvalidSpecError` | invalid_spec, dataset_too_large (+ local build() failures) |
| `NotFoundError` | *_not_found |
| `ConflictError` | job_not_finished, idempotency_conflict, webhook_limit_exceeded, session_not_ready |
| `QuotaError` | quota_exceeded (402 — plan limit) |
| `RateLimitError` | rate_limited (`.retry_after` seconds) |
| `SandboxLimitError` | sandbox_limit_exceeded |
| `SolveFailedError` | solver failed server-side |
| `ServerError` | 5xx |

## Idempotency

Pass `idempotency_key=` to `create_problem` / `solve_problem` (any string,
e.g. your own request UUID). Retries with the same key return the original
response instead of creating duplicates. Keys live 24 h.

## Sandbox keys

`ik_test_` keys run everything free of quota with caps: ≤200 entities,
≤200 targets, GA generations clamped to 50. Ideal for integration tests.

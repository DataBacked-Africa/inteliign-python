# Intellign Public REST API Reference

Base path: `{base_url}/api/public/v1`. Interactive docs: `{base_url}/docs`.

## Authentication

Every request: `Authorization: Bearer <api_key>`.

- `ik_live_...` — production keys. Solves count against your plan quota.
- `ik_test_...` — sandbox keys. Free, capped (≤200 entities/targets,
  generations clamped to 50), never bill quota.

Keys are created in the dashboard (or `POST /api/v1/me/api-keys` with
`{"name", "scopes", "mode": "live"|"test"}`). Scopes: `solve` (mutations),
`read` (reads). A key with an empty scope list has full access.

## Error envelope

Every non-2xx response:

```json
{"error": {"code": "problem_not_found", "message": "...", "request_id": "abc123"}}
```

`request_id` appears in server logs — include it in support requests.

| code | status | meaning |
|---|---|---|
| invalid_api_key | 401 | missing/unknown/expired key |
| insufficient_scope | 403 | key lacks required scope |
| invalid_spec | 400/422 | malformed spec, constraint, or upload |
| dataset_not_found / problem_not_found / job_not_found / template_not_found / webhook_not_found / session_not_found | 404 | |
| dataset_too_large | 413 | >10 MB or >50k rows |
| job_not_finished | 409 | result requested before completion |
| idempotency_conflict | 409 | same Idempotency-Key currently in flight |
| webhook_limit_exceeded | 409 | >5 active endpoints |
| session_not_ready | 409 | optimize called before session finalized |
| quota_exceeded | 402 | plan run limit reached |
| rate_limited | 429 | see Retry-After header |
| sandbox_limit_exceeded | 403 | ik_test_ size caps |
| internal_error | 5xx | |

## Rate limits

Per key, per minute, by plan: free 30, pro 120, enterprise 600.
429 responses carry `Retry-After: <seconds>`.

## Idempotency

All POSTs accept `Idempotency-Key: <string>`. Replays within 24 h return
the original response byte-for-byte; a concurrent duplicate gets 409.

## Endpoints

### Discovery

- `GET /capabilities` — spec_version, problem_types, objective catalog
  (metric/description/required columns), constraint grammar with examples,
  registered solvers, limits. **Read this instead of hardcoding.**
- `GET /templates` — starter specs. `GET /templates/{name}` — full spec.

### Datasets

- `POST /datasets` — multipart `file` (.csv/.xlsx/.xls, ≤10 MB, ≤50k rows)
  → `201 {"dataset_id", "rows", "columns", "preview"}`. TTL 7 days,
  account-scoped.
- `GET /datasets/{id}` — same shape.

### Problems

- `POST /problems` — body `{"spec": <ProblemSpec>}` →
  `201 {"problem_id", "status": "draft", "goals_compiled"}`.
  Validation AND translation run here: bad constraints come back as 422
  `invalid_spec` listing every problem (`objectives[0]: ...; constraints[2]: ...`).
- `GET /problems/{id}` — `{"problem_id", "status", "spec", "created_at", "last_job_id"}`.
- `POST /problems/{id}/solve` — `202 {"job_id"}`. Async; poll or use webhooks.

### ProblemSpec v1

```json
{
  "spec_version": "1",
  "problem_type": "assignment",
  "name": "optional",
  "description": "optional — used in narration",
  "entities": {"rows": [{"id": "r1", "skills": "triage"}], "id_column": "id"},
  "targets":  {"dataset_id": "ds_abc", "id_column": "id"},
  "objectives": [
    {"metric": "skill_match", "weight": 70, "direction": "maximize",
     "entity_column": "skills", "target_column": "required_skills"}
  ],
  "constraints": [
    {"expression": "entity.skills superset_of target.required_skills", "hard": true}
  ],
  "solver_params": {"time_budget_seconds": 60, "generations": null,
                    "population_size": null, "solver_preference": null},
  "quality_mode": "balanced"
}
```

Rules: `entities`/`targets` take exactly one of `rows` (≤2000) or
`dataset_id`. `problem_type ∈ assignment|scheduling|routing|allocation|matching` plus the
compound forms `assignment_and_routing|scheduling_and_routing|assignment_and_scheduling`
for a request naming two concerns at once ("schedule AND route").
`quality_mode ∈ fast|balanced|best`. Weights `(0, 100]`. Constraint grammar:

```
entity.{a} superset_of target.{b}
entity.{a} <op> target.{b}          op ∈ <= >= == < >
entity.{a} <op> <number>
sum(entity.{a}) <op> target.{b}
haversine(entity.{a}, target.{b}) <= <km>
entity.{a} in ['v1', 'v2']
```

### Jobs

- `GET /jobs/{id}` — `{"job_id", "status", "progress": {"progress",
  "current_generation", "total_generations", "best_fitness", ...} | null}`.
  Status strings are mixed case (`"PROCESSING"`, `"completed"`, `"failed"`)
  — compare case-insensitively. Terminal: completed | failed.
- `GET /jobs/{id}/result` — `200 {"job_id", "status", "result": {"assignments",
  "metrics", "best_fitness", ...}}`; `409 job_not_finished` while running;
  on failure `{"status": "failed", "error"}`.
- `GET /jobs/{id}/stream` — Server-Sent Events. `data:` lines carry progress
  JSON; `{"type": "heartbeat"}` keepalives; stream closes on terminal status
  or `{"type": "end"}`.

### Natural-language solve

- `POST /solve` — `{"problem": "<English description>",
  "entities_dataset_id", "targets_dataset_id", "quality_mode"}` →
  `202 {"job_id", "compiled_goals"}`. The server's LLM compiles the text
  into structured goals (echoed back for transparency); 422 `invalid_spec`
  if it can't. Both datasets are required — upload first.

### Webhooks

- `POST /webhooks` — `{"url", "events": ["job.completed", "job.failed"]}` →
  `201 {"webhook_id", "url", "events", "secret"}`. **secret returned once.**
  Max 5 active endpoints per account.
- `GET /webhooks`, `DELETE /webhooks/{id}` (204),
  `GET /webhooks/{id}/deliveries` (last 50, newest first).

Delivery: `POST` to your URL with headers `X-Intellign-Event`,
`X-Intellign-Signature: sha256=<hmac_sha256(secret, raw_body)>`,
body `{"event": "job.completed", "data": {"job_id", "problem_id", "status",
"best_fitness"}}`. Non-2xx or timeout → retry up to 3 attempts (1s/2s
backoff), every attempt logged. Always verify the signature with a
constant-time compare against the raw request body.

### Conversational sessions

- `POST /sessions` — `201 {"session_id"}`.
- `POST /sessions/{id}/messages` — `{"message"}` → `{"reply", "phase",
  "is_complete", "action_taken", "suggested_responses"}`. Each call is an
  LLM turn (seconds, not ms).
- `GET /sessions/{id}` — full state (phase, goal model, data status).
- `POST /sessions/{id}/optimize` — `202 {"job_id"}` (then use /jobs/*);
  `409 session_not_ready` until the flow has finalized data.
- `GET /sessions/{id}/export` — `{"spec": <ProblemSpec>, "warnings": [...]}`.
  Lossy by design: goals with no public-metric equivalent are dropped and
  listed in warnings.

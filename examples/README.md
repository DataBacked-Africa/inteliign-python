# Examples

Runnable scripts covering every Intellign capability. Each needs:

```bash
export INTELLIGN_API_KEY=ik_live_...        # or ik_test_ (sandbox)
export INTELLIGN_BASE_URL=http://localhost:8000   # default; omit for prod
cd examples && python 01_quickstart_assignment.py
```

| Script | Shows |
|---|---|
| `01_quickstart_assignment.py` | Fluent builder, objectives + hard constraint, submit + wait |
| `02_datasets_and_solve.py` | CSV upload, dataset-referenced problems |
| `03_natural_language_solve.py` | One-shot English → compiled goals → solution |
| `04_templates.py` | Start from a server template, swap in your data; capabilities catalog |
| `05_async_streaming.py` | AsyncClient, SSE progress streaming generation by generation |
| `06_webhooks.py` | Register webhook, verify HMAC signature, delivery log |
| `07_conversational_session.py` | Guided chat flow via API, export session → spec |
| `08_error_handling.py` | Exception taxonomy, idempotency keys, rate limits, request_id |
| `mcp/claude_desktop_config.json` | Claude Desktop stdio config |
| `mcp/example_prompts.md` | Prompts that exercise each MCP tool |

Notes:
- `ik_test_` sandbox keys work for all examples (small data), cost no quota.
- `07` makes LLM calls server-side — each turn takes a few seconds.
- `06` binds a local listener on port 9099; the API server must be able to
  reach it (fine for localhost runs).

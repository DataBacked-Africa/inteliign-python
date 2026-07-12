"""Async client + live progress streaming over SSE.

Covers: AsyncClient, submit, stream_progress (generation-by-generation),
result retrieval after the stream ends.
Run: INTELLIGN_API_KEY=ik_... python examples/05_async_streaming.py
"""
import asyncio

from _common import get_config

from intellign import AsyncClient, Problem

WORKERS = [{"id": f"w{i}", "skills": "packing" if i % 2 else "loading"} for i in range(10)]
STATIONS = [
    {"id": "s1", "required_skills": "packing", "capacity": 5},
    {"id": "s2", "required_skills": "loading", "capacity": 5},
]


async def main() -> None:
    api_key, base_url = get_config()

    problem = (
        Problem.assignment(name="Warehouse stations")
        .entities(rows=WORKERS)
        .targets(rows=STATIONS)
        .maximize("skill_match", weight=80,
                  entity_column="skills", target_column="required_skills")
        .quality("balanced")
        .generations(60)
    )

    async with AsyncClient(api_key=api_key, base_url=base_url) as client:
        job = await client.submit(problem)
        print(f"job {job.id} — streaming progress:")
        async for event in job.stream_progress():
            gen = event.get("current_generation")
            fit = event.get("best_fitness")
            if gen is not None:
                print(f"  gen {gen}: best={fit}")
        result = await job.result()

    print(f"\ndone — {len(result.assignments)} assignments, "
          f"best fitness {result.best_fitness}")


if __name__ == "__main__":
    asyncio.run(main())

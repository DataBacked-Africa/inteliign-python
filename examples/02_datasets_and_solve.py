"""Datasets: upload CSVs once, reference them by id in problems.

Covers: upload_dataset, DataRef by dataset_id, hard set-coverage constraint.
Run: INTELLIGN_API_KEY=ik_... python examples/02_datasets_and_solve.py
"""
import csv
import tempfile
from pathlib import Path

from _common import get_config

from intellign import Client, Problem

OFFICERS = [
    {"id": "o1", "name": "Kemi", "languages": "yoruba,english", "lat": 6.52, "lon": 3.37},
    {"id": "o2", "name": "Musa", "languages": "hausa,english", "lat": 12.00, "lon": 8.50},
    {"id": "o3", "name": "Ngozi", "languages": "igbo,english", "lat": 6.45, "lon": 7.50},
]
DISTRICTS = [
    {"id": "d1", "name": "Ikeja", "required_languages": "yoruba", "lat": 6.60, "lon": 3.35},
    {"id": "d2", "name": "Kano Central", "required_languages": "hausa", "lat": 12.00, "lon": 8.52},
    {"id": "d3", "name": "Enugu North", "required_languages": "igbo", "lat": 6.46, "lon": 7.51},
]


def _write_csv(rows: list[dict], path: Path) -> None:
    with path.open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def main() -> None:
    api_key, base_url = get_config()
    tmp = Path(tempfile.mkdtemp())
    _write_csv(OFFICERS, tmp / "officers.csv")
    _write_csv(DISTRICTS, tmp / "districts.csv")

    with Client(api_key=api_key, base_url=base_url) as client:
        officers_ds = client.upload_dataset(tmp / "officers.csv")
        districts_ds = client.upload_dataset(tmp / "districts.csv")
        print(f"uploaded: {officers_ds['dataset_id']} ({officers_ds['rows']} rows), "
              f"{districts_ds['dataset_id']} ({districts_ds['rows']} rows)")

        problem = (
            Problem.assignment(name="Field officers via datasets")
            .entities(dataset_id=officers_ds["dataset_id"])
            .targets(dataset_id=districts_ds["dataset_id"])
            .maximize("skill_match", weight=60,
                      entity_column="languages", target_column="required_languages")
            .maximize("distance", weight=40)
            .require("entity.languages superset_of target.required_languages")
            .quality("fast")
        )
        result = client.submit(problem).wait(timeout=120)

    for a in result.assignments:
        print(f"  {a['resource_id']} -> {a['target_id']}")


if __name__ == "__main__":
    main()

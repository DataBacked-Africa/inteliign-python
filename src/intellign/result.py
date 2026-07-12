"""Solve result wrapper with export helpers."""
from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Optional, Union

from intellign.errors import ExportError


class Result:
    def __init__(self, raw: Dict[str, Any]):
        self.raw = raw or {}

    @property
    def assignments(self) -> List[Dict[str, Any]]:
        return self.raw.get("assignments") or []

    @property
    def metrics(self) -> Dict[str, Any]:
        return self.raw.get("metrics") or {}

    @property
    def best_fitness(self) -> Optional[float]:
        return self.raw.get("best_fitness")

    def to_dataframe(self):
        try:
            import pandas as pd
        except ImportError as exc:
            raise ImportError(
                "pandas is required for to_dataframe(): pip install 'intellign[pandas]'"
            ) from exc
        return pd.DataFrame(self.assignments)

    def export_ical(self, path: Union[str, Path]) -> None:
        try:
            from icalendar import Calendar, Event
        except ImportError as exc:
            raise ImportError(
                "icalendar is required for export_ical(): pip install 'intellign[ical]'"
            ) from exc
        from datetime import datetime

        rows = self.assignments
        if not rows or not all("start" in a and "end" in a for a in rows):
            raise ExportError(
                "export_ical() needs scheduling assignments with 'start' and 'end' "
                "timestamps — this result has none."
            )
        cal = Calendar()
        cal.add("prodid", "-//Intellign//Optimization Engine//EN")
        cal.add("version", "2.0")
        for a in rows:
            event = Event()
            event.add("summary", f"{a.get('resource_id')} → {a.get('target_id')}")
            event.add("dtstart", datetime.fromisoformat(a["start"]))
            event.add("dtend", datetime.fromisoformat(a["end"]))
            event.add("uid", f"{a.get('resource_id')}-{a.get('start')}@intellign")
            cal.add_component(event)
        Path(path).write_bytes(cal.to_ical())

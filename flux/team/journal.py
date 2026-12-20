"""Journal: logs every decision with its reason, one JSON line per event."""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Callable

import pytz

from flux.team.rules import JOURNAL_DIR

ET = pytz.timezone("America/New_York")


def _now_et() -> datetime:
    return datetime.now(ET)


class Journal:
    def __init__(self, directory: Path | str | None = None,
                 now_fn: Callable[[], datetime] = _now_et):
        self.dir = Path(directory) if directory else JOURNAL_DIR
        self.dir.mkdir(parents=True, exist_ok=True)
        self.now_fn = now_fn

    def write(self, event: str, why: str, **fields) -> dict:
        now = self.now_fn()
        row = {"ts": now.isoformat(), "event": event, "why": why, **fields}
        path = self.dir / f"{now.date().isoformat()}.jsonl"
        with open(path, "a") as f:
            f.write(json.dumps(row, default=str) + "\n")
        return row

    def read_all(self) -> list[dict]:
        rows: list[dict] = []
        for p in sorted(self.dir.glob("*.jsonl")):
            for line in p.read_text().splitlines():
                if line.strip():
                    rows.append(json.loads(line))
        return rows

    def read_day(self, day: str) -> list[dict]:
        p = self.dir / f"{day}.jsonl"
        if not p.exists():
            return []
        return [json.loads(l) for l in p.read_text().splitlines() if l.strip()]

"""Small file-based state: approvals, standing permission, exam verdict, kill
and go-live flags. Files (not memory) so they survive crashes and restarts and
can be inspected or edited by you."""
from __future__ import annotations

import json
import uuid
from datetime import datetime, timedelta
from pathlib import Path

from flux.team.rules import STATE_DIR


class StateStore:
    def __init__(self, directory: Path | str | None = None):
        self.dir = Path(directory) if directory else STATE_DIR
        self.dir.mkdir(parents=True, exist_ok=True)

    # -- generic JSON -----------------------------------------------------
    def _read(self, name: str, default):
        p = self.dir / name
        return json.loads(p.read_text()) if p.exists() else default

    def _write(self, name: str, data) -> None:
        (self.dir / name).write_text(json.dumps(data, indent=2, default=str))

    # -- approvals --------------------------------------------------------
    def request_approval(self, kind: str, text: str) -> str:
        items = self._read("approvals.json", {})
        aid = uuid.uuid4().hex[:8]
        items[aid] = {"kind": kind, "text": text, "status": "pending"}
        self._write("approvals.json", items)
        return aid

    def decide(self, aid: str, approve: bool) -> None:
        items = self._read("approvals.json", {})
        if aid not in items:
            raise KeyError(f"No approval request {aid}")
        items[aid]["status"] = "approved" if approve else "denied"
        self._write("approvals.json", items)

    def approval_status(self, aid: str | None) -> str:
        if not aid:
            return "none"
        return self._read("approvals.json", {}).get(aid, {}).get("status", "none")

    def pending(self) -> dict:
        return {k: v for k, v in self._read("approvals.json", {}).items()
                if v["status"] == "pending"}

    # -- standing paper permission ------------------------------------------
    def set_paper_standing(self, on: bool) -> None:
        self._write("permissions.json", {"paper_standing": on})

    def paper_standing(self) -> bool:
        return bool(self._read("permissions.json", {}).get("paper_standing", False))

    # -- exam verdict ---------------------------------------------------------
    def write_exam_verdict(self, verdict: dict) -> None:
        self._write("exam_verdict.json", verdict)

    def exam_verdict(self) -> dict | None:
        return self._read("exam_verdict.json", None)

    def exam_ok(self, now: datetime, max_age_days: int, allow_estimated: bool) -> tuple[bool, str]:
        v = self.exam_verdict()
        if not v:
            return False, "no_exam_on_file"
        if not v.get("passed"):
            return False, "exam_failed: " + "; ".join(v.get("reasons", []))
        if v.get("data_quality") == "estimated_option_prices" and not allow_estimated:
            return False, "exam_used_estimated_option_prices_not_allowed"
        generated = datetime.fromisoformat(v["generated_at"])
        if generated.tzinfo is None:
            return False, "exam_timestamp_has_no_timezone"
        if now - generated > timedelta(days=max_age_days):
            return False, "exam_expired"
        return True, "ok"

    # -- flags ---------------------------------------------------------------
    def killed(self) -> bool:
        return (self.dir / "KILLED").exists()

    def set_killed(self, reason: str) -> None:
        (self.dir / "KILLED").write_text(reason)

    def go_live_typed(self) -> bool:
        p = self.dir / "go_live.txt"
        return p.exists() and p.read_text().strip().lower() == "go live"

    # -- peak equity -----------------------------------------------------------
    def peak_equity(self, default: float) -> float:
        return float(self._read("equity.json", {}).get("peak", default))

    def save_peak_equity(self, peak: float) -> None:
        self._write("equity.json", {"peak": peak})

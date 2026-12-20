"""Load team_rules.yaml (the user's plain-English rules) into a typed object."""
from __future__ import annotations

from dataclasses import dataclass, field, fields
from pathlib import Path
from typing import Any

import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
STATE_DIR = REPO_ROOT / "state"
JOURNAL_DIR = REPO_ROOT / "journal"
REPORTS_DIR = REPO_ROOT / "reports"


@dataclass(frozen=True)
class TeamRules:
    starting_equity_usd: float = 2000.0
    cash_account_only: bool = True
    underlying: str = "SPY"
    max_position_pct_of_account: float = 50.0
    stop_loss_pct: float = 20.0
    max_quote_age_seconds: float = 15.0
    stale_feed_flatten_seconds: float = 60.0
    daily_target_usd: float = 200.0
    approval_cap_usd: float = 500.0
    daily_loss_limit_usd: float = 200.0
    kill_drawdown_pct: float = 15.0
    benchmark_win_day_rate_pct: float = 60.0
    min_test_days_per_period: int = 40
    periods_must_pass_pct: float = 100.0
    allow_paper_without_exam: bool = False
    exam_max_age_days: int = 30
    allow_estimated_option_prices: bool = True
    mode: str = "paper"
    paper_permission: str = "standing"
    live_permission: str = "each_order"
    no_entries_before: str = "09:45"
    force_close_by: str = "15:15"
    regime: dict = field(default_factory=lambda: {
        "nervous_vix": 22, "free_fall_vix": 30, "free_fall_day_drop_pct": 2.0,
        "ranging_efficiency_max": 0.25, "calm_vix_max": 18,
    })
    min_quality_score: float = 70.0

    def validate(self) -> None:
        if self.mode not in ("paper", "live"):
            raise ValueError("mode must be 'paper' or 'live'")
        if not 0 < self.max_position_pct_of_account <= 100:
            raise ValueError("max_position_pct_of_account must be in (0, 100]")
        if not 0 < self.stop_loss_pct < 100:
            raise ValueError("stop_loss_pct must be in (0, 100)")
        if self.approval_cap_usd < self.daily_target_usd:
            raise ValueError("approval_cap_usd must be >= daily_target_usd")
        if self.daily_loss_limit_usd <= 0:
            raise ValueError("daily_loss_limit_usd must be positive")


def load_rules(path: str | Path | None = None) -> TeamRules:
    p = Path(path) if path else REPO_ROOT / "team_rules.yaml"
    raw: dict[str, Any] = yaml.safe_load(p.read_text()) or {}
    known = {f.name for f in fields(TeamRules)}
    unknown = set(raw) - known
    if unknown:
        raise ValueError(f"Unknown keys in {p.name}: {sorted(unknown)}")
    rules = TeamRules(**raw)
    rules.validate()
    return rules

"""Strategist: switches to the playbook built for the regime, and scores
signal quality so only high-quality setups trade."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from flux.team.scout import CALM, FREE_FALL, NERVOUS, RANGING


@dataclass(frozen=True)
class Playbook:
    name: str
    trade: bool                 # False = stand aside
    size_multiplier: float
    min_dte: int
    quality_bonus: float        # added to the quality bar (higher = pickier)
    profit_target_pct: float
    time_stop_minutes: int
    note: str


PLAYBOOKS = {
    CALM:      Playbook("calm_trend_scalp", True, 1.0, 0, 0.0, 40.0, 30,
                        "Trend scalps with the signal; 0DTE allowed."),
    RANGING:   Playbook("range_selective", True, 0.75, 0, 8.0, 25.0, 20,
                        "Chop: only the cleanest pivot reclaims, smaller target, quick time stop."),
    NERVOUS:   Playbook("nervous_defensive", True, 0.5, 1, 10.0, 30.0, 25,
                        "Elevated fear: half size, no 0DTE, pickier entries."),
    FREE_FALL: Playbook("free_fall_stand_aside", False, 0.0, 1, 100.0, 0.0, 0,
                        "Free fall: no new trades. Protect capital."),
}


def pick_playbook(regime_label: str) -> Playbook:
    return PLAYBOOKS[regime_label]


def quality_score(volume: float, volume_avg: float, ema_fast: float, ema_slow: float,
                  price: float, vwap: float) -> float:
    """0-100 from three things a good scalp needs: volume expansion, EMA
    separation (trend strength) and distance from VWAP (momentum). These are
    starting weights; the Lab tunes the bar on training data only."""
    if price <= 0 or volume_avg <= 0:
        return 0.0
    vol = min(max(volume / volume_avg - 1.0, 0.0) / 1.0, 1.0)            # 2x avg volume = full marks
    sep = min(abs(ema_fast - ema_slow) / price * 10_000 / 8.0, 1.0)       # 8 bps separation = full marks
    dist = min(abs(price - vwap) / price * 10_000 / 15.0, 1.0)            # 15 bps from VWAP = full marks
    return round(100.0 * (0.4 * vol + 0.35 * sep + 0.25 * dist), 1)


def entry_bar(min_quality: float, playbook: Playbook) -> float:
    return min(100.0, min_quality + playbook.quality_bonus)


def passes_quality(score: float, min_quality: float, playbook: Playbook) -> tuple[bool, Optional[str]]:
    bar = entry_bar(min_quality, playbook)
    if not playbook.trade:
        return False, f"playbook {playbook.name}: standing aside"
    if score < bar:
        return False, f"quality {score:.0f} below the {bar:.0f} bar"
    return True, None

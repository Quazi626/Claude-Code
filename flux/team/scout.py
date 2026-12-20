"""Scout: labels the market regime: calm, ranging, nervous or free_fall."""
from __future__ import annotations

from dataclasses import dataclass

import pandas as pd

CALM, RANGING, NERVOUS, FREE_FALL = "calm", "ranging", "nervous", "free_fall"


@dataclass(frozen=True)
class RegimeReading:
    label: str
    why: str
    vix: float
    day_change_pct: float
    efficiency: float


def efficiency_ratio(closes: pd.Series, lookback: int = 30) -> float:
    """Kaufman efficiency: |net move| / sum of |bar moves|. 1 = straight line,
    near 0 = chop."""
    c = closes.iloc[-(lookback + 1):]
    if len(c) < 3:
        return 0.0
    path = c.diff().abs().sum()
    return float(abs(c.iloc[-1] - c.iloc[0]) / path) if path > 0 else 0.0


def classify_regime(vix: float, day_change_pct: float, efficiency: float, thresholds: dict) -> RegimeReading:
    t = thresholds
    if vix >= t["free_fall_vix"] or (
        day_change_pct <= -abs(t["free_fall_day_drop_pct"]) and vix >= t["nervous_vix"]
    ):
        label, why = FREE_FALL, f"VIX {vix:.1f}, day {day_change_pct:+.1f}%: fast selling with fear"
    elif vix >= t["nervous_vix"]:
        label, why = NERVOUS, f"VIX {vix:.1f} is elevated"
    elif vix <= t["calm_vix_max"] and efficiency <= t["ranging_efficiency_max"]:
        label, why = RANGING, f"VIX {vix:.1f} low and price is chopping (efficiency {efficiency:.2f})"
    elif vix <= t["calm_vix_max"]:
        label, why = CALM, f"VIX {vix:.1f} low and price is trending cleanly"
    else:
        label, why = NERVOUS, f"VIX {vix:.1f} between calm and nervous: treated as nervous"
    return RegimeReading(label, why, vix, day_change_pct, efficiency)

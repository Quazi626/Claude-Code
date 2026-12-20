"""Lab / exam: walk-forward testing on real data with fees and slippage.

Tune on one stretch, test on the NEXT stretch the bot has never seen, then roll
forward. Every test period must pass or the bot refuses to trade.

HONESTY LABELS
- Option prices here are Black-Scholes ESTIMATES (flat IV), not a real
  historical options chain. The verdict is stamped "estimated_option_prices".
- Per-regime size/target differences are NOT simulated; the Scout's stand-aside
  and the quality bar are. Treat a pass as necessary, not sufficient.
"""
from __future__ import annotations

import copy
import itertools
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Callable, Optional

import pandas as pd
import pytz

from flux.backtest.engine import Trade, run_backtest
from flux.team.rules import TeamRules
from flux.team.scout import classify_regime, efficiency_ratio
from flux.team.strategist import passes_quality, pick_playbook, quality_score

ET = pytz.timezone("America/New_York")

CRASH_WINDOWS = [
    (date(2020, 2, 19), date(2020, 4, 30)),
    (date(2022, 1, 3), date(2022, 10, 14)),
    (date(2025, 4, 2), date(2025, 4, 30)),
]


def build_engine_cfg(base_cfg, rules: TeamRules):
    """Overlay the user's rules onto the FLUX engine config."""
    raw = copy.deepcopy(base_cfg.raw)
    raw["sizing"] = {**raw.get("sizing", {}),
                     "risk_pct_per_trade": rules.max_position_pct_of_account,
                     "max_contracts_per_trade": 50}
    raw["exits"] = {**raw.get("exits", {}), "stop_loss_pct": rules.stop_loss_pct,
                    "profit_target_pct": 40.0, "time_stop_minutes": 30}
    raw["session_limits"] = {"max_trades_per_session": 1000,
                            "daily_profit_target_usd": rules.approval_cap_usd,
                            "daily_max_loss_usd": rules.daily_loss_limit_usd}
    raw["vix"] = {**raw.get("vix", {}), "full_size_max": 1e9}  # sizing handled by rules
    base_cfg_cls = type(base_cfg)
    return base_cfg_cls(raw=raw, creds=base_cfg.creds,
                        live_trading_confirm_env=base_cfg.live_trading_confirm_env)


def make_signal_filter(rules: TeamRules, vix_daily: pd.Series, min_quality: float) -> Callable:
    """Scout -> Strategist -> quality bar, as one gate for the engine."""
    def _filter(signal, window: pd.DataFrame) -> bool:
        day = signal.timestamp.date()
        try:
            vix = float(vix_daily.get(day, vix_daily.iloc[vix_daily.index.get_indexer([day], method="pad")[0]]))
        except Exception:
            return False  # no VIX = no trade: never guess
        day_open = float(window["open"].iloc[0])
        change = (signal.price - day_open) / day_open * 100.0
        reading = classify_regime(vix, change, efficiency_ratio(window["close"]), rules.regime)
        book = pick_playbook(reading.label)
        score = quality_score(signal.volume, signal.volume_avg, signal.ema_fast,
                              signal.ema_slow, signal.price, signal.vwap)
        ok, _ = passes_quality(score, min_quality, book)
        return ok
    return _filter


def daily_pnl(trades: list[Trade], days: list[date]) -> pd.Series:
    s = pd.Series(0.0, index=pd.Index(days))
    for t in trades:
        d = t.exit_time.date()
        if d in s.index:
            s[d] += t.net_pnl
    return s


def max_drawdown_pct(daily: pd.Series, start_equity: float) -> float:
    eq = start_equity + daily.cumsum()
    eq = pd.concat([pd.Series([start_equity]), eq.reset_index(drop=True)])
    peak = eq.cummax()
    return float(((peak - eq) / peak * 100.0).max())


def buy_hold_drawdown_pct(closes: pd.Series) -> float:
    peak = closes.cummax()
    return float(((peak - closes) / peak * 100.0).max())


@dataclass
class PeriodResult:
    train: tuple[date, date]
    test: tuple[date, date]
    tuned_min_quality: float
    days: int
    traded_days: int
    win_day_rate_pct: float
    avg_daily_pnl: float
    total_pnl: float
    max_dd_pct: float
    buy_hold_dd_pct: float
    covers_crash: bool
    passed: bool
    why_failed: list[str] = field(default_factory=list)


def evaluate_period(trades, days, rules, closes, start_equity) -> dict:
    d = daily_pnl(trades, days)
    wins = int((d >= rules.daily_target_usd).sum())
    rate = wins / len(days) * 100.0 if days else 0.0
    return {
        "rate": rate, "avg": float(d.mean()) if len(d) else 0.0, "total": float(d.sum()),
        "traded": int((d != 0).sum()), "dd": max_drawdown_pct(d, start_equity),
        "bh_dd": buy_hold_drawdown_pct(closes) if len(closes) else 0.0,
    }


def run_exam(
    bars: pd.DataFrame, daily_ohlc: pd.DataFrame, vix_daily: pd.Series, base_cfg,
    rules: TeamRules, *, train_days: int = 126, test_days: int = 42,
    quality_grid: tuple[float, ...] = (60.0, 70.0, 80.0, 90.0),
    progress: Optional[Callable[[str], None]] = None,
) -> tuple[list[PeriodResult], dict]:
    cfg = build_engine_cfg(base_cfg, rules)
    bars = bars.between_time("09:30", "15:59")   # regular session only: no pre/post-market skew
    all_days = sorted(set(bars.index.date))
    periods: list[PeriodResult] = []
    i = 0
    while i + train_days + test_days <= len(all_days):
        tr = all_days[i:i + train_days]
        te = all_days[i + train_days:i + train_days + test_days]

        def run_on(days, q):
            sub = bars[(bars.index.date >= days[0]) & (bars.index.date <= days[-1])]
            return run_backtest(rules.underlying, sub, daily_ohlc, vix_daily, cfg,
                                starting_equity=rules.starting_equity_usd,
                                signal_filter=make_signal_filter(rules, vix_daily, q))

        # TUNE on the training stretch only.
        best_q, best_key = quality_grid[0], (-1.0, 0.0)
        for q in quality_grid:
            tr_trades = run_on(tr, q)
            ev = evaluate_period(tr_trades, tr, rules, pd.Series(dtype=float), rules.starting_equity_usd)
            key = (ev["rate"], ev["total"])
            if key > best_key:
                best_q, best_key = q, key

        # TEST on the next, never-seen stretch.
        te_trades = run_on(te, best_q)
        closes = bars[(bars.index.date >= te[0]) & (bars.index.date <= te[-1])]["close"]
        ev = evaluate_period(te_trades, te, rules, closes, rules.starting_equity_usd)
        why: list[str] = []
        if len(te) < rules.min_test_days_per_period:
            why.append("too_few_days")
        if ev["rate"] < rules.benchmark_win_day_rate_pct:
            why.append(f"win_day_rate_{ev['rate']:.0f}pct_below_{rules.benchmark_win_day_rate_pct:g}")
        if ev["dd"] >= rules.kill_drawdown_pct:
            why.append(f"drawdown_{ev['dd']:.0f}pct_hits_kill_limit")
        covers = any(te[0] <= b and a <= te[-1] for a, b in CRASH_WINDOWS)
        periods.append(PeriodResult(
            (tr[0], tr[-1]), (te[0], te[-1]), best_q, len(te), ev["traded"], ev["rate"],
            ev["avg"], ev["total"], ev["dd"], ev["bh_dd"], covers, not why, why))
        if progress:
            p = periods[-1]
            progress(f"window {len(periods)}: test {p.test[0]}..{p.test[1]} "
                     f"win-day {p.win_day_rate_pct:.0f}% avg/day ${p.avg_daily_pnl:+.0f} -> "
                     f"{'PASS' if p.passed else 'FAIL'}")
        i += test_days

    return periods, verdict(periods, rules)


def verdict(periods: list[PeriodResult], rules: TeamRules) -> dict:
    reasons: list[str] = []
    if not periods:
        reasons.append("not_enough_history_for_even_one_test_period")
    else:
        passing = sum(p.passed for p in periods) / len(periods) * 100.0
        if passing < rules.periods_must_pass_pct:
            failed = [f"{p.test[0]}..{p.test[1]}" for p in periods if not p.passed]
            reasons.append(f"only_{passing:.0f}pct_of_test_periods_pass (failed: {', '.join(failed)})")
        if not any(p.covers_crash for p in periods):
            reasons.append("no_test_period_includes_a_crash")
    return {
        "passed": not reasons,
        "reasons": reasons,
        "generated_at": datetime.now(ET).isoformat(),
        "data_quality": "estimated_option_prices",
        "label": "ESTIMATE: Black-Scholes flat-IV option prices, not a real options chain",
        "periods": len(periods),
    }


def format_table(periods: list[PeriodResult]) -> str:
    head = (f"{'test period':<25}{'q-bar':>6}{'days':>6}{'traded':>8}{'win-day%':>10}"
            f"{'avg/day':>10}{'total':>10}{'maxDD%':>8}{'B&H DD%':>9}{'crash':>7}  result")
    lines = [head, "-" * len(head)]
    for p in periods:
        rng = f"{p.test[0]}..{p.test[1]}"
        res = "PASS" if p.passed else "FAIL: " + ", ".join(p.why_failed)
        lines.append(f"{rng:<25}{p.tuned_min_quality:>6.0f}{p.days:>6}{p.traded_days:>8}"
                     f"{p.win_day_rate_pct:>10.1f}{p.avg_daily_pnl:>10.2f}{p.total_pnl:>10.2f}"
                     f"{p.max_dd_pct:>8.1f}{p.buy_hold_dd_pct:>9.1f}{'yes' if p.covers_crash else '-':>7}  {res}")
    return "\n".join(lines)

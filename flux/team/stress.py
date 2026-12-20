"""Stress tests: flash crash, duplicate orders, missed stop, stale price feed,
API timeout, timezone error, partial fill. Each runs against the real
Shield/Pilot/Governor with a failure-injecting PaperBroker. Uses a throwaway
temp folder and a TEST-ONLY passing exam fixture; nothing real is touched."""
from __future__ import annotations

import tempfile
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytz

from flux.team.broker import PaperBroker
from flux.team.governor import DailyGovernor
from flux.team.journal import Journal
from flux.team.models import OrderIntent, Quote
from flux.team.pilot import Pilot
from flux.team.rules import TeamRules, load_rules
from flux.team.shield import Shield
from flux.team.state import StateStore

ET = pytz.timezone("America/New_York")
T0 = ET.localize(datetime(2026, 12, 15, 10, 30))  # a Tuesday


@dataclass
class StressResult:
    name: str
    what_happened: str
    fix: str
    passed: bool


def world(rules: TeamRules | None = None):
    rules = rules or load_rules()
    tmp = Path(tempfile.mkdtemp(prefix="stress_"))
    state = StateStore(tmp / "state")
    state.set_paper_standing(True)
    state.write_exam_verdict({"passed": True, "generated_at": T0.isoformat(),
                              "data_quality": "test_fixture", "reasons": []})  # TEST ONLY
    gov = DailyGovernor(rules, rules.starting_equity_usd, rules.starting_equity_usd)
    broker = PaperBroker(rules.starting_equity_usd)
    journal = Journal(tmp / "journal", now_fn=lambda: T0)
    return rules, state, gov, broker, journal, Pilot(broker, Shield(rules, state), gov, journal, rules)


def intent(cid="t1", qty=5, price=1.00, stop=None, **kw) -> OrderIntent:
    return OrderIntent(client_id=cid, option_symbol="SPY261215C00600000", right="call",
                       side="buy_to_open", contracts=qty, limit_price=price,
                       stop_price=price * 0.8 if stop is None else stop, **kw)


def q(bid: float, ts: datetime = T0, spread: float = 0.02) -> Quote:
    return Quote(bid, bid + spread, ts)


def flash_crash() -> StressResult:
    rules, state, gov, broker, journal, pilot = world()
    pilot.open_position(intent(), q(1.0), T0)
    crash = q(0.40, T0 + timedelta(seconds=5))
    reason = pilot.exit_reason(crash, T0 + timedelta(seconds=5))
    net = pilot.close_position(reason, crash, T0 + timedelta(seconds=5)) if reason else None
    nxt = pilot.shield.check(intent("t2"), now=T0 + timedelta(seconds=60), quote_ts=T0 + timedelta(seconds=58),
                             equity=gov.equity, settled_cash=broker.settled_cash, governor=gov, seen_client_ids=pilot.seen_ids)
    halted = any(r in nxt.reasons for r in ("daily_loss_limit", "kill_switch_drawdown"))
    ok = reason == "stop_loss" and net is not None and not nxt.approved and halted and state.killed()
    return StressResult("flash crash (option -60% in one tick)",
                        f"stop fired, closed at ${net:+,.2f} (gap past the 20% stop); new entries then blocked: {nxt.reasons}" if net is not None else "no exit",
                        "A stop cannot beat a gap. A gap on a 50% position can cost >15% of a $2,000 account, which trips the kill switch (saved to disk, survives restarts). Consider a smaller size cap if that is too blunt.", ok)


def duplicate_orders() -> StressResult:
    rules, state, gov, broker, journal, pilot = world()
    pilot.open_position(intent("dup"), q(1.0), T0)
    second_while_open = pilot.open_position(intent("dup"), q(1.0), T0)
    pilot.close_position("time_stop", q(1.0), T0 + timedelta(minutes=5))
    reused = pilot.open_position(intent("dup"), q(1.0), T0 + timedelta(minutes=6))
    entries = [o for o in broker.orders.values() if o.side == "buy_to_open"]
    ok = second_while_open is None and reused is None and len(entries) == 1
    return StressResult("duplicate orders", f"{len(entries)} entry order(s) reached the broker; repeat and re-used id both blocked",
                        "Idempotency key per order + one open trade at a time.", ok)


def missed_stop() -> StressResult:
    rules, state, gov, broker, journal, pilot = world()
    pilot.open_position(intent(), q(1.0), T0)
    later = T0 + timedelta(minutes=3)      # monitor loop skipped 3 minutes
    reason = pilot.exit_reason(q(0.55, later), later)
    net = pilot.close_position(reason, q(0.55, later), later) if reason else None
    return StressResult("missed stop (monitor skipped 3 minutes)",
                        f"next check compared CURRENT price to the stop: exit reason {reason}, closed ${net:+,.2f}" if net is not None else "not exited",
                        "Stops are checked against the live price, not the last bar, so a skipped check is caught on the next one.",
                        reason == "stop_loss" and net is not None)


def stale_price_feed() -> StressResult:
    rules, state, gov, broker, journal, pilot = world()
    old = T0 - timedelta(seconds=120)
    blocked = pilot.open_position(intent(), q(1.0, old), T0)
    pilot.open_position(intent("t3"), q(1.0), T0)
    reason = pilot.exit_reason(q(0.95, T0), T0 + timedelta(seconds=120))
    return StressResult("stale price feed (120s old)",
                        f"entry on old price blocked: {blocked is None}; open trade with dead feed -> exit reason {reason}",
                        "No entries on prices older than 15s; an open trade whose feed is 60s stale is closed.",
                        blocked is None and reason == "stale_price_feed")


def api_timeout() -> StressResult:
    rules, state, gov, broker, journal, pilot = world()
    broker.fail_mode = "timeout_after_fill"
    pos = pilot.open_position(intent("to1"), q(1.0), T0)
    after_fill_ok = pos is not None and broker.place_calls == 1 and pos.contracts == 5
    rules2, s2, g2, b2, j2, p2 = world()
    b2.fail_mode = "timeout_before_fill"
    pos2 = p2.open_position(intent("to2"), q(1.0), T0)
    before_fill_ok = pos2 is not None and len([o for o in b2.orders.values()]) == 1
    return StressResult("API timeout (both ways)",
                        f"timeout AFTER fill: 1 order, position kept ({after_fill_ok}); timeout BEFORE fill: retried once, 1 order ({before_fill_ok})",
                        "On any timeout the Pilot asks the broker what happened before retrying, so one order never becomes two.",
                        after_fill_ok and before_fill_ok)


def timezone_error() -> StressResult:
    rules, state, gov, broker, journal, pilot = world()
    utc_935_et = datetime(2026, 12, 15, 14, 35, tzinfo=timezone.utc)   # = 09:35 ET
    d1 = pilot.shield.check(intent("z1"), now=utc_935_et, quote_ts=utc_935_et, equity=2000,
                            settled_cash=2000, governor=gov, seen_client_ids=set())
    d2 = pilot.shield.check(intent("z2"), now=datetime(2026, 12, 15, 10, 30), quote_ts=T0, equity=2000,
                            settled_cash=2000, governor=gov, seen_client_ids=set())
    ok = (not d1.approved and "before_entry_window" in d1.reasons
          and not d2.approved and any("naive" in r for r in d2.reasons))
    return StressResult("timezone error",
                        f"UTC 14:35 read as 09:35 ET -> {d1.reasons}; naive time -> {d2.reasons}",
                        "Every time is converted to US Eastern; times with no timezone are refused.", ok)


def partial_fill() -> StressResult:
    rules, state, gov, broker, journal, pilot = world()
    broker.partial_fill_qty = 2
    pos = pilot.open_position(intent("pf", qty=5), q(1.0), T0)
    ok = pos is not None and pos.contracts == 2 and abs(broker.cash - 1800.0) < 1e-6
    return StressResult("partial fill (2 of 5)",
                        f"position held {pos.contracts if pos else 0} contract(s); remainder cancelled; cash ${broker.cash:,.0f}",
                        "Only the filled quantity is tracked and stopped; the unfilled rest is cancelled.", ok)


ALL = [flash_crash, duplicate_orders, missed_stop, stale_price_feed, api_timeout, timezone_error, partial_fill]


def run_all() -> list[StressResult]:
    return [f() for f in ALL]


def format_results(results: list[StressResult]) -> str:
    out = []
    for r in results:
        out += [f"[{'PASS' if r.passed else 'FAIL'}] {r.name}", f"   what happened: {r.what_happened}", f"   fix: {r.fix}", ""]
    return "\n".join(out)

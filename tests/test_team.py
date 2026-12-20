"""Tests for the AI trading team. Any fabricated price data below is used ONLY
to check code mechanics; it says nothing about performance."""
from datetime import date, datetime, timedelta

import numpy as np
import pandas as pd
import pytest
import pytz

from flux.config import load_config
from flux.team import stress
from flux.team.governor import DailyGovernor
from flux.team.journal import Journal
from flux.team.lab import PeriodResult, run_exam, verdict
from flux.team.models import OrderIntent, Quote
from flux.team.night_shift import candidates, closed_trades, write_report
from flux.team.rules import TeamRules, load_rules
from flux.team.scout import CALM, FREE_FALL, NERVOUS, RANGING, classify_regime
from flux.team.shield import Shield
from flux.team.state import StateStore
from flux.team.strategist import passes_quality, pick_playbook, quality_score

ET = pytz.timezone("America/New_York")
T0 = ET.localize(datetime(2026, 12, 15, 10, 30))


def gov(rules=None, equity=2000.0):
    r = rules or load_rules()
    return DailyGovernor(r, equity, equity)


# ---------------------------------------------------------------- rules
def test_rules_match_what_the_user_asked_for():
    r = load_rules()
    assert (r.starting_equity_usd, r.cash_account_only) == (2000, True)
    assert (r.max_position_pct_of_account, r.stop_loss_pct) == (50, 20)
    assert (r.daily_target_usd, r.approval_cap_usd) == (200, 500)
    assert r.benchmark_win_day_rate_pct == 60 and r.mode == "paper"


def test_unknown_rule_key_is_rejected(tmp_path):
    p = tmp_path / "r.yaml"
    p.write_text("stop_loss_pcnt: 20\n")
    with pytest.raises(ValueError):
        load_rules(p)


# ------------------------------------------------------------- governor
def test_trading_continues_after_200_target():
    g = gov()
    g.record_close(250)
    assert g.can_open() == (True, None)


def test_over_500_needs_approval_for_new_trades_then_one_shot():
    g = gov()
    g.record_close(520)
    ok, why = g.can_open()
    assert not ok and why == "needs_your_approval_over_cap"
    g.grant_approval()
    assert g.can_open()[0]
    g.record_open()
    assert not g.can_open()[0]            # approval was for ONE trade


def test_open_trade_may_run_past_500_but_must_not_close_below_it():
    g = gov()
    g.update_open_pnl(620)                # crossed the cap while open
    assert g.cap_latched and not g.floor_exit_due()
    g.update_open_pnl(540)
    assert not g.floor_exit_due()         # still above the floor: keep running
    g.update_open_pnl(499)
    assert g.floor_exit_due()             # floor hit: must exit


def test_cap_stays_latched_after_floor_exit():
    g = gov()
    g.update_open_pnl(600)
    g.update_open_pnl(498)
    g.record_close(498)
    assert not g.can_open()[0]            # still needs approval


def test_daily_loss_limit_blocks_new_trades():
    g = gov()
    g.record_close(-200)
    assert g.loss_limit_hit() and g.can_open() == (False, "daily_loss_limit")


def test_15pct_drawdown_kills():
    g = gov()
    g.record_close(-301)                  # 2000 -> 1699 = 15.05% down
    assert g.killed and g.can_open() == (False, "kill_switch_drawdown")


# --------------------------------------------------------------- shield
def make_shield(tmp_path, paper=True, exam=True):
    rules = load_rules()
    st = StateStore(tmp_path)
    if paper:
        st.set_paper_standing(True)
    if exam:
        st.write_exam_verdict({"passed": True, "generated_at": T0.isoformat(),
                               "data_quality": "test_fixture", "reasons": []})
    return rules, st, Shield(rules, st)


def buy(**kw):
    base = dict(client_id="a", option_symbol="SPY", right="call", side="buy_to_open",
                contracts=5, limit_price=1.0, stop_price=0.8)
    base.update(kw)
    return OrderIntent(**base)


def check(shield, intent, g=None, **kw):
    args = dict(now=T0, quote_ts=T0, equity=2000.0, settled_cash=2000.0,
                governor=g or gov(), seen_client_ids=set())
    args.update(kw)
    return shield.check(intent, **args)


def test_shield_approves_a_clean_trade(tmp_path):
    _, _, s = make_shield(tmp_path)
    assert check(s, buy()).approved


def test_shield_refuses_without_a_passing_exam(tmp_path):
    _, _, s = make_shield(tmp_path, exam=False)
    d = check(s, buy())
    assert not d.approved and any("exam_gate" in r for r in d.reasons)


def test_shield_refuses_without_standing_permission(tmp_path):
    _, _, s = make_shield(tmp_path, paper=False)
    assert "no_standing_paper_permission_from_you" in check(s, buy()).reasons


def test_shield_blocks_position_over_50pct(tmp_path):
    _, _, s = make_shield(tmp_path)
    d = check(s, buy(contracts=11))       # $1,100 > $1,000
    assert any("over_50pct" in r for r in d.reasons)


def test_shield_blocks_margin_use(tmp_path):
    _, _, s = make_shield(tmp_path)
    d = check(s, buy(), settled_cash=300.0)
    assert "not_enough_settled_cash_no_margin" in d.reasons


def test_shield_requires_stop_no_looser_than_20pct(tmp_path):
    _, _, s = make_shield(tmp_path)
    assert "no_stop_attached" in check(s, buy(stop_price=None)).reasons
    assert any("stop_looser" in r for r in check(s, buy(stop_price=0.5)).reasons)


def test_shield_blocks_multi_leg_and_short(tmp_path):
    _, _, s = make_shield(tmp_path)
    assert "only_single_leg_orders_allowed" in check(s, buy(legs=2)).reasons
    assert any("only_buy_to_open" in r for r in check(s, buy(side="sell_to_open")).reasons)


def test_shield_blocks_stale_quote_and_early_time(tmp_path):
    _, _, s = make_shield(tmp_path)
    assert any("stale_price" in r for r in check(s, buy(), quote_ts=T0 - timedelta(seconds=60)).reasons)
    early = ET.localize(datetime(2026, 12, 15, 9, 31))
    assert "before_entry_window" in check(s, buy(), now=early, quote_ts=early).reasons


def test_shield_reports_every_reason_not_just_the_first(tmp_path):
    _, _, s = make_shield(tmp_path, paper=False, exam=False)
    assert len(check(s, buy(stop_price=None)).reasons) >= 3


def test_shield_always_lets_protective_exits_through(tmp_path):
    _, st, s = make_shield(tmp_path, paper=False, exam=False)
    st.set_killed("test")
    sell = OrderIntent("x", "SPY", "call", "sell_to_close", 5, 0.5, protective=True)
    assert check(s, sell).approved


def test_live_mode_needs_go_live_and_per_order_approval(tmp_path):
    rules = TeamRules(mode="live")
    st = StateStore(tmp_path)
    st.write_exam_verdict({"passed": True, "generated_at": T0.isoformat(), "data_quality": "x", "reasons": []})
    s = Shield(rules, st)
    d = check(s, buy())
    assert "live_mode_but_you_have_not_typed_go_live" in d.reasons
    assert "live_order_needs_your_approval" in d.reasons
    (tmp_path / "go_live.txt").write_text("go live")
    aid = st.request_approval("order", "buy 5")
    assert "live_order_needs_your_approval" in check(s, buy(approval_id=aid)).reasons
    st.decide(aid, True)
    assert check(s, buy(approval_id=aid)).approved


# --------------------------------------------------------- scout/strategist
TH = load_rules().regime


def test_scout_labels():
    assert classify_regime(14, 0.2, 0.6, TH).label == CALM
    assert classify_regime(14, 0.0, 0.1, TH).label == RANGING
    assert classify_regime(24, -0.5, 0.5, TH).label == NERVOUS
    assert classify_regime(33, -1.0, 0.5, TH).label == FREE_FALL
    assert classify_regime(24, -2.5, 0.5, TH).label == FREE_FALL


def test_free_fall_stands_aside_and_quality_gate_works():
    book = pick_playbook(FREE_FALL)
    assert not passes_quality(100, 70, book)[0]
    calm = pick_playbook(CALM)
    great = quality_score(300, 100, 601, 600, 600, 598)
    weak = quality_score(100, 100, 600.01, 600, 600, 599.99)
    assert passes_quality(great, 70, calm)[0] and not passes_quality(weak, 70, calm)[0]
    assert pick_playbook(NERVOUS).size_multiplier == 0.5 and pick_playbook(NERVOUS).min_dte == 1


# ------------------------------------------------------------- stress tests
@pytest.mark.parametrize("fn", stress.ALL, ids=[f.__name__ for f in stress.ALL])
def test_stress(fn):
    r = fn()
    assert r.passed, r.what_happened


def test_pilot_cap_floor_exit_fires_before_the_20pct_stop():
    rules, state, g, broker, journal, pilot = stress.world()
    g.realized = 400.0                                   # earlier winners today
    pilot.open_position(stress.intent(qty=5), stress.q(1.0), T0)
    t1 = T0 + timedelta(minutes=1)
    assert pilot.exit_reason(stress.q(1.30, t1), t1) is None     # day ~ $547: crossed the cap, keep running
    assert g.cap_latched
    t2 = T0 + timedelta(minutes=2)
    # day total ~ $492 (< $500) but price 1.19 is nowhere near the 0.80 stop
    assert pilot.exit_reason(stress.q(1.19, t2), t2) == "cap_floor"


# ------------------------------------------------------------ cycle / team
def _bars(n=40, start=600.0):
    idx = pd.date_range(T0.replace(hour=9, minute=30), periods=n, freq="5min", tz=ET)
    c = start + np.arange(n) * 0.05
    return pd.DataFrame({"open": c, "high": c + .1, "low": c - .1, "close": c, "volume": 1000.0}, index=idx)


def test_team_cycle_opens_then_exits_on_stop_and_journals_reasons(tmp_path):
    from flux.team.cycle import Team
    from flux.signals.flux import FluxSignal
    rules, state, g, broker, journal, pilot = stress.world()
    bars = _bars()
    sig = FluxSignal("SPY", T0, "call", 600.0, 599.0, 601.0, 600.0, 3000.0, 1000.0, "R1", 600.0)
    team = Team(pilot, signal_fn=lambda *a, **k: sig)
    provider = lambda d, spot, dte: ("SPY261215C00600000", stress.q(1.00))
    assert team.step(T0, bars, None, 15.0, provider) == "opened"
    assert pilot.position.contracts == 9          # floor($1,000 / ($1.02 ask x 100))
    t1 = T0 + timedelta(minutes=1)
    assert team.step(t1, bars, None, 15.0, provider, stress.q(0.50, t1)) == "closed: stop_loss"
    rows = journal.read_all()
    assert {"opened", "closed"} <= {r["event"] for r in rows}
    assert all(r["why"] for r in rows)


def test_team_stands_aside_in_free_fall():
    from flux.team.cycle import Team
    rules, state, g, broker, journal, pilot = stress.world()
    team = Team(pilot, signal_fn=lambda *a, **k: pytest.fail("must not even look for signals"))
    out = team.step(T0, _bars(), None, 35.0, lambda *a: None)
    assert out.startswith("standing aside")


# --------------------------------------------------------------- exam logic
def _pr(passed, covers=True):
    d = date(2022, 1, 1)
    return PeriodResult((d, d), (d, d), 70, 42, 30, 65.0, 210.0, 9000.0, 8.0, 5.0, covers, passed, [])


def test_exam_verdict_requires_every_period_and_a_crash():
    rules = load_rules()
    assert verdict([_pr(True), _pr(True)], rules)["passed"]
    v = verdict([_pr(True), _pr(False)], rules)
    assert not v["passed"] and "only_50pct" in v["reasons"][0]
    assert "no_test_period_includes_a_crash" in verdict([_pr(True, covers=False)], rules)["reasons"]
    assert not verdict([], rules)["passed"]


def test_exam_runs_end_to_end_on_fabricated_bars_mechanics_only():
    # Fabricated random-walk data: proves the pipeline runs, nothing more.
    rng = np.random.default_rng(1)
    days = [d.date() for d in pd.bdate_range("2024-01-02", periods=16)]
    frames, price = [], 600.0
    for d in days:
        idx = pd.date_range(ET.localize(datetime(d.year, d.month, d.day, 9, 30)), periods=78, freq="5min")
        steps = rng.normal(0, 0.25, len(idx)).cumsum()
        c = price + steps
        price = float(c[-1])
        frames.append(pd.DataFrame({"open": c, "high": c + .1, "low": c - .1, "close": c,
                                    "volume": rng.integers(800, 3000, len(idx)).astype(float)}, index=idx))
    bars = pd.concat(frames)
    daily = pd.DataFrame({"open": 600.0, "high": 603.0, "low": 597.0, "close": 600.0}, index=days)
    vix = pd.Series(16.0, index=days)
    periods, v = run_exam(bars, daily, vix, load_config(), load_rules(), train_days=8, test_days=4,
                          quality_grid=(60.0, 80.0))
    assert len(periods) == 2 and "ESTIMATE" in v["label"]
    assert not v["passed"]            # no crash in fabricated data: must not pass


# ------------------------------------------------------------- night shift
def test_night_shift_writes_ideas_and_applies_nothing(tmp_path):
    j = Journal(tmp_path)
    for i in range(4):
        j.write("opened", "x", option=f"o{i}", right="call", regime="ranging", quality=72)
        j.write("closed", "stop_loss", option=f"o{i}", net_pnl=-60.0)
    trades = closed_trades(j.read_all())
    assert len(trades) == 4 and candidates(trades)
    path = write_report(trades, tmp_path / "improvements.md")
    text = path.read_text()
    assert "Nothing here has been applied" in text and "in-sample" in text


def test_night_shift_with_no_trades_says_so(tmp_path):
    assert "No closed trades" in write_report([], tmp_path / "i.md").read_text()

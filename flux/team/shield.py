"""Shield: checks the kill switch, size, stop, drawdown and every money rule
before EVERY order. It never edits anything; it only approves or blocks, and
it reports every reason, not just the first.

Protective exits (stop, floor, loss limit, kill, force-close) are always
allowed through: blocking a risk-reducing order would be the unsafe choice.
"""
from __future__ import annotations

from datetime import datetime
from typing import Optional

import pytz

from flux.team.governor import DailyGovernor
from flux.team.models import OrderIntent, ShieldDecision
from flux.team.rules import TeamRules
from flux.team.state import StateStore

ET = pytz.timezone("America/New_York")


def to_et(dt: datetime) -> datetime:
    """Refuse naive datetimes: a time with no timezone is a bug waiting to
    place an order at the wrong hour."""
    if dt.tzinfo is None:
        raise ValueError("naive datetime (no timezone) refused")
    return dt.astimezone(ET)


def _hhmm(s: str):
    h, m = s.split(":")
    return int(h), int(m)


class Shield:
    def __init__(self, rules: TeamRules, state: StateStore):
        self.rules = rules
        self.state = state

    def check(
        self,
        intent: OrderIntent,
        *,
        now: datetime,
        quote_ts: Optional[datetime],
        equity: float,
        settled_cash: float,
        governor: DailyGovernor,
        seen_client_ids: set[str],
    ) -> ShieldDecision:
        r = self.rules
        reasons: list[str] = []

        # Single-leg only, always.
        if intent.legs != 1:
            reasons.append("only_single_leg_orders_allowed")
        if intent.side not in ("buy_to_open", "sell_to_close"):
            reasons.append("only_buy_to_open_or_sell_to_close_allowed")
        if intent.contracts <= 0:
            reasons.append("contracts_must_be_positive")

        # Duplicate protection.
        if intent.client_id in seen_client_ids:
            reasons.append("duplicate_order_id")

        # Protective exits skip the rest: they only reduce risk.
        if intent.side == "sell_to_close":
            return ShieldDecision(not reasons, reasons)

        # ---- everything below applies to NEW positions ----
        try:
            now_et = to_et(now)
        except ValueError as e:
            return ShieldDecision(False, reasons + [str(e)])

        if self.state.killed() or governor.killed:
            reasons.append("kill_switch_active")

        # Exam gate: the bot refuses to trade until it has passed.
        if r.mode == "live" or not r.allow_paper_without_exam:
            ok, why = self.state.exam_ok(now_et, r.exam_max_age_days, r.allow_estimated_option_prices)
            if not ok:
                reasons.append(f"exam_gate: {why}")

        # Permission.
        if r.mode == "live":
            if not self.state.go_live_typed():
                reasons.append("live_mode_but_you_have_not_typed_go_live")
            if r.live_permission == "each_order" and self.state.approval_status(intent.approval_id) != "approved":
                reasons.append("live_order_needs_your_approval")
        else:
            if r.paper_permission == "standing" and not self.state.paper_standing():
                reasons.append("no_standing_paper_permission_from_you")
            if r.paper_permission == "each_order" and self.state.approval_status(intent.approval_id) != "approved":
                reasons.append("paper_order_needs_your_approval")

        # Time gates (Eastern).
        h, m = _hhmm(r.no_entries_before)
        fh, fm = _hhmm(r.force_close_by)
        t = (now_et.hour, now_et.minute)
        if t < (h, m):
            reasons.append("before_entry_window")
        if t >= (fh, fm):
            reasons.append("after_force_close_time")
        if now_et.weekday() >= 5:
            reasons.append("weekend")

        # Daily limits.
        ok, why = governor.can_open()
        if not ok:
            reasons.append(why or "daily_limit")

        # Stop must exist and be no looser than the rule.
        if intent.stop_price is None:
            reasons.append("no_stop_attached")
        else:
            loosest = intent.limit_price * (1 - r.stop_loss_pct / 100.0)
            if intent.stop_price < loosest - 1e-9:
                reasons.append(f"stop_looser_than_{r.stop_loss_pct:g}pct")
            if intent.stop_price >= intent.limit_price:
                reasons.append("stop_not_below_entry")

        # Size & cash (no margin).
        cost = intent.limit_price * 100 * intent.contracts
        if cost > equity * r.max_position_pct_of_account / 100.0 + 1e-9:
            reasons.append(f"position_over_{r.max_position_pct_of_account:g}pct_of_account")
        if r.cash_account_only and cost > settled_cash + 1e-9:
            reasons.append("not_enough_settled_cash_no_margin")

        # Fresh price only.
        if quote_ts is None:
            reasons.append("no_quote_timestamp")
        else:
            try:
                age = (now_et - to_et(quote_ts)).total_seconds()
                if age > r.max_quote_age_seconds:
                    reasons.append(f"stale_price_{age:.0f}s_old")
                if age < -2:
                    reasons.append("quote_timestamp_in_the_future")
            except ValueError as e:
                reasons.append(f"quote_{e}")

        return ShieldDecision(not reasons, reasons)

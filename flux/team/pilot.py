"""Pilot: sends orders to the broker, only after the Shield approves.

Handles the ugly cases deliberately: duplicate ids, API timeouts (reconcile
before retrying so you never get two orders), partial fills (keep only what
filled, cancel the rest) and exits for stop / floor / loss limit / stale feed.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Optional

from flux.team.broker import Broker, BrokerOrder
from flux.team.governor import DailyGovernor
from flux.team.journal import Journal
from flux.team.models import OrderIntent, Quote
from flux.team.rules import TeamRules
from flux.team.shield import Shield, to_et

FEE_PER_CONTRACT = 0.65


@dataclass
class Position:
    option_symbol: str
    right: str
    contracts: int
    entry_price: float
    stop_price: float
    opened_at: datetime
    target_price: Optional[float] = None
    time_stop_minutes: Optional[int] = None
    fees: float = 0.0


class Pilot:
    def __init__(self, broker: Broker, shield: Shield, governor: DailyGovernor,
                 journal: Journal, rules: TeamRules, fee_per_contract: float = FEE_PER_CONTRACT):
        self.broker, self.shield, self.gov = broker, shield, governor
        self.journal, self.rules = journal, rules
        self.fee = fee_per_contract
        self.position: Optional[Position] = None
        self.seen_ids: set[str] = set()

    # ------------------------------------------------------------------ entry
    def open_position(self, intent: OrderIntent, quote: Quote, now: datetime,
                      target_price: Optional[float] = None,
                      time_stop_minutes: Optional[int] = None,
                      meta: Optional[dict] = None) -> Optional[Position]:
        if self.position is not None:
            self.journal.write("entry_blocked", "a trade is already open", client_id=intent.client_id)
            return None
        decision = self.shield.check(
            intent, now=now, quote_ts=quote.ts, equity=self.gov.equity,
            settled_cash=self.broker.settled_cash, governor=self.gov,
            seen_client_ids=self.seen_ids)
        if not decision:
            self.journal.write("shield_blocked", "; ".join(decision.reasons),
                               client_id=intent.client_id, option=intent.option_symbol)
            return None
        order = self._send(intent)
        if order is None or order.filled <= 0:
            self.journal.write("entry_failed", "no fill", client_id=intent.client_id)
            return None
        if order.status == "partial":
            order = self.broker.cancel_order(intent.client_id)
            self.journal.write("partial_fill", f"filled {order.filled} of {order.requested}; rest cancelled",
                               client_id=intent.client_id)
        stop = order.avg_price * (1 - self.rules.stop_loss_pct / 100.0)
        self.position = Position(intent.option_symbol, intent.right, order.filled, order.avg_price,
                                 round(stop, 4), to_et(now), target_price, time_stop_minutes,
                                 fees=self.fee * order.filled)
        self.gov.record_open()
        self.journal.write("opened", intent.reason or "entry approved by Shield",
                           option=intent.option_symbol, contracts=order.filled,
                           price=order.avg_price, stop=self.position.stop_price,
                           right=intent.right, **(meta or {}))
        return self.position

    def _send(self, intent: OrderIntent) -> Optional[BrokerOrder]:
        """Send once. On a timeout, ask the broker what happened BEFORE any
        retry, so an order that went through is never sent twice."""
        self.seen_ids.add(intent.client_id)
        for attempt in range(3):
            try:
                return self.broker.place_order(intent)
            except TimeoutError as e:
                self.journal.write("api_timeout", f"{e}; reconciling before retry", client_id=intent.client_id)
                existing = self.broker.get_order_by_client_id(intent.client_id)
                if existing is not None:
                    return existing
        return None

    # ---------------------------------------------------------------- monitor
    def exit_reason(self, quote: Optional[Quote], now: datetime) -> Optional[str]:
        """Why the open trade should close right now, or None. Compares the
        CURRENT price to the stop (not the last bar), so a skipped check is
        caught on the very next one."""
        p = self.position
        if p is None:
            return None
        if self.shield.state.killed() or self.gov.killed:
            return "kill_switch"
        now_et = to_et(now)
        if quote is None or (now_et - to_et(quote.ts)).total_seconds() >= self.rules.stale_feed_flatten_seconds:
            return "stale_price_feed"
        price = quote.bid
        open_pnl = (price - p.entry_price) * 100 * p.contracts - p.fees
        self.gov.update_open_pnl(open_pnl)
        if price <= p.stop_price:
            return "stop_loss"
        if self.gov.loss_limit_hit():
            return "daily_loss_limit"
        if self.gov.floor_exit_due():
            return "cap_floor"
        fh, fm = map(int, self.rules.force_close_by.split(":"))
        if (now_et.hour, now_et.minute) >= (fh, fm):
            return "force_close"
        if p.target_price is not None and price >= p.target_price:
            return "profit_target"
        if p.time_stop_minutes is not None and (now_et - p.opened_at).total_seconds() / 60 >= p.time_stop_minutes:
            return "time_stop"
        return None

    def close_position(self, reason: str, quote: Quote, now: datetime) -> Optional[float]:
        p = self.position
        if p is None:
            return None
        # Marketable limit a little under the bid so a protective exit fills.
        limit = max(round(quote.bid * 0.98, 2), 0.01)
        intent = OrderIntent(
            client_id=f"exit-{p.option_symbol}-{to_et(now).isoformat()}-{reason}",
            option_symbol=p.option_symbol, right=p.right, side="sell_to_close",
            contracts=p.contracts, limit_price=limit, protective=True, reason=reason)
        decision = self.shield.check(
            intent, now=now, quote_ts=quote.ts, equity=self.gov.equity,
            settled_cash=self.broker.settled_cash, governor=self.gov,
            seen_client_ids=self.seen_ids)
        if not decision:
            self.journal.write("exit_blocked", "; ".join(decision.reasons), reason=reason)
            return None
        order = self._send(intent)
        if order is None or order.filled <= 0:
            self.journal.write("exit_failed", "exit order did not fill: will retry next check", reason=reason)
            return None
        net = (order.avg_price - p.entry_price) * 100 * order.filled - p.fees - self.fee * order.filled
        self.gov.record_close(net)
        if self.gov.killed:
            self.shield.state.set_killed(f"drawdown kill after {reason}, equity ${self.gov.equity:,.2f}")
        slip = (p.stop_price - order.avg_price) if reason == "stop_loss" else 0.0
        self.journal.write("closed", reason, option=p.option_symbol, contracts=order.filled,
                           entry=p.entry_price, exit=order.avg_price, net_pnl=round(net, 2),
                           stop_slippage_per_share=round(slip, 4), day_total=round(self.gov.day_total, 2))
        self.position = None
        return net

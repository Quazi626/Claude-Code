"""Broker interface + an in-memory PaperBroker.

The PaperBroker is the safe default: it never touches real money. It can also
inject failures (timeouts, partial fills) so the stress tests are real tests.
Options proceeds settle next business day (cash account)."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional, Protocol

from flux.team.models import OrderIntent


@dataclass
class BrokerOrder:
    client_id: str
    option_symbol: str
    side: str
    requested: int
    filled: int
    avg_price: float
    status: str  # "filled" | "partial" | "cancelled" | "open"


class Broker(Protocol):
    def place_order(self, intent: OrderIntent) -> BrokerOrder: ...
    def get_order_by_client_id(self, client_id: str) -> Optional[BrokerOrder]: ...
    def cancel_order(self, client_id: str) -> BrokerOrder: ...
    @property
    def settled_cash(self) -> float: ...


class PaperBroker:
    def __init__(self, cash: float):
        self.cash = cash
        self.unsettled = 0.0
        self.orders: dict[str, BrokerOrder] = {}
        self.place_calls = 0
        # failure injection ------------------------------------------------
        self.fail_mode: Optional[str] = None   # "timeout_after_fill" | "timeout_before_fill"
        self.partial_fill_qty: Optional[int] = None

    @property
    def settled_cash(self) -> float:
        return self.cash

    def roll_to_next_day(self) -> None:
        self.cash += self.unsettled
        self.unsettled = 0.0

    def place_order(self, intent: OrderIntent) -> BrokerOrder:
        self.place_calls += 1
        if self.fail_mode == "timeout_before_fill":
            self.fail_mode = None
            raise TimeoutError("broker API timed out (order NOT received)")
        if intent.client_id in self.orders:        # broker-side idempotency
            return self.orders[intent.client_id]
        qty = intent.contracts
        status = "filled"
        if self.partial_fill_qty is not None and intent.side == "buy_to_open":
            qty = min(self.partial_fill_qty, intent.contracts)
            status = "partial" if qty < intent.contracts else "filled"
        value = qty * 100 * intent.limit_price
        if intent.side == "buy_to_open":
            self.cash -= value
        else:
            self.unsettled += value
        order = BrokerOrder(intent.client_id, intent.option_symbol, intent.side,
                            intent.contracts, qty, intent.limit_price, status)
        self.orders[intent.client_id] = order
        if self.fail_mode == "timeout_after_fill":
            self.fail_mode = None
            raise TimeoutError("broker API timed out (order WAS received and filled)")
        return order

    def get_order_by_client_id(self, client_id: str) -> Optional[BrokerOrder]:
        return self.orders.get(client_id)

    def cancel_order(self, client_id: str) -> BrokerOrder:
        o = self.orders[client_id]
        if o.status == "partial":
            o.status = "cancelled"      # remainder cancelled; filled part stays
        return o

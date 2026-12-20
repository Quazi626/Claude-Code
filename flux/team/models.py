"""Shared plain data types for the team."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Optional


@dataclass(frozen=True)
class Quote:
    bid: float
    ask: float
    ts: datetime  # timezone-aware

    @property
    def mid(self) -> float:
        return (self.bid + self.ask) / 2.0


@dataclass(frozen=True)
class OrderIntent:
    client_id: str                 # idempotency key: same id = same order, never two
    option_symbol: str
    right: str                     # "call" | "put"
    side: str                      # "buy_to_open" | "sell_to_close"
    contracts: int
    limit_price: float             # per share
    stop_price: Optional[float] = None   # required on buy_to_open
    protective: bool = False       # risk-reducing exit (stop, floor, kill, force-close)
    approval_id: Optional[str] = None    # needed for live orders
    reason: str = ""
    legs: int = 1                  # must be 1: single-leg only


@dataclass
class ShieldDecision:
    approved: bool
    reasons: list[str] = field(default_factory=list)

    def __bool__(self) -> bool:
        return self.approved

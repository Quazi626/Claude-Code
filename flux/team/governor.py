"""Daily money governor: +$200 goal, +$500 approval cap with a floor on the
trade that crosses it, -$200 daily loss limit, 15% drawdown kill.

Pure state + arithmetic (no I/O) so the Shield, Pilot and backtests share it.
"""
from __future__ import annotations

from dataclasses import dataclass, asdict
from typing import Optional

from flux.team.rules import TeamRules


@dataclass
class DailyGovernor:
    rules: TeamRules
    start_equity: float            # equity at the start of this day
    peak_equity: float             # highest end-of-trade equity ever seen
    realized: float = 0.0          # today's closed P&L, net of costs
    open_pnl: float = 0.0          # today's unrealized P&L on the open trade
    cap_latched: bool = False      # day total has reached the approval cap
    approvals_left: int = 0        # user approvals for NEW trades after the cap
    killed: bool = False
    trades_opened: int = 0

    # -- derived ----------------------------------------------------------
    @property
    def day_total(self) -> float:
        return self.realized + self.open_pnl

    @property
    def equity(self) -> float:
        return self.start_equity + self.realized

    # -- updates ----------------------------------------------------------
    def update_open_pnl(self, open_pnl: float) -> None:
        self.open_pnl = open_pnl
        if self.day_total >= self.rules.approval_cap_usd:
            self.cap_latched = True

    def record_open(self) -> None:
        self.trades_opened += 1
        if self.cap_latched and self.approvals_left > 0:
            self.approvals_left -= 1

    def record_close(self, net_pnl: float) -> None:
        self.realized += net_pnl
        self.open_pnl = 0.0
        if self.realized >= self.rules.approval_cap_usd:
            self.cap_latched = True
        self.peak_equity = max(self.peak_equity, self.equity)
        if self.equity <= self.peak_equity * (1 - self.rules.kill_drawdown_pct / 100.0):
            self.killed = True

    def grant_approval(self) -> None:
        """The user approved ONE more new trade after the cap."""
        self.approvals_left += 1

    # -- questions --------------------------------------------------------
    def loss_limit_hit(self) -> bool:
        return self.day_total <= -abs(self.rules.daily_loss_limit_usd)

    def floor_exit_due(self) -> bool:
        """A trade that took the day past the cap may run, but must not close
        with the day's total below the cap."""
        return self.cap_latched and self.day_total < self.rules.approval_cap_usd

    def can_open(self) -> tuple[bool, Optional[str]]:
        if self.killed:
            return False, "kill_switch_drawdown"
        if self.loss_limit_hit():
            return False, "daily_loss_limit"
        if self.cap_latched and self.approvals_left <= 0:
            return False, "needs_your_approval_over_cap"
        return True, None

    def to_dict(self) -> dict:
        d = asdict(self)
        d.pop("rules")
        return d

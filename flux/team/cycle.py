"""One decision cycle for the whole team:
Pilot checks the open trade -> Scout labels the regime -> Strategist picks the
playbook and scores quality -> signal -> Pilot (via Shield) places the order.

Market data comes in through `option_provider`, so this runs identically on
live paper quotes, recorded data, or a test fixture."""
from __future__ import annotations

import math
from datetime import datetime
from typing import Callable, Optional

import pandas as pd

from flux.signals.flux import evaluate_signal
from flux.team.models import OrderIntent, Quote
from flux.team.pilot import Pilot
from flux.team.scout import classify_regime, efficiency_ratio
from flux.team.strategist import entry_bar, pick_playbook, quality_score

# option_provider(direction, spot, min_dte) -> (option_symbol, Quote) | None
OptionProvider = Callable[[str, float, int], Optional[tuple[str, Quote]]]


class Team:
    def __init__(self, pilot: Pilot, signal_fn=evaluate_signal):
        self.pilot, self.signal_fn = pilot, signal_fn
        self.rules, self.journal = pilot.rules, pilot.journal
        self._n = 0

    def step(self, now: datetime, bars: pd.DataFrame, pivots, vix: float,
             option_provider: OptionProvider, current_quote: Optional[Quote] = None) -> str:
        """Returns a short status string for the log."""
        # 1. Manage the open trade first. Exits never wait on a signal.
        if self.pilot.position is not None:
            reason = self.pilot.exit_reason(current_quote, now)
            if reason and current_quote is not None:
                self.pilot.close_position(reason, current_quote, now)
                return f"closed: {reason}"
            if reason:   # no quote at all: cannot price an exit, say so loudly
                self.journal.write("exit_needed_no_quote", reason)
                return f"exit needed ({reason}) but no quote"
            return "holding"

        # 2. Scout
        day_open = float(bars["open"].iloc[0])
        spot = float(bars["close"].iloc[-1])
        reading = classify_regime(vix, (spot - day_open) / day_open * 100.0,
                                  efficiency_ratio(bars["close"]), self.rules.regime)
        book = pick_playbook(reading.label)
        if not book.trade:
            self.journal.write("stood_aside", f"{reading.label}: {reading.why}")
            return f"standing aside ({reading.label})"

        # 3. Signal + quality
        sig = self.signal_fn(self.rules.underlying, bars, pivots)
        if not sig or not sig.direction:
            return "no signal"
        score = quality_score(sig.volume, sig.volume_avg, sig.ema_fast, sig.ema_slow, sig.price, sig.vwap)
        bar = entry_bar(self.rules.min_quality_score, book)
        if score < bar:
            self.journal.write("skipped_low_quality", f"quality {score:.0f} < {bar:.0f} bar ({book.name})",
                               direction=sig.direction)
            return "skipped: quality"

        # 4. Contract + size (cash only, <= max % of account, playbook scaling)
        got = option_provider(sig.direction, spot, book.min_dte)
        if got is None:
            self.journal.write("no_contract", "no liquid contract available")
            return "no contract"
        symbol, quote = got
        limit = round(quote.ask, 2)
        budget = min(self.pilot.gov.equity * self.rules.max_position_pct_of_account / 100.0,
                     self.pilot.broker.settled_cash) * book.size_multiplier
        contracts = math.floor(budget / (limit * 100)) if limit > 0 else 0
        if contracts < 1:
            self.journal.write("too_expensive", f"one contract costs ${limit * 100:,.0f}; budget ${budget:,.0f}")
            return "too expensive"
        self._n += 1
        intent = OrderIntent(
            client_id=f"{symbol}-{now.isoformat()}-{self._n}", option_symbol=symbol, right=sig.direction,
            side="buy_to_open", contracts=contracts, limit_price=limit,
            stop_price=round(limit * (1 - self.rules.stop_loss_pct / 100.0), 2),
            reason=f"{reading.label}/{book.name}: {sig.direction} signal, quality {score:.0f}")
        pos = self.pilot.open_position(
            intent, quote, now, target_price=round(limit * (1 + book.profit_target_pct / 100.0), 2),
            time_stop_minutes=book.time_stop_minutes,
            meta={"regime": reading.label, "quality": score, "playbook": book.name})
        return "opened" if pos else "blocked by Shield"

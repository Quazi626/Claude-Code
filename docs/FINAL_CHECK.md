# Final check (before any real money)

Status as of this build. **The exam has NOT been run** (no Alpaca data keys in the build sandbox), so the bot currently refuses to trade, even on paper. That is by design.

| Question | Answer |
|---|---|
| Does every agent do one job? | **Yes.** One card and one module each (`.codex/agents/`, `flux/team/`). Only Pilot touches the broker; only Shield approves; Night Shift applies nothing. |
| Did each regime switch make sense in past crashes? | **Unknown: not yet tested on real data.** Run `python -m flux.team exam`; it requires at least one test period inside a crash window (2020, 2022, Apr 2025) or it fails. |
| Can the bot place a trade I didn't approve? | **Not outside your rules.** Every order passes Shield (tested). Paper trading runs on the standing permission you grant; live needs each order approved. Pre-authorised protective exits (stop, floor, loss limit, kill, force-close) run without asking, by your own rules. |
| Did it beat the benchmark in every test period after fees, or a lucky few? | **Unknown: exam not run.** The rule is every period (`periods_must_pass_pct: 100`), each with at least 40 days, tuned only on earlier data. |
| Would I understand every message without code? | The daily message is plain English: regime, what each agent did, P&L, what Shield blocked, the one decision needed. See `python -m flux.team report`. |

## WHY THIS COULD FAIL
1. **$200/day on $2,000 is about +10% per day.** Almost no strategy does that on 60% of days after costs. *Fix:* the exam will probably say FAIL; then lower `daily_target_usd`, grow the account, or accept the refusal. Do not loosen the exam to get a PASS.
2. **Option prices in the exam are Black-Scholes estimates** (flat IV), not a real options chain: real spreads, IV spikes and skew differ, especially 0DTE. *Fix:* buy historical option-chain data and re-run before trusting any PASS. The verdict is stamped `ESTIMATE`.
3. **SPY is not SPX**, and paper fills are optimistic. *Fix:* judge paper results with a haircut; compare fills to real quotes in the journal.
4. **A gap through the 20% stop.** A 50% position that gaps -60% loses about $300, which is 15% of the account and trips the kill switch (stress test #1). *Fix:* if that is too blunt, lower `max_position_pct_of_account` (for example 25%).
5. **The $500 floor is best-effort.** The trade is closed when the day total falls to $500 but slippage can fill it a little below. *Fix:* the Pilot's marketable exit limit is 2% under the bid; widen the cushion if you see misses in the journal.
6. **Cash account settlement.** Sale proceeds settle next day, so in practice about one full-size trade per day. *Fix:* the bot only spends settled cash; expect fewer trades, not violations.
7. **Robinhood cannot be automated** (no paper mode, no official options API). *Fix:* paper on Alpaca; for live use a broker with a real API (`docs/GO_LIVE.md`).
8. **Exam simplifications.** Per-regime size and profit targets are not simulated, only stand-aside and the quality bar. Quality weights are untuned starting values. *Fix:* the exam tunes the bar on training data only; extend the Lab as paper data accumulates.
9. **Overfitting / small samples** (the Night Shift's replays are in-sample). *Fix:* it only suggests; re-run the exam before adopting any change.
10. **Not always-on yet.** The build sandbox is temporary. *Fix:* deploy to a small server with auto-restart (`docs/START_HERE.md`).
11. **Rules the code cannot see:** a broker outage, a bad data vendor value, an exchange halt. *Fix:* stale-price exits, the kill switch and daily limits cap the damage but cannot remove it.

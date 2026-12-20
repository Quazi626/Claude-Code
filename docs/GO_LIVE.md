# Going live (you decide; nothing here happens by itself)

Real money requires ALL of these:
1. A **passing, unexpired exam** (`python -m flux.team status`).
2. Weeks of paper results you have read in the Coordinator's daily messages.
3. A **live broker with a proper API** and trade-only keys, withdrawals disabled (Alpaca live, Tradier, IBKR...). Robinhood cannot be driven this way.
4. `mode: live` in `team_rules.yaml`, and the exact words `go live` typed by you into `state/go_live.txt`.
5. **Every order** approved by you (`live_permission: each_order`): `python -m flux.team approve ID`.

The existing FLUX two-factor gate (`LIVE_TRADING_CONFIRM=YES` plus a typed phrase) also still applies to the Alpaca client.

# START HERE (under 10 minutes)

1. Create a free **Alpaca paper** account (alpaca.markets) and generate a **paper** API key pair. Paper only; trade-only keys; **withdrawals do not apply to paper**, and a live key must have withdrawals disabled.
   - Why Alpaca and not Robinhood: Robinhood has no paper trading and no official options API for personal accounts. This bot paper-trades on Alpaca; your Robinhood account is untouched.
2. `cp .env.example .env`, paste the two paper keys into `.env` yourself (never into chat).
3. `pip install -r requirements.txt && pytest tests -q`
4. `python -m flux.team stress`  (7 failure tests; all should PASS)
5. `python -m flux.team exam`  (real data; takes a while). If it prints **FAIL**, the bot will refuse to trade, and tells you why. That is the system working.
6. Only after a PASS: `python -m flux.team allow-paper` (your standing permission to paper trade).
7. Optional messages: set `DISCORD_WEBHOOK_URL` or `TELEGRAM_BOT_TOKEN` + `TELEGRAM_CHAT_ID` in `.env`.

Edit `team_rules.yaml` any time; it is plain English.

## Always-on server (the bot must run 24/7)
This cloud sandbox is temporary. On a small always-on server (any $5 VPS): clone the repo, do steps 1-3, then run under `systemd`/`supervisor` with `Restart=always` so it restarts after any crash, and add the night shift to cron:
`0 2 * * * cd /path/to/repo && ./scripts/night_shift.sh`

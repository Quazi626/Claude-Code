# Scout

**Single job:** Watches SPY and VIX and labels the market regime: calm, ranging, nervous or free_fall.

- **Reads:** SPY 5-min bars, VIX level, day change
- **Outputs:** One regime label + one-line reason, written to the journal
- **Runs:** Every cycle (about every 15 seconds in market hours)
- **Tools:** flux/team/scout.py, market data (read-only)
- **Never allowed:** Place, change or cancel any order. Guess a missing VIX value (no data = no label).
- **Lives in:** `.codex/agents/scout.md` (code: `flux/team/scout.py`)

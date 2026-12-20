# Strategist

**Single job:** Switches to the playbook built for the regime and scores signal quality; stands aside in free fall.

- **Reads:** Scout's label, the FLUX signal (VWAP, 9/21 EMA, volume, pivots)
- **Outputs:** Playbook (size, min DTE, target, time stop) + a 0-100 quality score; skip if below the bar
- **Runs:** Every cycle, after Scout
- **Tools:** flux/team/strategist.py, flux/signals/flux.py
- **Never allowed:** Lower the quality bar to force a trade. Trade in free_fall. Touch the broker.
- **Lives in:** `.codex/agents/strategist.md` (code: `flux/team/strategist.py`)

"""Command line for the team.  python -m flux.team <command>

  rules      show your rules in plain English
  stress     run the 7 failure tests
  exam       walk-forward exam on real data (needs Alpaca data keys)
  night      run the night shift now (reads the journal, writes reports/improvements.md)
  report     print (and send) today's Coordinator message
  status     show approvals waiting, exam verdict, kill flag
  approve ID | deny ID      answer a pending decision
  allow-paper               give the bot standing permission to paper trade
  kill REASON               shut everything down now
"""
from __future__ import annotations

import argparse
import sys
from datetime import datetime, timedelta

import pytz

from flux.team import coordinator, notify
from flux.team.journal import Journal
from flux.team.rules import load_rules
from flux.team.state import StateStore

ET = pytz.timezone("America/New_York")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m flux.team")
    ap.add_argument("cmd", choices=["rules", "stress", "exam", "night", "report", "status",
                                    "approve", "deny", "allow-paper", "kill"])
    ap.add_argument("arg", nargs="?")
    ap.add_argument("--start", default="2019-01-01")
    ap.add_argument("--end", default=(datetime.now(ET).date() - timedelta(days=3)).isoformat())  # free data plan cannot read the latest minutes
    a = ap.parse_args(argv)
    rules, state = load_rules(), StateStore()

    if a.cmd == "rules":
        for k, v in rules.__dict__.items():
            print(f"{k}: {v}")
    elif a.cmd == "stress":
        from flux.team.stress import format_results, run_all
        res = run_all()
        print(format_results(res))
        return 0 if all(r.passed for r in res) else 1
    elif a.cmd == "exam":
        return _exam(a, rules, state)
    elif a.cmd == "night":
        from flux.team.night_shift import closed_trades, write_report
        print("wrote", write_report(closed_trades(Journal().read_all())))
    elif a.cmd == "report":
        day = datetime.now(ET).date().isoformat()
        rows = Journal().read_day(day)
        total = sum(r.get("net_pnl", 0) for r in rows if r["event"] == "closed")
        msg = coordinator.daily_message(day, rows, "see journal", total, None, state)
        print(msg)
        print(notify.send(msg))
    elif a.cmd == "status":
        print("exam:", state.exam_verdict() or "none yet: the bot refuses to trade until it passes")
        print("killed:", state.killed(), "| paper standing permission:", state.paper_standing())
        print("pending approvals:", state.pending() or "none")
    elif a.cmd in ("approve", "deny"):
        state.decide(a.arg, a.cmd == "approve")
        print(a.cmd + "d", a.arg)
    elif a.cmd == "allow-paper":
        state.set_paper_standing(True)
        print("Standing permission granted for PAPER trading only.")
    elif a.cmd == "kill":
        state.set_killed(a.arg or "manual")
        print("KILLED. Delete state/KILLED to resume.")
    return 0


def _exam(a, rules, state) -> int:
    from datetime import datetime as dt
    from flux.config import load_config

    cfg = load_config()
    if not cfg.creds.api_key:
        print("No ALPACA_API_KEY in .env: the exam needs REAL historical data and I will not invent any.\n"
              "Add paper keys to .env (see docs/START_HERE.md), then re-run.")
        return 2
    from flux.backtest.data_loader import load_daily_ohlc, load_intraday_bars, load_vix_daily
    from flux.data.alpaca_client import FluxAlpacaClient
    from flux.team.lab import format_table, run_exam

    start, end = dt.strptime(a.start, "%Y-%m-%d").date(), dt.strptime(a.end, "%Y-%m-%d").date()
    import pickle
    from pathlib import Path
    cache = Path(state.dir) / "cache" / f"{rules.underlying}_{start}_{end}.pkl"
    cache.parent.mkdir(parents=True, exist_ok=True)
    if cache.exists():
        bars, daily, vix = pickle.loads(cache.read_bytes())
        print(f"Loaded cached real data from {cache.name}", flush=True)
    else:
        client = FluxAlpacaClient.from_creds(cfg.creds)
        bars = load_intraday_bars(client, rules.underlying, start, end, "5Min")
        if bars.empty:
            print("No bars returned: cannot run the exam.")
            return 2
        daily, vix = load_daily_ohlc(client, rules.underlying, start, end), load_vix_daily(start, end)
        cache.write_bytes(pickle.dumps((bars, daily, vix)))
        print(f"Downloaded {len(bars):,} real bars (Alpaca) + VIX (Yahoo); cached.", flush=True)
    periods, verdict = run_exam(bars, daily, vix, cfg, rules,
                                progress=lambda m: print(m, flush=True))
    print(format_table(periods))
    print("\nVERDICT:", "PASS" if verdict["passed"] else "FAIL (the bot will refuse to trade)")
    for r in verdict["reasons"]:
        print(" -", r)
    print(verdict["label"])
    state.write_exam_verdict(verdict)
    return 0 if verdict["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())

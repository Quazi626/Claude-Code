"""Night shift (runs at 02:00): reviews every journaled trade, finds what went
wrong and why, and writes ready-to-apply improvements WITH their test result.

It applies NOTHING. Tests are counterfactual replays of your own journaled
trades: in-sample, small-n, labelled as such. You decide what changes."""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime
from pathlib import Path

from flux.team.rules import REPORTS_DIR


def closed_trades(rows: list[dict]) -> list[dict]:
    opens = {}
    out = []
    for r in rows:
        if r["event"] == "opened":
            opens[r.get("option")] = r
        elif r["event"] == "closed":
            o = opens.pop(r.get("option"), {})
            out.append({**r, "opened_ts": o.get("ts", r["ts"]), "regime": o.get("regime", "unknown"),
                        "quality": o.get("quality"), "right": o.get("right", "?")})
    return out


def _hour(ts: str) -> int:
    return datetime.fromisoformat(ts).hour


def candidates(trades: list[dict]) -> list[dict]:
    """Each candidate = a rule 'skip trades where X', tested by removing them."""
    total = sum(t["net_pnl"] for t in trades)
    groups: dict[str, list[dict]] = defaultdict(list)
    for t in trades:
        groups[f"entries at {_hour(t['opened_ts']):02d}:00 hour"].append(t)
        groups[f"regime '{t['regime']}'"].append(t)
        groups[f"exit reason '{t['why']}'"].append(t)
        groups[f"{t['right']} trades"].append(t)
        if t.get("quality") is not None:
            groups["quality below 80" if t["quality"] < 80 else "quality 80+"].append(t)
    out = []
    for name, ts in groups.items():
        pnl = sum(t["net_pnl"] for t in ts)
        if len(ts) >= 3 and pnl < 0:
            out.append({"idea": f"Skip {name}", "n": len(ts), "pnl_removed": pnl,
                        "before": total, "after": total - pnl,
                        "test": f"Replaying your {len(trades)} journaled trades without these {len(ts)}: "
                                f"P&L ${total:+,.2f} -> ${total - pnl:+,.2f}"})
    return sorted(out, key=lambda c: c["pnl_removed"])


def write_report(trades: list[dict], path: Path | None = None) -> Path:
    path = path or REPORTS_DIR / "improvements.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = [f"# Night shift report - {datetime.now().strftime('%Y-%m-%d %H:%M')}",
             "", "**Nothing here has been applied. You decide what changes.**", ""]
    if not trades:
        lines.append("No closed trades in the journal yet. Nothing to review.")
        path.write_text("\n".join(lines) + "\n")
        return path
    wins = [t for t in trades if t["net_pnl"] > 0]
    lines += [f"Reviewed {len(trades)} closed trades: {len(wins)} wins, "
              f"total ${sum(t['net_pnl'] for t in trades):+,.2f}.", "",
              "## What went wrong", ""]
    for t in sorted(trades, key=lambda t: t["net_pnl"])[:5]:
        if t["net_pnl"] < 0:
            lines.append(f"- {t['ts'][:16]}: ${t['net_pnl']:+,.2f}, closed by {t['why']} "
                         f"(regime {t['regime']}, quality {t.get('quality')})")
    lines += ["", "## Ready-to-apply improvements (each with its test)", ""]
    cands = candidates(trades)
    if not cands:
        lines.append("No rule removes losses without enough data to trust it. Keep collecting trades.")
    for c in cands[:5]:
        lines += [f"### {c['idea']}", f"- {c['test']}",
                  f"- Caveat: in-sample, n={c['n']}. Small samples fool you; re-run the exam before adopting.", ""]
    path.write_text("\n".join(lines) + "\n")
    return path

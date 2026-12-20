"""Coordinator: the only agent you talk to. Routes requests, collects every
agent's output, and writes ONE message a day. It never acts on a trade
without your clear permission."""
from __future__ import annotations

from flux.team.state import StateStore


def daily_message(day: str, rows: list[dict], regime_line: str, day_total: float,
                  open_position: str | None, state: StateStore) -> str:
    opened = [r for r in rows if r["event"] == "opened"]
    closed = [r for r in rows if r["event"] == "closed"]
    blocked = [r for r in rows if r["event"] in ("shield_blocked", "exit_blocked")]
    pending = state.pending()
    lines = [f"DAILY REPORT {day}",
             f"Regime (Scout): {regime_line}",
             f"Trades: {len(opened)} opened, {len(closed)} closed. Day P&L: ${day_total:+,.2f}",
             f"Open trade: {open_position or 'none'}"]
    for r in closed:
        lines.append(f"  - closed ({r['why']}): ${r['net_pnl']:+,.2f}")
    lines.append(f"Shield blocked {len(blocked)} order(s)" + (":" if blocked else "."))
    for r in blocked[:5]:
        lines.append(f"  - {r['why']}")
    if pending:
        aid, item = next(iter(pending.items()))
        lines.append(f"DECISION NEEDED FROM YOU: {item['text']}  -> approve with: python -m flux.team approve {aid}")
    else:
        lines.append("DECISION NEEDED FROM YOU: none today.")
    return "\n".join(lines)


def route(request: str) -> str:
    """Tiny router: which agent answers what you typed."""
    q = request.lower()
    table = [("scout", ("regime", "market", "vix")), ("strategist", ("playbook", "strategy")),
             ("lab", ("test", "exam", "backtest")), ("shield", ("risk", "limit", "blocked", "stop")),
             ("pilot", ("order", "fill", "position")), ("journal", ("why", "history", "trade log"))]
    for agent, words in table:
        if any(w in q for w in words):
            return agent
    return "coordinator"

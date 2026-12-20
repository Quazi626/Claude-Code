#!/usr/bin/env bash
# Runs at 02:00 (cron: 0 2 * * * cd /path/to/repo && ./scripts/night_shift.sh).
# Reviews every journaled trade and writes reports/improvements.md. Applies NOTHING.
set -euo pipefail
cd "$(dirname "$0")/.."
python -m flux.team night
# Optional Codex pass on top (read the report, suggest more; still apply nothing):
if command -v codex >/dev/null 2>&1; then
  codex exec "Read AGENTS.md, then journal/ and reports/improvements.md. Add any further ready-to-apply improvements with their test result to reports/improvements.md. Apply nothing." || true
fi

#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)"
LOG_DIR="$ROOT/tmp/mission-control"
STAMP="$(date -u +'%Y%m%dT%H%M%SZ')"
LOG_FILE="$LOG_DIR/$STAMP.log"

mkdir -p "$LOG_DIR"
exec > >(tee -a "$LOG_FILE") 2>&1
cd "$ROOT"

PY="$(command -v python || command -v python3 || true)"
[ -n "$PY" ] || { echo "FAIL: no Python on PATH; run the script with the path of a Python 3.13 or later" >&2; exit 1; }
"$PY" -c 'import sys; assert sys.version_info >= (3,13), f"Python 3.13+ required, found {sys.version}"'

echo "Log: $LOG_FILE"

exec "$PY" -B governance/extensions/mission_control/ui/serve.py "$@"
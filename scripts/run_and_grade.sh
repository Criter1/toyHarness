#!/usr/bin/env bash
set -euo pipefail
RUN_DIR=${1:?Pass the prepared run directory}
ROOT=$(cd "$(dirname "$0")/.." && pwd)
cd "$ROOT"
"$ROOT/.venv/bin/loola" run --run-dir "$RUN_DIR"
sudo -n bash "$ROOT/scripts/grade_run.sh" "$RUN_DIR" 16
"$ROOT/.venv/bin/python" "$ROOT/scripts/summarize_run.py" "$RUN_DIR"

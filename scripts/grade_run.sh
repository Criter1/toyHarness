#!/usr/bin/env bash
# Run on the Docker host. On Oscar invoke with sudo -n for Docker SDK access.
set -euo pipefail
RUN_DIR=${1:?Usage: scripts/grade_run.sh RUN_DIR [WORKERS]}
WORKERS=${2:-16}
RUN_DIR=$(cd "$RUN_DIR" && pwd)
ROOT=$(cd "$(dirname "$0")/.." && pwd)
cd "$ROOT"
exec "$ROOT/.venv/bin/python" -m swebench.harness.run_evaluation \
  --dataset_name "$RUN_DIR/grading_dataset.jsonl" \
  --predictions_path "$RUN_DIR/predictions.jsonl" \
  --max_workers "$WORKERS" \
  --run_id "$(basename "$RUN_DIR")" \
  --namespace swebench \
  --timeout 900 \
  --report_dir "$RUN_DIR/grading"

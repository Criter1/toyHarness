"""Run generation and official grading, persisting separate and total wall times."""

import json
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

root = Path(__file__).resolve().parents[1]
run_dir = Path(sys.argv[1]).resolve()
started = time.monotonic()
timing = {"started_at": datetime.now(UTC).isoformat(), "status": "generation"}


def save():
    (run_dir / "timing.json").write_text(json.dumps(timing, indent=2) + "\n")


save()
try:
    subprocess.run(
        [str(root / ".venv/bin/loola"), "run", "--run-dir", str(run_dir)], cwd=root, check=True
    )
    timing["generation_seconds"] = time.monotonic() - started
    subprocess.run(
        [sys.executable, str(root / "scripts/performance_report.py"), str(run_dir)],
        cwd=root,
        check=True,
    )
    timing["status"] = "grading"
    save()
    grade_started = time.monotonic()
    subprocess.run(
        ["sudo", "-n", "bash", str(root / "scripts/grade_run.sh"), str(run_dir), "16"],
        cwd=root,
        check=True,
    )
    timing["grading_seconds"] = time.monotonic() - grade_started
    subprocess.run(
        [sys.executable, str(root / "scripts/summarize_run.py"), str(run_dir)], cwd=root, check=True
    )
    timing["status"] = "complete"
finally:
    timing["total_seconds"] = time.monotonic() - started
    timing["finished_at"] = datetime.now(UTC).isoformat()
    save()

"""Merge generation metrics with official per-instance grading reports."""

import argparse
import json
import statistics
from pathlib import Path

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("run_dir", type=Path)
parser.add_argument("--evaluation-logs", type=Path, default=Path("logs/run_evaluation"))
args = parser.parse_args()
m = json.loads((args.run_dir / "manifest.json").read_text())
rows = [json.loads(p.read_text()) for p in (args.run_dir / "tasks").glob("*/result.json")]
reports = {}
# SWE-bench releases use one of these output roots; inspect reports, don't infer from exit code.
for root in (args.evaluation_logs, Path("logs/evaluation")):
    directory = root / m["run_id"]
    for path in directory.rglob("report.json"):
        data = json.loads(path.read_text())
        for key, value in data.items():
            if key in m["instance_ids"] and isinstance(value, dict):
                reports[key] = value
resolved = [key for key, report in reports.items() if report.get("resolved") is True]
empty_patches = {row["instance_id"] for row in rows if row.get("patch_bytes") == 0}
summary = json.loads((args.run_dir / "generation-summary.json").read_text())
summary.update(
    {
        "run_id": m["run_id"],
        "seed": m["config"]["seed"],
        "quality": {
            "resolved": len(resolved),
            "selected": len(m["instance_ids"]),
            "resolved_fraction_of_selected": len(resolved) / len(m["instance_ids"]),
            "reports_found": len(reports),
            "empty_patch_ids": sorted(empty_patches),
            "unexplained_missing_reports": sorted(set(m["instance_ids"]) - reports.keys() - empty_patches),
            "resolved_ids": sorted(resolved),
            "without_report": sorted(set(m["instance_ids"]) - reports.keys()),
        },
        "median_task_seconds": statistics.median(r["seconds"] for r in rows) if rows else None,
        "model_calls": sum(r["model_calls"] for r in rows),
        "tool_errors": sum(r["tool_errors"] for r in rows),
        "note": f"{len(m['instance_ids'])}-task exploratory run; not a full SWE-bench Verified score. "
        "Empty patches are unresolved and normally have no per-instance test report; unexplained missing reports remain separate.",
    }
)
(args.run_dir / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
print(json.dumps(summary, indent=2))

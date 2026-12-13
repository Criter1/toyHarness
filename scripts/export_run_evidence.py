"""Export completed-run metrics for review, excluding task text, patches and trajectories."""

import argparse
import hashlib
import json
from pathlib import Path

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("run", type=Path)
parser.add_argument("--output", type=Path, default=Path("docs/evidence/runs"))
args = parser.parse_args()
timing = json.loads((args.run / "timing.json").read_text())
if timing["status"] != "complete":
    parser.error("Only completed runs can be exported")
destination = args.output / args.run.name
destination.mkdir(parents=True, exist_ok=True)
hashes = {}
for name in ("manifest.json", "summary.json", "generation-summary.json", "timing.json", "performance.json"):
    source = args.run / name
    payload = source.read_bytes()
    (destination / name).write_bytes(payload)
    hashes[name] = hashlib.sha256(payload).hexdigest()
rows = []
for path in sorted((args.run / "tasks").glob("*/result.json")):
    row = json.loads(path.read_text())
    # Explicitly omit generated prose and paths to non-exported artifacts.
    for name in ("final_answer", "patch_path", "error", "traceback"):
        row.pop(name, None)
    rows.append(row)
(destination / "task-metrics.json").write_text(json.dumps(rows, indent=2) + "\n")
for pattern in ("*source*.tar.gz", "metrics-before-*.txt", "metrics-after-*.txt"):
    for source in args.run.glob(pattern):
        hashes[source.name] = hashlib.sha256(source.read_bytes()).hexdigest()
(destination / "source-artifact-hashes.json").write_text(json.dumps(hashes, indent=2) + "\n")
print(destination)

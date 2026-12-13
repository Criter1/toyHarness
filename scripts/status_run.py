"""Report live progress without printing model/tool contents."""

import json
import sys
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path

run = Path(sys.argv[1])
manifest = json.loads((run / "manifest.json").read_text())
timing = json.loads((run / "timing.json").read_text())
statuses = Counter()
usage = Counter()
active = []
for folder in (run / "tasks").iterdir():
    result = folder / "result.json"
    if result.exists():
        statuses[json.loads(result.read_text())["status"]] += 1
    else:
        active.append(folder.name)
    attempts = sorted(folder.glob("attempt-*"), key=lambda p: p.stat().st_mtime)
    if not attempts:
        continue
    for line in (attempts[-1] / "trajectory.jsonl").open():
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        if event["type"] == "model":
            usage["model_calls"] += 1
            info = event.get("usage") or {}
            for key in ("prompt_tokens", "completion_tokens"):
                usage[key] += info.get(key, 0)
            usage["cached_tokens"] += (info.get("prompt_tokens_details") or {}).get(
                "cached_tokens", 0
            )
        elif event["type"] == "tool":
            usage["tool_calls"] += 1
        elif event["type"] == "context_drop":
            usage["dropped_turns"] += event["turns"]
print(
    json.dumps(
        {
            "stage": timing["status"],
            "selected": len(manifest["instance_ids"]),
            "completed": sum(statuses.values()),
            "statuses": dict(statuses),
            "active": len(active),
            "usage": dict(usage),
            "elapsed_seconds": (
                datetime.now(UTC) - datetime.fromisoformat(timing["started_at"])
            ).total_seconds(),
        },
        indent=2,
    )
)

"""Summarize client timing and baseline-only Prometheus deltas."""

import json
import re
import statistics
import sys
from pathlib import Path

run = Path(sys.argv[1])


def read_metrics(path):
    values = {}
    for line in path.read_text().splitlines():
        match = re.match(r"^([^#\s{]+)(?:\{[^}]*\})?\s+([0-9.eE+-]+)$", line)
        if match:
            name, number = match.groups()
            values[name] = values.get(name, 0) + float(number)
    return values


before_path = min(run.glob("metrics-before-*.txt"), key=lambda p: p.stat().st_mtime)
after_path = max(run.glob("metrics-after-*.txt"), key=lambda p: p.stat().st_mtime)
before, after = read_metrics(before_path), read_metrics(after_path)
delta = {k: v - before.get(k, 0) for k, v in after.items() if k in before}


def metric(name):
    return delta.get("vllm:" + name)


def ratio(numerator, denominator):
    a, b = metric(numerator), metric(denominator)
    return a / b if a is not None and b else None


latencies = []
per_request = []
for result_path in (run / "tasks").glob("*/result.json"):
    result = json.loads(result_path.read_text())
    trajectory = result_path.parent / result["attempt"] / "trajectory.jsonl"
    for line in trajectory.open():
        event = json.loads(line)
        if event["type"] == "model":
            latencies.append(event["seconds"])
            if event.get("metrics"):
                per_request.append(event["metrics"])
report = {
    "model_request_latency_p50_seconds": statistics.median(latencies) if latencies else None,
    "model_request_latency_p95_seconds": (
        sorted(latencies)[min(len(latencies) - 1, int(0.95 * len(latencies)))]
        if latencies
        else None
    ),
    "mean_ttft_seconds": ratio(
        "time_to_first_token_seconds_sum", "time_to_first_token_seconds_count"
    ),
    "prefix_cache_hit_fraction": ratio("prefix_cache_hits_total", "prefix_cache_queries_total"),
    "mtp_acceptance_fraction": ratio(
        "spec_decode_num_accepted_tokens_total", "spec_decode_num_draft_tokens_total"
    ),
    "preemptions": metric("num_preemptions_total"),
    "requests_with_server_metrics": len(per_request),
    "counter_deltas": {
        k: v
        for k, v in delta.items()
        if k.endswith(("_total", "_sum", "_count")) and "_bucket" not in k
    },
    "note": "Counter deltas exclude serving probes; latency includes concurrent queueing. "
    "No unavailable metric is treated as zero.",
}
(run / "performance.json").write_text(json.dumps(report, indent=2) + "\n")
print(json.dumps({k: v for k, v in report.items() if k != "counter_deltas"}, indent=2))

"""Summarize synthetic probe JSON and Prometheus counter deltas."""

import argparse
import json
import re
from pathlib import Path


def metric(text, name):
    values = []
    for line in text.splitlines():
        if re.match(re.escape(name) + r"(?:\{|\s)", line):
            values.append(float(line.rsplit(" ", 1)[1]))
    return sum(values) if values else None


def delta(before, after, name):
    a, b = metric(before, name), metric(after, name)
    return None if a is None or b is None else b - a


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    output = {}
    previous = (args.directory / "metrics-before.txt").read_text()
    for phase in ("cold", "warm"):
        run = json.loads((args.directory / f"{phase}.json").read_text())
        current = (args.directory / f"metrics-{phase}.txt").read_text()
        samples = [
            json.loads(line)
            for line in (args.directory / f"{phase}-samples.jsonl").read_text().splitlines()
        ]
        sample_texts = ["\n".join(sample.get("metrics", [])) for sample in samples]
        peaks = {}
        for name in (
            "vllm:kv_cache_usage_perc",
            "vllm:gpu_cache_usage_perc",
            "vllm:num_requests_running",
            "vllm:num_requests_waiting",
        ):
            values = [value for text in sample_texts if (value := metric(text, name)) is not None]
            if values:
                peaks[name] = max(values)
        counters = {
            name: delta(previous, current, name)
            for name in (
                "vllm:prefix_cache_hits_total",
                "vllm:prefix_cache_queries_total",
                "vllm:num_preemptions_total",
                "vllm:spec_decode_num_draft_tokens_total",
                "vllm:spec_decode_num_accepted_tokens_total",
                "vllm:time_to_first_token_seconds_sum",
                "vllm:time_to_first_token_seconds_count",
                "vllm:e2e_request_latency_seconds_sum",
                "vllm:e2e_request_latency_seconds_count",
            )
        }
        usage = [row["usage"] for row in run["results"] if row.get("usage")]
        prompt = sum(row["prompt_tokens"] for row in usage)
        completion = sum(row["completion_tokens"] for row in usage)
        output[phase] = {
            "concurrency": run["concurrency"],
            "tokens_per_prompt": run["prompt_tokens"],
            "wall_seconds": run["wall_seconds"],
            "prompt_tokens": prompt,
            "completion_tokens": completion,
            "output_tokens_per_second": completion / run["wall_seconds"],
            "errors": sum("error" in row for row in run["results"]),
            "peak_metrics": peaks,
            "counter_deltas": counters,
        }
        previous = current
    (args.directory / "summary.json").write_text(json.dumps(output, indent=2))
    print(json.dumps(output, indent=2))


if __name__ == "__main__":
    main()

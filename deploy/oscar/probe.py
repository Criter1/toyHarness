"""Synthetic capacity/cache probe. Saves usage/latency/metrics, not model text.

Run on Oscar against its loopback endpoint. Not a coding-quality benchmark.
"""

import argparse
import json
import random
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.request import Request, urlopen

BASE = "http://127.0.0.1:18000"
MODEL = "Qwen/Qwen3.8-27B-FP8"


def post(path, payload):
    req = Request(
        BASE + path, data=json.dumps(payload).encode(), headers={"Content-Type": "application/json"}
    )
    with urlopen(req, timeout=3600) as response:
        return json.load(response)


def metrics():
    with urlopen(BASE + "/metrics", timeout=30) as response:
        return response.read().decode()


def monitor(stop, path):
    with path.open("w") as stream:
        while not stop.is_set():
            try:
                selected = [
                    line
                    for line in metrics().splitlines()
                    if not line.startswith("#")
                    and any(
                        term in line
                        for term in (
                            "cache_usage",
                            "prefix_cache",
                            "preemptions",
                            "num_requests_",
                            "spec_decode",
                        )
                    )
                ]
                stream.write(json.dumps({"time": time.time(), "metrics": selected}) + "\n")
                stream.flush()
            except OSError as exc:
                stream.write(json.dumps({"error": str(exc)}) + "\n")
            stop.wait(2)


def complete(index, tokens, output_tokens):
    started = time.monotonic()
    try:
        result = post(
            "/v1/completions",
            {
                "model": MODEL,
                "prompt": tokens,
                "max_tokens": output_tokens,
                "temperature": 0,
                "ignore_eos": True,
            },
        )
        return {
            "index": index,
            "seconds": time.monotonic() - started,
            "usage": result.get("usage"),
            "finish_reason": result["choices"][0]["finish_reason"],
        }
    except (OSError, ValueError, KeyError, IndexError) as exc:
        return {"index": index, "seconds": time.monotonic() - started, "error": str(exc)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tokens", type=int, default=32768)
    parser.add_argument("--concurrency", type=int, default=16)
    parser.add_argument("--output-tokens", type=int, default=128)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    vocab = post(
        "/tokenize",
        {
            "model": MODEL,
            "prompt": "def calculate_total(items):\n    result = sum(item.value for item in items)\n"
            "    return result\n# Verify input validation and regression tests.\n",
        },
    )["tokens"]
    prompts = []
    for i in range(args.concurrency):
        rng = random.Random(4811 + i)
        # Different first blocks ensure independent cache occupancy for all 16 requests.
        prompts.append([rng.choice(vocab) for _ in range(args.tokens)])
    (args.output / "metrics-before.txt").write_text(metrics())
    for phase in ("cold", "warm"):
        started = time.monotonic()
        stop = threading.Event()
        watcher = threading.Thread(
            target=monitor, args=(stop, args.output / f"{phase}-samples.jsonl"), daemon=True
        )
        watcher.start()
        with ThreadPoolExecutor(max_workers=args.concurrency) as pool:
            futures = [
                pool.submit(
                    complete,
                    i,
                    prompt + (vocab[:16] if phase == "warm" else []),
                    args.output_tokens,
                )
                for i, prompt in enumerate(prompts)
            ]
            results = [future.result() for future in futures]
        stop.set()
        watcher.join(timeout=35)
        record = {
            "phase": phase,
            "prompt_tokens": args.tokens,
            "concurrency": args.concurrency,
            "wall_seconds": time.monotonic() - started,
            "results": results,
        }
        (args.output / f"{phase}.json").write_text(json.dumps(record, indent=2))
        (args.output / f"metrics-{phase}.txt").write_text(metrics())
        print(json.dumps(record), flush=True)
        if any("error" in result for result in results):
            raise SystemExit("Probe failed; inspect results")


if __name__ == "__main__":
    main()

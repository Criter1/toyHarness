"""Controlled retention probe from observed trajectories; never reads grading artifacts.

prepare is strictly offline. run needs --allow-inference and an explicit endpoint.
Token estimates in offline reports are labelled; exact counts require server tokenizer.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import time
from copy import deepcopy
from pathlib import Path

from loola_agent.agent.budget import OutputBudget
from loola_agent.config import CompactionConfig
from loola_agent.features.compaction import AsyncCompactor
from loola_agent.features.context import drop_oldest_turn
from loola_agent.tools.registry import BASH

DEFAULT_TASKS = ["sympy__sympy-14248", "sphinx-doc__sphinx-7440", "astropy__astropy-14096"]


def serialized(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def size(value):
    return len(serialized(value).encode())


def sha(value):
    return hashlib.sha256(serialized(value).encode()).hexdigest()


def save(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n")


def peak_snapshot(path):
    """Exactly replay baseline messages; choose largest recorded pre-request context."""
    messages, sources, best, highest = [], [], None, -1
    for line_number, line in enumerate(path.read_text().splitlines(), 1):
        event = json.loads(line)
        kind = event.get("type")
        if kind == "initial_messages":
            messages = deepcopy(event["messages"])
            sources = [line_number] * len(messages)
        elif kind == "context_drop":
            # Baseline logs the count of actual removed messages.
            count = event.get("messages")
            if count is None:
                raise ValueError("Cannot exactly replay context_drop without message count")
            del messages[2 : 2 + count]
            del sources[2 : 2 + count]
        elif kind == "model":
            tokens = (event.get("usage") or {}).get("prompt_tokens")
            if isinstance(tokens, int) and tokens > highest:
                highest = tokens
                best = {
                    "messages": deepcopy(messages),
                    "message_source_lines": list(sources),
                    "recorded_prompt_tokens": tokens,
                    "before_model_turn": event["turn"],
                    "source_model_line": line_number,
                }
            messages.append(deepcopy(event["message"]))
            sources.append(line_number)
        elif kind == "tool":
            messages.append(
                {
                    "role": "tool",
                    "tool_call_id": event["tool_call_id"],
                    "content": json.dumps(event["result"], ensure_ascii=False),
                }
            )
            sources.append(line_number)
    if best is None:
        raise ValueError("Trajectory has no model usage")
    return best


def visible_strings(value):
    """Search content semantically as strings, not JSON escape sequences."""
    if isinstance(value, dict):
        for item in value.values():
            yield from visible_strings(item)
    elif isinstance(value, list):
        for item in value:
            yield from visible_strings(item)
    elif isinstance(value, str):
        yield value
        try:
            nested = json.loads(value)
        except (ValueError, TypeError):
            return
        if isinstance(nested, (dict, list)):
            yield from visible_strings(nested)


def retention(messages, facts):
    corpus = "\n".join(visible_strings(messages))
    results = [
        {
            "id": fact["id"],
            "category": fact["category"],
            "retained": all(needle in corpus for needle in fact["needles"]),
        }
        for fact in facts
    ]
    retained = sum(result["retained"] for result in results)
    return {
        "retained": retained,
        "total": len(results),
        "rate": retained / len(results) if results else None,
        "facts": results,
    }


def evidence_facts(snapshot, recent_turns=6):
    """Fixed literal assertions from old tool observations, not gold or model reasoning.

    Purposefully samples the segment eligible for eviction, not a random factual QA benchmark.
    Failures are historical observations; we never infer that an old failure remains unresolved.
    """
    messages = snapshot["messages"]
    starts = [i for i, message in enumerate(messages) if message["role"] == "assistant"]
    cutoff = starts[-recent_turns] if len(starts) > recent_turns else len(messages)
    categories = {"source_path": [], "failed_command": [], "observed_error": []}
    commands = {}
    seen = set()
    for index, message in enumerate(messages[2:cutoff], 2):
        if message["role"] == "assistant":
            for call in message.get("tool_calls") or []:
                try:
                    commands[call["id"]] = json.loads(call["function"]["arguments"])["command"]
                except (KeyError, ValueError, TypeError):
                    continue
        if message["role"] != "tool":
            continue
        result = json.loads(message["content"])
        output = result.get("output", "")
        candidates = []
        for match in re.findall(r"(?:/?[\w.-]+/)+[\w.-]+\.py\b", output):
            if not match.startswith(("/opt/", "/usr/")):
                candidates.append(("source_path", match, "Observed source path"))
        if result.get("exit_code", 0) != 0:
            command = commands.get(message.get("tool_call_id"), "")
            if command and len(command) <= 300:
                candidates.append(
                    (
                        "failed_command",
                        command,
                        f"Historical command returned exit {result['exit_code']}",
                    )
                )
            for line in output.splitlines():
                line = line.strip()
                if re.match(r"[\w.]+(?:Error|Exception): .{4,250}$", line):
                    candidates.append(("observed_error", line, "Observed exception text"))
        for category, text, meaning in candidates:
            if text in seen:
                continue
            seen.add(text)
            categories[category].append(
                {
                    "category": category,
                    "description": meaning,
                    "needles": [text],
                    "source_message": index,
                    "source_line": snapshot["message_source_lines"][index],
                    "source_tool_call_id": message["tool_call_id"],
                }
            )
    # Select reproducible early paths plus recent historical failures/errors in old context.
    selected = (
        categories["source_path"][:3]
        + categories["failed_command"][-3:]
        + categories["observed_error"][-3:]
    )
    for number, fact in enumerate(selected):
        fact["id"] = f"fact-{number + 1}"
    return selected


def fifo_context(messages, counter, budget, *, fast=False):
    result = deepcopy(messages)
    removed = 0
    if fast and counter(result) > budget:
        # Complete-turn removal yields nested suffixes under the fixed chat template.
        # Locate the first fitting suffix with logarithmically many remote token counts.
        states = [result.copy()]
        while len(result) > 2:
            drop_oldest_turn(result)
            states.append(result.copy())
        if counter(states[-1]) > budget:
            drop_oldest_turn(states[-1])  # raises the same irreducible-context exception
        low, high = 1, len(states) - 1
        while low < high:
            middle = (low + high) // 2
            if counter(states[middle]) <= budget:
                high = middle
            else:
                low = middle + 1
        return states[low], low
    while counter(result) > budget:
        drop_oldest_turn(result)
        removed += 1
    return result, removed


def prepare(run_dir, output_dir, tasks=DEFAULT_TASKS, windows=(32768, 65536)):
    manifest = {
        "version": 1,
        "source_run": str(run_dir),
        "inference_executed": False,
        "selection": "Three largest recorded peak-input trajectories; peak pre-model snapshots",
        "fact_selection": "Literal historical observations from compaction-eligible old turns",
        "windows": list(windows),
        "snapshots": [],
    }
    report = {
        "mode": "offline",
        "inference_executed": False,
        "token_method": "Serialized-byte proxy calibrated to recorded full-context prompt tokens; not exact",
        "compaction_results": None,
        "rows": [],
    }
    for task in tasks:
        paths = sorted((run_dir / "tasks" / task).glob("attempt-*/trajectory.jsonl"))
        if len(paths) != 1:
            raise ValueError(f"Expected one trajectory for {task}, found {len(paths)}")
        source = paths[0]
        snapshot = peak_snapshot(source)
        snapshot.update(
            {
                "task_id": task,
                "source_path": str(source),
                "source_sha256": hashlib.sha256(source.read_bytes()).hexdigest(),
                "tools": [deepcopy(BASH)],
            }
        )
        snapshot["facts"] = evidence_facts(snapshot)
        if not snapshot["facts"] or retention(snapshot["messages"], snapshot["facts"])["rate"] != 1:
            raise ValueError("Invalid evidence fixture")
        fixture_name = f"memory-{task}.json"
        save(output_dir / fixture_name, snapshot)
        manifest["snapshots"].append(
            {
                "file": fixture_name,
                "sha256": sha(snapshot),
                "task_id": task,
                "facts": len(snapshot["facts"]),
                "recorded_input_tokens": snapshot["recorded_prompt_tokens"],
            }
        )
        ratio = snapshot["recorded_prompt_tokens"] / size(snapshot["messages"])
        counter = lambda messages, ratio=ratio: math.ceil(size(messages) * ratio)
        for window in windows:
            budget = window - 4096 - 256
            fifo, removed = fifo_context(snapshot["messages"], counter, budget)
            report["rows"].append(
                {
                    "task_id": task,
                    "context_window": window,
                    "input_budget": budget,
                    "input_bytes": size(snapshot["messages"]),
                    "fifo_bytes": size(fifo),
                    "fifo_removed_turns": removed,
                    "fifo_tokens_estimated": counter(fifo),
                    "fifo_retention": retention(fifo, snapshot["facts"]),
                }
            )
    save(output_dir / "memory-manifest.json", manifest)
    save(output_dir / "memory-offline.json", report)
    return report


class ProbeDeadline(TimeoutError):
    """The probe wall-clock deadline has expired."""


def run_probe(
    manifest_path, endpoint, model, *, allow_inference=False, api_key="EMPTY", timeout_seconds=300
):
    if not allow_inference:
        raise PermissionError(
            "Inference requires explicit --allow-inference after profiling window closes"
        )
    if timeout_seconds <= 0:
        raise ValueError("timeout_seconds must be positive")
    import httpx

    manifest = json.loads(manifest_path.read_text())
    output_dir = manifest_path.parent
    run_started = time.monotonic()
    deadline = run_started + timeout_seconds

    def remaining():
        seconds = deadline - time.monotonic()
        if seconds <= 0:
            raise ProbeDeadline("Memory-probe global deadline reached")
        return seconds

    output_budget = OutputBudget(limit=4096 * 3 * len(manifest["snapshots"]))
    report = {
        "mode": "live",
        "model": model,
        "endpoint": endpoint,
        "inference_executed": False,
        "inference_requested": False,
        "token_method": "server /tokenize",
        "summary_settings": {
            "temperature": 1.0,
            "top_p": 0.95,
            "top_k": 20,
            "seed": 42,
            "enable_thinking": False,
            "schema_constrained": True,
            "max_output_tokens": 4096,
            "retries": 2,
        },
        "rows": [],
        "snapshots": [],
        "timeout_seconds": timeout_seconds,
        "status": "running",
    }

    def persist():
        report["output_budget"] = output_budget.snapshot()
        report["wall_seconds"] = time.monotonic() - run_started
        save(output_dir / "memory-live.json", report)

    with httpx.Client(
        timeout=min(120, timeout_seconds), headers={"Authorization": f"Bearer {api_key}"}
    ) as client:
        for descriptor in manifest["snapshots"]:
            if time.monotonic() >= deadline:
                report["snapshots"].append(
                    {
                        "task_id": descriptor.get("task_id", descriptor["file"]),
                        "status": "skipped",
                        "reason": "global_deadline",
                    }
                )
                persist()
                continue
            fixture = json.loads((output_dir / descriptor["file"]).read_text())
            if sha(fixture) != descriptor["sha256"]:
                raise ValueError("Fixture hash changed after registration")
            calls, events = [], []
            tools = fixture["tools"]

            token_cache = {}

            def count(messages, token_cache=token_cache, tools=tools):
                remaining()
                key = sha(messages)
                if key in token_cache:
                    return token_cache[key]
                response = client.post(
                    endpoint.rstrip("/").removesuffix("/v1") + "/tokenize",
                    json={
                        "model": model,
                        "messages": messages,
                        "tools": tools,
                        "add_generation_prompt": True,
                        "chat_template_kwargs": {
                            "enable_thinking": True,
                            "reasoning_effort": "xhigh",
                            "preserve_thinking": True,
                        },
                    },
                    timeout=min(120, remaining()),
                )
                response.raise_for_status()
                remaining()
                token_cache[key] = response.json()["count"]
                return token_cache[key]

            def summarize(messages, schema, max_output_tokens, purpose, calls=calls):
                remaining()
                started = time.monotonic()
                claimed = output_budget.claim(max_output_tokens)
                try:
                    request_timeout = min(120, remaining())
                    report["inference_requested"] = True
                    response = client.post(
                        endpoint.rstrip("/") + "/chat/completions",
                        json={
                            "model": model,
                            "messages": messages,
                            "temperature": 1.0,
                            "top_p": 0.95,
                            "top_k": 20,
                            "seed": 42,
                            "max_tokens": claimed,
                            "response_format": {
                                "type": "json_schema",
                                "json_schema": {
                                    "name": "agent_memory",
                                    "strict": True,
                                    "schema": schema,
                                },
                            },
                            "chat_template_kwargs": {
                                "enable_thinking": False,
                                "reasoning_effort": "xhigh",
                                "preserve_thinking": True,
                            },
                        },
                        timeout=request_timeout,
                    )
                    response.raise_for_status()
                    raw = response.json()
                    report["inference_executed"] = True
                except (httpx.HTTPError, ValueError, ProbeDeadline) as exc:
                    # Uncertain transport may already have consumed its full allowance.
                    output_budget.settle(claimed, {"completion_tokens": claimed})
                    calls.append(
                        {
                            "purpose": purpose,
                            "seconds": time.monotonic() - started,
                            "usage": None,
                            "error": str(exc),
                            "conservative_charge": claimed,
                        }
                    )
                    raise
                calls.append(
                    {
                        "purpose": purpose,
                        "seconds": time.monotonic() - started,
                        "usage": raw.get("usage"),
                        "finish_reason": raw["choices"][0].get("finish_reason"),
                        "response": raw,
                    }
                )
                output_budget.settle(claimed, raw.get("usage"))
                return raw

            snapshot_record = {"task_id": fixture["task_id"], "status": "running"}
            report["snapshots"].append(snapshot_record)
            compacted = deepcopy(fixture["messages"])
            completed_before = len(report["rows"])
            try:
                # Both controlled windows use identical source snapshot and one shared generated summary.
                original = fixture["messages"]
                compacted = deepcopy(original)
                original_tokens = count(original)
                started = time.monotonic()
                with AsyncCompactor(
                    CompactionConfig(), summarize, count_tokens=count, emit=events.append
                ) as compactor:
                    applied = compactor.maintain(
                        compacted,
                        token_count=original_tokens,
                        context_budget=32768 - 4096 - 256,
                        loaded_skills=[],
                        loaded_tools=["bash"],
                        wait_timeout=remaining(),
                    )
                compaction_seconds = time.monotonic() - started
                for window in manifest["windows"]:
                    budget = window - 4096 - 256
                    fifo, fifo_removed = fifo_context(original, count, budget, fast=True)
                    effective, fallback_removed = fifo_context(compacted, count, budget, fast=True)
                    row = {
                        "task_id": fixture["task_id"],
                        "context_window": window,
                        "input_budget": budget,
                        "input_tokens": original_tokens,
                        "fifo_tokens": count(fifo),
                        "compaction_tokens_before_fallback": count(compacted),
                        "compaction_tokens": count(effective),
                        "compaction_applied": applied,
                        "fifo_input_reduction_fraction": 1 - count(fifo) / original_tokens,
                        "compaction_input_reduction_fraction": 1
                        - count(effective) / original_tokens,
                        "summary_latency_seconds_shared_between_windows": sum(
                            call["seconds"] for call in calls
                        ),
                        "fifo_removed_turns": fifo_removed,
                        "compaction_fallback_turns": fallback_removed,
                        "fifo_retention": retention(fifo, fixture["facts"]),
                        "compaction_retention": retention(effective, fixture["facts"]),
                        "compaction_seconds_shared_between_windows": compaction_seconds,
                        "summary_completion_tokens_shared_between_windows": (
                            sum(call["usage"]["completion_tokens"] for call in calls)
                            if all(
                                isinstance((call.get("usage") or {}).get("completion_tokens"), int)
                                for call in calls
                            )
                            else None
                        ),
                    }
                    report["rows"].append(row)
                    persist()
                snapshot_record["status"] = "completed"
            except (ProbeDeadline, httpx.TimeoutException) as exc:
                snapshot_record.update(
                    status="partial"
                    if len(report["rows"]) > completed_before
                    else "deadline_exceeded",
                    reason=str(exc),
                )
            except (httpx.HTTPError, ValueError, KeyError) as exc:
                snapshot_record.update(status="failed", reason=f"{type(exc).__name__}: {exc}")
            finally:
                save(
                    output_dir / f"memory-live-{fixture['task_id']}.json",
                    {
                        "calls": calls,
                        "events": events,
                        "compacted_messages": compacted,
                        "snapshot_status": snapshot_record,
                    },
                )
                persist()
    report["status"] = (
        "completed"
        if all(item["status"] == "completed" for item in report["snapshots"])
        else "partial"
    )
    persist()
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    prep = sub.add_parser("prepare")
    prep.add_argument("--run-dir", type=Path, default=Path("runs/20261213T114250Z-35521b0c"))
    prep.add_argument("--output-dir", type=Path, default=Path("docs/evidence"))
    live = sub.add_parser("run")
    live.add_argument("--manifest", type=Path, default=Path("docs/evidence/memory-manifest.json"))
    live.add_argument("--endpoint", required=True)
    live.add_argument("--model", required=True)
    live.add_argument("--allow-inference", action="store_true")
    live.add_argument("--timeout-seconds", type=float, default=300)
    args = parser.parse_args()
    if args.command == "prepare":
        result = prepare(args.run_dir, args.output_dir)
    else:
        import os

        result = run_probe(
            args.manifest,
            args.endpoint,
            args.model,
            allow_inference=args.allow_inference,
            api_key=os.environ.get("LLM_API_KEY", "EMPTY"),
            timeout_seconds=args.timeout_seconds,
        )
    print(
        json.dumps(
            {
                "mode": result["mode"],
                "rows": len(result["rows"]),
                "inference_executed": result["inference_executed"],
            }
        )
    )


if __name__ == "__main__":
    main()

"""Read-only live trajectory diagnostics. Never reads patches, tests or grader artifacts."""

import argparse
import hashlib
import json
import re
from collections import Counter, defaultdict
from pathlib import Path

DISCOVERY = {"search_tools", "load_tool", "search_skills", "load_skill"}


def category(purpose):
    if purpose.startswith("subagent:"):
        return "subagents"
    return "compaction" if purpose.startswith("compaction") else "agent"


def failure_kind(result):
    raw = result.get("error")
    if isinstance(raw, dict):
        return raw.get("code", "tool_error")
    if raw:
        return str(raw)
    if not result.get("isError") and not result.get("exit_code", 0):
        return None
    text = json.dumps(result, ensure_ascii=False).lower()
    for name, pattern in (
        ("missing_dependency", r"modulenotfounderror|no module named|importerror"),
        ("missing_path", r"no such file|file not found|cannot access"),
        ("syntax_error", r"syntaxerror|indentationerror|syntax error"),
        ("edit_mismatch", r"could not find|no match|oldtext|patch failed|patch does not apply"),
        ("timeout", r"timed out|timeout"),
        ("test_failure", r"assertionerror|failed.*test|failures|\bfailed\b"),
    ):
        if re.search(pattern, text):
            return name
    return "command_nonzero" if result.get("exit_code", 0) else "tool_error"


def analyze_task(folder):
    result_path = folder / "result.json"
    result = json.loads(result_path.read_text()) if result_path.exists() else {}
    attempts = sorted(folder.glob("attempt-*"), key=lambda p: p.stat().st_mtime)
    attempt = (
        folder / result["attempt"]
        if result.get("attempt")
        else (attempts[-1] if attempts else None)
    )
    report = {
        "instance_id": folder.name,
        "status": result.get("status", "running"),
        "attempt": attempt.name if attempt else None,
        "model_calls": 0,
        "tool_calls": 0,
        "output_tokens": 0,
        "input_tokens": 0,
        "cached_tokens": 0,
        "cache_usage_complete": True,
        "model_seconds": 0.0,
        "tool_response_bytes": 0,
        "discovery_response_bytes": 0,
        "discovery_model_output_tokens": 0,
        "discovery_turns": 0,
        "repeated_tool_requests": 0,
        "repeated_failed_requests": 0,
        "malformed_records": 0,
        "partial_tail": False,
        "child_patches_collected": 0,
        "child_patch_apply_attempts": 0,
        "child_patch_apply_successes": 0,
        "test_pipelines_without_inline_pipefail": 0,
        "zero_exit_with_failure_text": 0,
        "maximum_request_output_tokens": 0,
        "maximum_request_input_tokens": 0,
        "requests_with_tool_protocol_errors": 0,
    }
    counts = {
        key: Counter()
        for key in (
            "by_purpose_output",
            "by_purpose_calls",
            "finish_reasons",
            "tool_names",
            "tool_errors",
            "events",
            "child_statuses",
            "repeated_tool_names",
        )
    }
    signatures = Counter()
    failed_signatures = set()
    calls = {}
    child_patches = set()
    path = attempt / "trajectory.jsonl" if attempt else None
    if not path or not path.exists():
        return {**report, **counts}
    with path.open() as stream:
        for line in stream:
            if not line.endswith("\n"):
                report["partial_tail"] = True
                continue
            try:
                event = json.loads(line)
            except json.JSONDecodeError:
                report["malformed_records"] += 1
                continue
            kind = event.get("type", "unknown")
            counts["events"][kind] += 1
            if kind == "model_request":
                pending = set()
                invalid = False
                for message in (event.get("payload") or {}).get("messages", []):
                    if message.get("role") == "assistant":
                        invalid |= bool(pending)
                        ids = [call.get("id") for call in message.get("tool_calls") or []]
                        invalid |= len(ids) != len(set(ids)) or None in ids
                        pending = set(ids)
                    elif message.get("role") == "tool":
                        identifier = message.get("tool_call_id")
                        invalid |= identifier not in pending
                        pending.discard(identifier)
                    elif pending:
                        invalid = True
                invalid |= bool(pending)
                report["requests_with_tool_protocol_errors"] += int(invalid)
            if kind == "model":
                purpose = event.get("purpose", "agent")
                group = category(purpose)
                actor = purpose.split(":", 1)[1] if purpose.startswith("subagent:") else "main"
                usage = event.get("usage") or {}
                output = usage.get("completion_tokens", 0)
                report["maximum_request_output_tokens"] = max(
                    report["maximum_request_output_tokens"], output
                )
                report["maximum_request_input_tokens"] = max(
                    report["maximum_request_input_tokens"], usage.get("prompt_tokens", 0)
                )
                report["last_finish_reason"] = event.get("finish_reason")
                report["last_response_content_chars"] = len(
                    (event.get("message") or {}).get("content") or ""
                )
                report["last_response_output_tokens"] = output
                report["model_calls"] += 1
                report["output_tokens"] += output
                report["input_tokens"] += usage.get("prompt_tokens", 0)
                cached = (usage.get("prompt_tokens_details") or {}).get("cached_tokens")
                if cached is None:
                    report["cache_usage_complete"] = False
                else:
                    report["cached_tokens"] += cached
                report["model_seconds"] += event.get("seconds", 0)
                counts["by_purpose_output"][group] += output
                counts["by_purpose_calls"][group] += 1
                counts["finish_reasons"][event.get("finish_reason") or "missing"] += 1
                discovery = False
                for call in (event.get("message") or {}).get("tool_calls") or []:
                    function = call.get("function") or {}
                    name = function.get("name", "unknown")
                    raw = function.get("arguments", "")
                    try:
                        args = json.loads(raw)
                        canonical = json.dumps(args, sort_keys=True, ensure_ascii=False)
                    except (json.JSONDecodeError, TypeError):
                        args = {}
                        canonical = str(raw)
                    display_name = (
                        args.get("name", name)
                        if name == "invoke_tool" and isinstance(args, dict)
                        else name
                    )
                    signature = hashlib.sha256(
                        (actor + "\0" + name + "\0" + canonical).encode()
                    ).hexdigest()
                    signatures[signature] += 1
                    if signatures[signature] > 1:
                        report["repeated_tool_requests"] += 1
                        counts["repeated_tool_names"][display_name] += 1
                    if signature in failed_signatures:
                        report["repeated_failed_requests"] += 1
                    calls[(actor, call.get("id"))] = (name, display_name, signature, canonical)
                    discovery |= name in DISCOVERY
                if discovery:
                    report["discovery_turns"] += 1
                    report["discovery_model_output_tokens"] += output
            elif kind in ("tool", "subagent_tool"):
                actor = event.get("agent_id", "main")
                info = event.get("result") or {}
                name, display, signature, canonical = calls.get(
                    (actor, event.get("tool_call_id")), ("unknown", "unknown", None, "")
                )
                counts["tool_names"][display] += 1
                report["tool_calls"] += 1
                size = len(json.dumps(info, ensure_ascii=False).encode())
                report["tool_response_bytes"] += size
                if name in DISCOVERY:
                    report["discovery_response_bytes"] += size
                if (
                    display == "bash"
                    and "|" in canonical
                    and "pipefail" not in canonical
                    and any(term in canonical for term in ("pytest", "runtests.py", "bin/test"))
                ):
                    report["test_pipelines_without_inline_pipefail"] += 1
                visible = info.get("output", "") or "\n".join(
                    block.get("text", "")
                    for block in info.get("content", [])
                    if isinstance(block, dict)
                )
                if (
                    not info.get("exit_code", 0)
                    and not info.get("error")
                    and not info.get("isError")
                    and re.search(
                        r"\b[1-9]\d* failed\b|^FAILED[ (]|^FAIL:|^ERROR:", visible, re.MULTILINE
                    )
                ):
                    report["zero_exit_with_failure_text"] += 1
                failure = failure_kind(info)
                if failure:
                    counts["tool_errors"][failure] += 1
                    if signature:
                        failed_signatures.add(signature)
                artifact = info.get("patch_artifact")
                if artifact and artifact not in child_patches:
                    child_patches.add(artifact)
                    report["child_patches_collected"] += 1
                if (
                    display == "bash"
                    and ("git apply" in canonical or "patch " in canonical)
                    and any(artifact in canonical for artifact in child_patches)
                ):
                    report["child_patch_apply_attempts"] += 1
                    report["child_patch_apply_successes"] += int(not failure)
            elif kind == "subagent_complete":
                counts["child_statuses"][event.get("status", "unknown")] += 1
            elif kind == "budget_final":
                report["accounted_output_tokens"] = event.get("spent")
            elif kind == "final_answer":
                report["final_answer_fallback"] = event.get("fallback")
                report["forced_finalization"] = event.get("forced_finalization")
    if not report["cache_usage_complete"]:
        report["cached_tokens"] = None
    return {**report, **{key: dict(value) for key, value in counts.items()}}


def analyze(directory, subset=None):
    manifest_path = directory / "manifest.json"
    manifest = json.loads(manifest_path.read_text()) if manifest_path.exists() else {}
    harness_pipefail = manifest.get("config", {}).get("features", {}).get("pipefail")
    tasks = [
        analyze_task(folder)
        for folder in sorted((directory / "tasks").iterdir())
        if folder.is_dir() and (subset is None or folder.name in subset)
    ]
    totals = Counter()
    grouped = defaultdict(Counter)
    for task in tasks:
        for key, value in task.items():
            if isinstance(value, dict):
                grouped[key].update(value)
            elif isinstance(value, (int, float)) and not isinstance(value, bool):
                if key.startswith("maximum_"):
                    totals[key] = max(totals[key], value)
                elif not key.startswith("last_"):
                    totals[key] += value
    if any(task["cached_tokens"] is None for task in tasks):
        totals["cached_tokens"] = None
    return {
        "run": directory.name,
        "actual_harness_pipefail": harness_pipefail,
        "tasks_seen": len(tasks),
        "statuses": dict(Counter(task["status"] for task in tasks)),
        "totals": dict(totals),
        "counts": {key: dict(value) for key, value in grouped.items()},
        "tasks": tasks,
        "limitations": [
            "The inline-pipefail counter inspects raw model commands; actual_harness_pipefail reports the adapter setting, which may prepend pipefail.",
            "zero_exit_with_failure_text is a heuristic: source snippets, intentionally failing demonstrations or pre-existing failures can match.",
            "Generation/operational diagnostics only: no reference patches, test patches or grader hints are read.",
            "Discovery output includes the whole model turn (reasoning included), not an exact marginal token attribution.",
            "Repeated identical calls may be intentional verification; failed repeats are candidates for inspection.",
            "Child patch application is detected only for explicit git apply/patch commands naming collected artifacts; causal quality benefit is not inferred.",
            "Incomplete final JSONL line is ignored during live reads; malformed complete records are counted.",
            "Only the current/result attempt is summarized; server usage and conservatively accounted budget are separate.",
        ],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    parser.add_argument("--subset", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--summary", action="store_true")
    args = parser.parse_args()
    subset = set(json.loads(args.subset.read_text())["instance_ids"]) if args.subset else None
    report = analyze(args.run, subset)
    if args.output:
        args.output.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n")
    if args.summary:
        report.pop("tasks")
    print(json.dumps(report, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()

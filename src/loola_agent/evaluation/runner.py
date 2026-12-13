"""Parallel task execution, atomic checkpoints and SWE-bench prediction export."""

import fcntl
import hashlib
import json
import os
import subprocess
import threading
import time
import traceback
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from uuid import uuid4

import httpx

from loola_agent.agent.loop import run_loop
from loola_agent.agent.trajectory import save_state
from loola_agent.config import ExperimentConfig
from loola_agent.evaluation.dataset import load_tasks
from loola_agent.models.client import ContextLimit, ModelClient
from loola_agent.sandbox.docker import DockerSandbox, OutputLimit, image_name


def write_json(path, value):
    save_state(path, value)


def load_plan(directory):
    manifest = json.loads((directory / "manifest.json").read_text())
    config = ExperimentConfig.model_validate(manifest["config"])
    from loola_agent.evaluation.dataset import verify_dataset

    verify_dataset(config.dataset_dir, manifest["dataset"])
    indexed = {task.instance_id: task for task in load_tasks(config.dataset_dir)}
    return manifest, config, [indexed[key] for key in manifest["instance_ids"]]


def pull_images(directory):
    _, config, tasks = load_plan(directory)

    def pull(task):
        image = image_name(task.instance_id)
        inspected = subprocess.run(
            [*config.sandbox.docker_command, "image", "inspect", image],
            capture_output=True,
            check=False,
        )
        if inspected.returncode:
            log = directory / f"pull-{task.instance_id}.log"
            with log.open("w") as stream:
                subprocess.run(
                    [*config.sandbox.docker_command, "pull", image],
                    stdout=stream,
                    stderr=subprocess.STDOUT,
                    timeout=1800,
                    check=True,
                )
        return task.instance_id

    with ThreadPoolExecutor(max_workers=4) as pool:
        for result in pool.map(pull, tasks):
            print("Image ready:", result, flush=True)


def task_run(task, config, directory):
    destination = directory / "tasks" / task.instance_id
    destination.mkdir(parents=True, exist_ok=True)
    resume_path = destination / "resume.json"
    if config.features.checkpointing and resume_path.exists():
        attempt = destination / json.loads(resume_path.read_text())["attempt"]
    else:
        attempt = destination / ("attempt-" + uuid4().hex[:8])
        attempt.mkdir()
        if config.features.checkpointing:
            write_json(resume_path, {"attempt": attempt.name})
    started = time.monotonic()
    result = {
        "instance_id": task.instance_id,
        "attempt": attempt.name,
        "status": "running",
        "prompt_tokens": 0,
        "completion_tokens": 0,
        "cached_tokens": 0,
        "cached_tokens_available": True,
        "model_calls": 0,
        "usage_by_purpose": {},
        "model_seconds": 0.0,
        "tool_calls": 0,
        "tool_errors": 0,
        "tool_seconds": 0.0,
        "context_drop_events": 0,
        "dropped_turns": 0,
        "dropped_tokens": 0,
    }
    progress = attempt / "progress.json"
    if config.features.checkpointing and progress.exists():
        result.update(json.loads(progress.read_text()))
    sandbox = DockerSandbox(task, config.sandbox)
    sandbox.pipefail = config.features.pipefail
    if config.features.tool_output_truncation:
        sandbox.output_limits = (config.tools.max_output_bytes, config.tools.max_output_lines)
    client = ModelClient(config.model)
    patch = ""
    with (attempt / "trajectory.jsonl").open("a") as trajectory:
        event_lock = threading.RLock()

        def record(event):
            trajectory.write(json.dumps(event, ensure_ascii=False) + "\n")
            trajectory.flush()
            os.fsync(trajectory.fileno())
            if event["type"] == "model":
                result["model_calls"] += 1
                result["model_seconds"] += event["seconds"]
                usage = event.get("usage") or {}
                purpose = event.get("purpose", "agent")
                category = (
                    "subagents"
                    if purpose.startswith("subagent:")
                    else ("compaction" if purpose.startswith("compaction") else "agent")
                )
                grouped = result.setdefault("usage_by_purpose", {}).setdefault(
                    category,
                    {"model_calls": 0, "prompt_tokens": 0, "completion_tokens": 0, "seconds": 0.0},
                )
                grouped["model_calls"] += 1
                grouped["prompt_tokens"] += usage.get("prompt_tokens", 0)
                grouped["completion_tokens"] += usage.get("completion_tokens", 0)
                grouped["seconds"] += event["seconds"]
                result["prompt_tokens"] += usage.get("prompt_tokens", 0)
                result["completion_tokens"] += usage.get("completion_tokens", 0)
                cached = (usage.get("prompt_tokens_details") or {}).get("cached_tokens")
                if cached is None:
                    result["cached_tokens_available"] = False
                else:
                    result["cached_tokens"] += cached
            elif event["type"] == "final_answer":
                result["final_answer"] = event["content"]
                result["final_answer_fallback"] = event["fallback"]
                result["forced_finalization"] = event["forced_finalization"]
            elif event["type"] == "budget_final":
                result["accounted_output_tokens"] = event["spent"]
                result["output_token_budget"] = event["limit"]
            elif event["type"] == "tool":
                result["tool_calls"] += 1
                info = event["result"]
                result["tool_seconds"] += info.get("seconds", 0)
                result["tool_errors"] += int(
                    bool(info.get("error") or info.get("isError") or info.get("exit_code", 0))
                )
            elif event["type"] == "context_drop":
                result["context_drop_events"] += 1
                result["dropped_turns"] += event["turns"]
                if event.get("tokens_removed") is None:
                    result["dropped_tokens"] = None
                elif result["dropped_tokens"] is not None:
                    result["dropped_tokens"] += event["tokens_removed"]

        def emit(event):
            with event_lock:
                record(event)
                if config.features.checkpointing:
                    write_json(progress, result)

        try:
            sandbox.start()
            if config.features.pi_tools:
                sandbox.install_pi_runtime(config.tools.runtime_dir)
            result["image_id"] = sandbox.image_id
            result["initial_commit"] = sandbox.initial_commit
            result["status"] = run_loop(
                task, config, client, sandbox, emit, checkpoint_path=attempt / "checkpoint.json"
            )
        except ContextLimit as exc:
            result.update(status="context_limit", error=str(exc))
        except OutputLimit as exc:
            result.update(status="tool_output_limit", error=str(exc))
        except TimeoutError as exc:
            result.update(status="timeout", error=str(exc))
        except Exception as exc:  # noqa: BLE001 — isolate a failed task, retain traceback, never hide it.
            result.update(status="infrastructure_error", error=str(exc))
            (attempt / "error.txt").write_text(traceback.format_exc())
        finally:
            if sandbox.started:
                try:
                    patch = sandbox.patch()
                except Exception as exc:  # noqa: BLE001 — extraction failure must be recorded.
                    result.update(status="patch_error", patch_error=str(exc))
            try:
                sandbox.close()
            except Exception as exc:  # noqa: BLE001 — preserve cleanup failure for operator.
                result["cleanup_error"] = str(exc)
            client.close()
    result["seconds"] = time.monotonic() - started
    result["patch_bytes"] = len(patch.encode())
    if not result["cached_tokens_available"]:
        result["cached_tokens"] = None
    with (attempt / "patch.diff").open("w") as stream:
        stream.write(patch)
        stream.flush()
        os.fsync(stream.fileno())
    result["patch_path"] = str((attempt / "patch.diff").relative_to(directory))
    write_json(destination / "result.json", result)
    checkpoint_path = attempt / "checkpoint.json"
    if config.features.checkpointing and checkpoint_path.exists():
        from loola_agent.sandbox.checkpoint import Checkpoints

        try:
            Checkpoints(sandbox, checkpoint_path, lambda event: None).cleanup()
        except Exception as exc:  # noqa: BLE001 — result is durable; retain cleanup diagnostic.
            result["checkpoint_cleanup_error"] = str(exc)
            write_json(destination / "result.json", result)
    return result


def export(directory, config, tasks, wall_seconds):
    results = []
    predictions = []
    for task in tasks:
        path = directory / "tasks" / task.instance_id / "result.json"
        if not path.exists():
            continue
        result = json.loads(path.read_text())
        results.append(result)
        predictions.append(
            {
                "instance_id": task.instance_id,
                "model_name_or_path": config.model.name,
                "model_patch": (directory / result["patch_path"]).read_text(),
            }
        )
    temporary = directory / "predictions.tmp"
    temporary.write_text("".join(json.dumps(p) + "\n" for p in predictions))
    temporary.replace(directory / "predictions.jsonl")
    counts = {}
    for result in results:
        counts[result["status"]] = counts.get(result["status"], 0) + 1
    summary = {
        "selected": len(tasks),
        "completed": len(results),
        "statuses": counts,
        "wall_seconds": wall_seconds,
        "concurrency": config.concurrency,
        "prompt_tokens": sum(r["prompt_tokens"] for r in results),
        "completion_tokens": sum(r["completion_tokens"] for r in results),
        "cached_tokens": (
            sum(r["cached_tokens"] for r in results)
            if all(r["cached_tokens"] is not None for r in results)
            else None
        ),
        "note": "Generation status only; quality requires official SWE-bench grading.",
    }
    summary["output_tokens_per_wall_second"] = summary["completion_tokens"] / max(
        wall_seconds, 1e-6
    )
    write_json(directory / "generation-summary.json", summary)


def save_metrics(config, path):
    try:
        url = config.model.base_url.removesuffix("/v1").rstrip("/") + "/metrics"
        response = httpx.get(url, timeout=10)
        response.raise_for_status()
        path.write_text(response.text)
    except httpx.HTTPError as exc:
        path.with_suffix(".error.txt").write_text(str(exc))


def artifact_hashes(config):
    paths = []
    if config.features.pi_tools:
        paths.extend([config.tools.catalog_path])
        paths.extend(path for path in config.tools.runtime_dir.rglob("*") if path.is_file())
    if config.features.skills:
        paths.extend(config.tools.skills_dir.rglob("*.json"))
    hashes = {
        "config": hashlib.sha256(
            json.dumps(config.model_dump(mode="json"), sort_keys=True).encode()
        ).hexdigest()
    }
    for path in sorted(set(paths)):
        with path.open("rb") as stream:
            hashes[str(path)] = hashlib.file_digest(stream, "sha256").hexdigest()
    return hashes


def run(directory, worker=task_run):
    manifest, config, tasks = load_plan(directory)
    if config.features.repository_map or config.features.self_verification:
        raise ValueError("repository_map and self_verification are not implemented")
    with (directory / ".runner.lock").open("w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        source_root = Path(__file__).resolve().parents[1]
        hashes = {
            str(path.relative_to(source_root)): hashlib.sha256(path.read_bytes()).hexdigest()
            for path in sorted(source_root.rglob("*.py"))
        }
        if manifest.get("source_sha256", hashes) != hashes:
            raise ValueError("Harness changed since this run started; create a new run")
        artifacts = artifact_hashes(config)
        if manifest.get("artifact_sha256", artifacts) != artifacts:
            raise ValueError("Configuration/tool/skill/runtime artifacts changed; create a new run")
        manifest["artifact_sha256"] = artifacts
        manifest["source_sha256"] = hashes
        manifest["config"] = config.model_dump(mode="json")
        pending = [
            task
            for task in tasks
            if not (directory / "tasks" / task.instance_id / "result.json").exists()
        ]
        started = time.monotonic()
        previous_wall = manifest.get("elapsed_seconds", 0)
        manifest["status"] = "running"
        write_json(directory / "manifest.json", manifest)
        save_metrics(config, directory / f"metrics-before-{uuid4().hex[:8]}.txt")
        try:
            with ThreadPoolExecutor(max_workers=config.concurrency) as pool:
                futures = {pool.submit(worker, task, config, directory): task for task in pending}
                for future in as_completed(futures):
                    result = future.result()
                    manifest["elapsed_seconds"] = previous_wall + time.monotonic() - started
                    export(directory, config, tasks, manifest["elapsed_seconds"])
                    write_json(directory / "manifest.json", manifest)
                    print(
                        json.dumps({k: result[k] for k in ("instance_id", "status", "seconds")}),
                        flush=True,
                    )
            manifest["status"] = "generated"
        finally:
            manifest["elapsed_seconds"] = previous_wall + time.monotonic() - started
            write_json(directory / "manifest.json", manifest)
            save_metrics(config, directory / f"metrics-after-{uuid4().hex[:8]}.txt")

"""Prepare reproducible experiments and run the parallel coding-agent harness."""

import argparse
import hashlib
import json
import random
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from loola_agent.config import ExperimentConfig
from loola_agent.evaluation.dataset import load_tasks


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["config", "prepare", "/goal", "images", "run"])
    parser.add_argument("--config", type=Path, default=Path("configs/baseline.toml"))
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument(
        "--goal",
        action="store_true",
        help="Prepare a new experiment with bounded persistent goal continuation",
    )
    parser.add_argument(
        "--instance-ids-file",
        type=Path,
        help="Fixed selection JSON list or manifest with instance_ids",
    )
    parser.add_argument("--run-dir", type=Path)
    args = parser.parse_args()
    if args.goal and args.command != "prepare":
        parser.error("--goal is only valid with prepare; use /goal as a preparation alias")
    if args.command in {"images", "run"}:
        if args.run_dir is None:
            parser.error("--run-dir is required for images/run")
        from loola_agent.evaluation.runner import pull_images, run

        (pull_images if args.command == "images" else run)(args.run_dir)
        return
    config = ExperimentConfig.load(args.config)
    if args.command == "/goal" or args.goal:
        config = config.model_copy(
            update={"features": config.features.model_copy(update={"goal_mode": True})}
        )
    if args.command == "config":
        print(config.model_dump_json(indent=2))
        return
    tasks = sorted(load_tasks(config.dataset_dir), key=lambda task: task.instance_id)
    if args.limit is not None and not 1 <= args.limit <= len(tasks):
        parser.error(f"--limit must be between 1 and {len(tasks)}")
    selection = None
    if args.instance_ids_file:
        if args.limit is not None:
            parser.error("Use --instance-ids-file or --limit, not both")
        selection = json.loads(args.instance_ids_file.read_text())
        identifiers = selection.get("instance_ids") if isinstance(selection, dict) else selection
        if (
            not isinstance(identifiers, list)
            or not identifiers
            or any(not isinstance(x, str) for x in identifiers)
        ):
            parser.error("Selection must contain a nonempty list of instance IDs")
        by_id = {task.instance_id: task for task in tasks}
        if len(set(identifiers)) != len(identifiers) or set(identifiers) - by_id.keys():
            parser.error("Selection has duplicate or unknown instance IDs")
        tasks = [by_id[identifier] for identifier in identifiers]
    else:
        random.Random(config.seed).shuffle(tasks)
        tasks = tasks[: args.limit]
    dataset_manifest = json.loads((config.dataset_dir / "manifest.json").read_text())
    for relative_path, expected in dataset_manifest["sha256"].items():
        actual = hashlib.sha256((config.dataset_dir / relative_path).read_bytes()).hexdigest()
        if actual != expected:
            raise ValueError(f"Dataset checksum mismatch: {relative_path}")
    run_id = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ") + "-" + uuid4().hex[:8]
    output = config.runs_dir / run_id
    output.mkdir(parents=True, exist_ok=False)
    manifest = {
        "run_id": run_id,
        "status": "planned",
        "config": config.model_dump(mode="json"),
        "dataset": dataset_manifest,
        "instance_ids": [t.instance_id for t in tasks],
        "selection": selection,
        "note": "Feature configuration and task IDs fixed at preparation; grading artifacts are host-only",
    }
    (output / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    from loola_agent.evaluation.dataset import export_grading_dataset

    export_grading_dataset(
        config.dataset_dir, manifest["instance_ids"], output / "grading_dataset.jsonl"
    )
    print(output / "manifest.json")

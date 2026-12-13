"""Public task view intentionally excludes gold patches and grader tests."""

from dataclasses import dataclass
from pathlib import Path

import pyarrow.parquet as pq

AGENT_COLUMNS = ("instance_id", "repo", "base_commit", "problem_statement")


@dataclass(frozen=True)
class Task:
    instance_id: str
    repo: str
    base_commit: str
    problem_statement: str


def load_tasks(directory: Path) -> list[Task]:
    paths = sorted((directory / "data").glob("test-*.parquet"))
    if not paths:
        raise FileNotFoundError(f"No test parquet in {directory}; run download script first")
    tasks = [
        Task(**row)
        for path in paths
        for row in pq.read_table(path, columns=list(AGENT_COLUMNS)).to_pylist()
    ]
    if len({task.instance_id for task in tasks}) != len(tasks):
        raise ValueError("Duplicate instance IDs")
    return tasks


def verify_dataset(directory: Path, manifest: dict) -> None:
    import hashlib

    for relative, expected in manifest["sha256"].items():
        if hashlib.sha256((directory / relative).read_bytes()).hexdigest() != expected:
            raise ValueError(f"Dataset checksum mismatch: {relative}")


def export_grading_dataset(directory: Path, instance_ids: list[str], destination: Path) -> None:
    """Privileged grading data: host-only; never mount into an agent container."""
    import json

    selected = set(instance_ids)
    rows = [
        row
        for path in sorted((directory / "data").glob("test-*.parquet"))
        for row in pq.read_table(path).to_pylist()
        if row["instance_id"] in selected
    ]
    destination.write_text("".join(json.dumps(row) + "\n" for row in rows))

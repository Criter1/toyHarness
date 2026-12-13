import pyarrow as pa
import pyarrow.parquet as pq
import pytest
from pydantic import ValidationError

from loola_agent.config import ExperimentConfig
from loola_agent.evaluation.dataset import load_tasks


def test_feature_typo_is_not_silently_ignored():
    with pytest.raises(ValidationError):
        ExperimentConfig(features={"context_compacton": True})


def test_agent_task_has_no_reference_answer(tmp_path):
    directory = tmp_path / "data"
    directory.mkdir()
    pq.write_table(
        pa.Table.from_pylist(
            [
                {
                    "instance_id": "example-1",
                    "repo": "org/repo",
                    "base_commit": "abc",
                    "problem_statement": "Fix the bug",
                    "patch": "SECRET SOLUTION",
                    "test_patch": "SECRET TESTS",
                    "hints_text": "SECRET HINTS",
                }
            ]
        ),
        directory / "test-00000.parquet",
    )
    (task,) = load_tasks(tmp_path)
    assert set(vars(task)) == {"instance_id", "repo", "base_commit", "problem_statement"}
    assert "SECRET" not in repr(task)

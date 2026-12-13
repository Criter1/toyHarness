import importlib.util
import json
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location("memory_probe", Path("scripts/memory_probe.py"))
probe = importlib.util.module_from_spec(spec)
spec.loader.exec_module(probe)


def trajectory(path):
    events = [
        {
            "type": "initial_messages",
            "messages": [
                {"role": "system", "content": "stable"},
                {"role": "user", "content": "fix bug"},
            ],
        },
        {
            "type": "model",
            "turn": 0,
            "usage": {"prompt_tokens": 30},
            "message": {
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {
                        "id": "a",
                        "function": {
                            "name": "bash",
                            "arguments": json.dumps({"command": "cat a.py"}),
                        },
                    },
                    {
                        "id": "b",
                        "function": {
                            "name": "bash",
                            "arguments": json.dumps({"command": "pytest"}),
                        },
                    },
                ],
            },
        },
        {"type": "tool", "tool_call_id": "a", "result": {"exit_code": 0, "output": "src/a.py\n"}},
        {
            "type": "tool",
            "tool_call_id": "b",
            "result": {"exit_code": 1, "output": "RuntimeError: broken state"},
        },
        {
            "type": "model",
            "turn": 1,
            "usage": {"prompt_tokens": 150},
            "message": {"role": "assistant", "content": "Finished"},
        },
    ]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(json.dumps(event) for event in events))
    return events


def test_peak_snapshot_is_before_model_and_has_full_tool_group(tmp_path):
    path = tmp_path / "trajectory.jsonl"
    events = trajectory(path)
    snapshot = probe.peak_snapshot(path)
    assert snapshot["recorded_prompt_tokens"] == 150
    assert snapshot["before_model_turn"] == 1
    assert len(snapshot["messages"]) == 5
    assert snapshot["messages"][:2] == events[0]["messages"]
    assert "Finished" not in probe.serialized(snapshot)
    assert snapshot["message_source_lines"] == [1, 1, 2, 3, 4]


def test_facts_come_from_tool_observations_not_model_assertions(tmp_path):
    path = tmp_path / "trajectory.jsonl"
    trajectory(path)
    snapshot = probe.peak_snapshot(path)
    snapshot["messages"][2]["content"] = "Invented /testbed/secret.py and ImaginaryError: bad"
    facts = probe.evidence_facts(snapshot)
    needles = [fact["needles"][0] for fact in facts]
    assert "src/a.py" in needles
    assert "pytest" in needles
    assert "RuntimeError: broken state" in needles
    assert not any("secret" in needle or "Imaginary" in needle for needle in needles)
    assert probe.retention(snapshot["messages"], facts)["rate"] == 1
    assert probe.retention(snapshot["messages"][:2], facts)["rate"] == 0


def test_fifo_never_splits_multi_tool_group(tmp_path):
    path = tmp_path / "trajectory.jsonl"
    trajectory(path)
    messages = probe.peak_snapshot(path)["messages"]
    fitted, removed = probe.fifo_context(messages, lambda m: len(m) * 100, 300)
    assert fitted == messages[:2]
    assert removed == 1
    assert len(messages) == 5


def test_prepare_ignores_gold_and_marks_estimates_and_unexecuted_compaction(tmp_path):
    run = tmp_path / "run"
    trajectory(run / "tasks" / "synthetic" / "attempt-a" / "trajectory.jsonl")
    (run / "grading_dataset.jsonl").write_text("SECRET GOLD MUST NOT BE READ")
    report = probe.prepare(run, tmp_path / "output", ["synthetic"], windows=[8192])
    assert report["inference_executed"] is False
    assert report["compaction_results"] is None
    assert "not exact" in report["token_method"]
    assert "SECRET GOLD" not in (tmp_path / "output" / "memory-synthetic.json").read_text()
    manifest = json.loads((tmp_path / "output" / "memory-manifest.json").read_text())
    fixture = json.loads((tmp_path / "output" / "memory-synthetic.json").read_text())
    assert manifest["snapshots"][0]["sha256"] == probe.sha(fixture)


def test_live_requires_explicit_permission_before_any_file_or_network_access(tmp_path):
    with pytest.raises(PermissionError, match="allow-inference"):
        probe.run_probe(tmp_path / "missing.json", "http://must-not-contact", "model")


def test_context_drop_events_are_replayed(tmp_path):
    path = tmp_path / "trajectory.jsonl"
    events = trajectory(path)
    events = events[:-1] + [
        {"type": "context_drop", "messages": 3},
        {
            "type": "model",
            "turn": 2,
            "usage": {"prompt_tokens": 45},
            "message": {"role": "assistant", "content": "answer"},
        },
    ]
    path.write_text("\n".join(json.dumps(event) for event in events))
    snapshot = probe.peak_snapshot(path)
    assert snapshot["before_model_turn"] == 2
    assert len(snapshot["messages"]) == 2


def test_live_probe_with_fake_transport_accounts_summary_once_for_both_windows(
    tmp_path, monkeypatch
):
    import httpx

    messages = [{"role": "system", "content": "stable"}, {"role": "user", "content": "task"}]
    for index in range(12):
        messages.extend(
            [
                {
                    "role": "assistant",
                    "tool_calls": [
                        {
                            "id": str(index),
                            "function": {"name": "bash", "arguments": '{"command":"read"}'},
                        }
                    ],
                },
                {"role": "tool", "tool_call_id": str(index), "content": "src/a.py " + "x" * 20000},
            ]
        )
    fixture = {
        "messages": messages,
        "tools": [],
        "task_id": "synthetic",
        "facts": [
            {
                "id": "one",
                "category": "source_path",
                "needles": ["src/a.py"],
                "description": "WITHHELD_CHECK_MUST_NOT_ENTER_SUMMARY_PROMPT",
            }
        ],
    }
    probe.save(tmp_path / "fixture.json", fixture)
    probe.save(
        tmp_path / "manifest.json",
        {
            "windows": [32768, 65536],
            "snapshots": [{"file": "fixture.json", "sha256": probe.sha(fixture)}],
        },
    )
    requests = []
    memory = {
        "objective": "task",
        "constraints": [],
        "completed_steps": [],
        "modified_files": [],
        "important_findings": ["src/a.py"],
        "failed_attempts": [],
        "pending_tasks": [],
        "relevant_artifacts": [],
        "loaded_skills": [],
    }

    class Reply:
        def __init__(self, value):
            self.value = value

        def raise_for_status(self):
            pass

        def json(self):
            return self.value

    class Client:
        def __init__(self, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def post(self, url, json, **kwargs):
            requests.append((url, json))
            if url.endswith("/tokenize"):
                return Reply({"count": probe.size(json["messages"]) // 4})
            return Reply(
                {
                    "usage": {"completion_tokens": 17},
                    "choices": [
                        {"finish_reason": "stop", "message": {"content": probe.serialized(memory)}}
                    ],
                }
            )

    monkeypatch.setattr(httpx, "Client", Client)
    report = probe.run_probe(
        tmp_path / "manifest.json", "http://fake/v1", "model", allow_inference=True
    )
    model_requests = [body for url, body in requests if url.endswith("/chat/completions")]
    assert len(model_requests) == 1
    assert "WITHHELD_CHECK" not in probe.serialized(model_requests)
    assert model_requests[0]["chat_template_kwargs"]["enable_thinking"] is False
    assert model_requests[0]["response_format"]["json_schema"]["strict"] is True
    assert report["output_budget"]["spent"] == 17
    assert report["output_budget"]["pending"] == 0
    assert len(report["rows"]) == 2
    assert all(
        row["summary_completion_tokens_shared_between_windows"] == 17 for row in report["rows"]
    )
    assert all(row["compaction_applied"] for row in report["rows"])


def test_global_deadline_keeps_completed_rows_and_marks_remaining_snapshots(tmp_path, monkeypatch):
    import httpx

    descriptors = []
    for name in ("first", "second", "third"):
        fixture = {
            "task_id": name,
            "tools": [],
            "facts": [],
            "messages": [
                {"role": "system", "content": "stable"},
                {"role": "user", "content": name},
            ],
        }
        probe.save(tmp_path / f"{name}.json", fixture)
        descriptors.append({"task_id": name, "file": f"{name}.json", "sha256": probe.sha(fixture)})
    probe.save(tmp_path / "manifest.json", {"windows": [32768, 65536], "snapshots": descriptors})
    now = [100.0]
    observed_timeouts = []
    monkeypatch.setattr(probe.time, "monotonic", lambda: now[0])

    class Reply:
        def raise_for_status(self):
            pass

        def json(self):
            return {"count": 50}

    class Client:
        def __init__(self, **kwargs):
            assert kwargs["timeout"] == 5

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def post(self, url, json, **kwargs):
            assert url.endswith("/tokenize")
            observed_timeouts.append(kwargs["timeout"])
            if len(observed_timeouts) == 1:
                now[0] += 1
                return Reply()
            now[0] += kwargs["timeout"]
            raise httpx.ReadTimeout("deadline exhausted during tokenizer request")

    monkeypatch.setattr(httpx, "Client", Client)
    report = probe.run_probe(
        tmp_path / "manifest.json",
        "http://fake/v1",
        "model",
        allow_inference=True,
        timeout_seconds=5,
    )
    assert report["status"] == "partial"
    assert report["wall_seconds"] == 5
    assert len(report["rows"]) == 2
    assert all(row["task_id"] == "first" for row in report["rows"])
    assert [item["status"] for item in report["snapshots"]] == [
        "completed",
        "deadline_exceeded",
        "skipped",
    ]
    assert observed_timeouts == [5, 4]
    assert report == json.loads((tmp_path / "memory-live.json").read_text())


def test_nonpositive_deadline_rejected_before_reading_manifest(tmp_path):
    with pytest.raises(ValueError, match="positive"):
        probe.run_probe(
            tmp_path / "missing.json",
            "http://fake/v1",
            "model",
            allow_inference=True,
            timeout_seconds=0,
        )


def test_fast_fifo_matches_sequential_fifo_with_fewer_tokenizer_calls():
    messages = [{"role": "system"}, {"role": "user"}]
    for index in range(80):
        messages.extend(
            [
                {"role": "assistant", "tool_calls": [{"id": str(index)}]},
                {"role": "tool", "tool_call_id": str(index), "content": "x" * 100},
            ]
        )
    calls = []

    def counter(context):
        calls.append(len(context))
        return len(context) * 100

    sequential = probe.fifo_context(messages, counter, 1000)
    sequential_calls = len(calls)
    calls.clear()
    accelerated = probe.fifo_context(messages, counter, 1000, fast=True)
    assert accelerated == sequential
    assert len(calls) < 12
    assert len(calls) < sequential_calls / 4

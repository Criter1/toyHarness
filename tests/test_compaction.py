import json
from copy import deepcopy
from threading import Event

import pytest
from pydantic import ValidationError

from loola_agent.config import CompactionConfig
from loola_agent.features.compaction import AgentMemory, AsyncCompactor


def memory(**updates):
    state = {
        "objective": "Fix bug",
        "constraints": [],
        "completed_steps": [],
        "modified_files": [],
        "important_findings": [],
        "failed_attempts": [],
        "pending_tasks": ["Run tests"],
        "relevant_artifacts": [],
        "loaded_skills": [],
    }
    state.update(updates)
    return state


def history(turns=5):
    messages = [{"role": "system", "content": "stable"}, {"role": "user", "content": "Fix bug"}]
    for index in range(turns):
        messages += [
            {
                "role": "assistant",
                "content": "inspect",
                "tool_calls": [
                    {
                        "id": str(index),
                        "type": "function",
                        "function": {"name": "bash", "arguments": "{}"},
                    }
                ],
            },
            {"role": "tool", "tool_call_id": str(index), "content": "x" * 3000},
        ]
    return messages


def config(**updates):
    return CompactionConfig(recent_turns=2, retries=1, **updates)


def run(compactor, messages, **kwargs):
    return compactor.maintain(messages, token_count=950, context_budget=1000, **kwargs)


def test_async_tail_is_retained_and_registry_is_authoritative():
    started, release = Event(), Event()
    calls = []

    def summarize(messages, schema, max_output_tokens, purpose):
        calls.append((messages, schema, max_output_tokens, purpose))
        started.set()
        assert release.wait(5)
        return json.dumps(memory(loaded_skills=["hallucinated"], modified_files=["wrong"]))

    events = []
    messages = history()
    pinned = deepcopy(messages[:2])
    with AsyncCompactor(
        config(), summarize, emit=events.append, count_tokens=lambda m: len(str(m))
    ) as c:
        assert not c.maintain(messages, token_count=800, context_budget=1000)
        assert started.wait(2)
        tail = history(1)[2:]
        tail[0]["tool_calls"][0]["id"] = "new"
        tail[1]["tool_call_id"] = "new"
        retained = deepcopy(messages[-4:] + tail)
        messages.extend(tail)
        release.set()
        assert run(
            c, messages, loaded_skills=["tests@1"], loaded_tools=["read"], modified_files=["fix.py"]
        )
        assert messages[:2] == pinned
        assert messages[3:] == retained
        assert c.memory.loaded_skills == ["tests@1"]
        assert c.memory.loaded_tools == ["read"]
        assert c.memory.modified_files == ["fix.py"]
        assert calls[0][3] == "compaction_model"
        assert any(e["type"] == "compaction_apply" for e in events)


def test_stale_snapshot_rejected_without_changing_new_context():
    release = Event()

    def summarize(*args, **kwargs):
        assert release.wait(5)
        return json.dumps(memory())

    with AsyncCompactor(config(), summarize) as c:
        messages = history()
        c.maintain(messages, token_count=800, context_budget=1000)
        messages[3]["content"] = "changed externally"
        expected = deepcopy(messages)
        release.set()
        assert not run(c, messages)
        assert messages == expected


def test_invalid_summary_retries_then_preserves_context():
    calls, events = [], []

    def summarize(*args, **kwargs):
        calls.append(args)
        return '{"objective": 42}'

    messages = history()
    expected = deepcopy(messages)
    with AsyncCompactor(config(), summarize, emit=events.append) as c:
        assert not run(c, messages)
        assert len(calls) == 2
        assert "failed validation" in calls[1][0][-1]["content"]
        assert messages == expected
        assert c.memory is None


def test_hard_threshold_wait_timeout_and_later_apply():
    release = Event()

    def summarize(*args, **kwargs):
        assert release.wait(5)
        return json.dumps(memory())

    events = []
    messages = history()
    with AsyncCompactor(config(), summarize, emit=events.append) as c:
        assert not run(c, messages, wait_timeout=0.001)
        assert len(messages) == 12
        release.set()
        assert run(c, messages)
        assert "compaction_wait" in [e["type"] for e in events]
        assert "compaction_wait_timeout" in [e["type"] for e in events]


def test_incomplete_multi_tool_turn_never_compacted():
    messages = history()
    messages[-2]["tool_calls"].append({"id": "missing", "function": {"name": "bash"}})
    with AsyncCompactor(config(), lambda *a, **k: pytest.fail("must not summarize")) as c:
        assert not run(c, messages)


def test_all_tools_from_one_turn_retained_together():
    messages = history()
    messages[-4]["tool_calls"].append({"id": "extra", "function": {"name": "bash"}})
    messages.insert(-2, {"role": "tool", "tool_call_id": "extra", "content": "result"})
    retained = deepcopy(messages[-5:])
    with AsyncCompactor(config(), lambda *a, **k: json.dumps(memory())) as c:
        assert run(c, messages)
        assert messages[3:] == retained


def test_finish_reason_length_rejected_even_with_valid_json():
    response = {
        "choices": [{"finish_reason": "length", "message": {"content": json.dumps(memory())}}]
    }
    messages = history()
    with AsyncCompactor(config(), lambda *a, **k: response) as c:
        assert not run(c, messages)
        assert len(messages) == 12


def test_checkpoint_and_previous_memory_in_next_summary():
    captured = []

    def summarize(messages, *a, **k):
        captured.append(messages)
        return json.dumps(memory(important_findings=["preserve me"]))

    with AsyncCompactor(config(), summarize) as c:
        messages = history()
        assert run(c, messages)
        saved = c.checkpoint()
    with AsyncCompactor(config(), summarize) as c:
        c.restore(saved)
        messages.extend(history()[2:])
        assert run(c, messages)
        payload = json.loads(captured[-1][1]["content"])
        assert payload["previous_memory"]["important_findings"] == ["preserve me"]
        assert c.epoch == 2


def test_schema_rejects_extra_wrong_type_and_unbounded_values():
    for update in (
        {"invented": True},
        {"completed_steps": "done"},
        {"objective": "x" * 4001},
        {"loaded_skills": ["x"] * 81},
    ):
        with pytest.raises(ValidationError):
            AgentMemory.model_validate(memory(**update))


def test_summary_must_reduce_context():
    messages = history()
    with AsyncCompactor(
        config(), lambda *a, **k: json.dumps(memory()), count_tokens=lambda m: 100
    ) as c:
        assert not run(c, messages)
        assert len(messages) == 12


def test_failed_later_compaction_preserves_prior_memory_and_all_new_evidence():
    invalid = False

    def summarize(*args, **kwargs):
        if invalid:
            return "malformed"
        return json.dumps(memory(important_findings=["test reproduced error at file.py:12"]))

    with AsyncCompactor(config(), summarize) as c:
        messages = history()
        assert run(c, messages)
        saved_memory = c.checkpoint()
        messages.extend(history()[2:])
        expected = deepcopy(messages)
        invalid = True
        assert not run(c, messages)
        assert messages == expected
        assert c.checkpoint() == saved_memory


def test_fifo_eviction_during_background_summary_rejects_stale_work():
    from loola_agent.features.context import drop_oldest_turn

    release = Event()

    def summarize(*args, **kwargs):
        assert release.wait(5)
        return json.dumps(memory())

    with AsyncCompactor(config(), summarize) as c:
        messages = history()
        c.maintain(messages, token_count=800, context_budget=1000)
        drop_oldest_turn(messages)
        messages.extend(history(1)[2:])
        expected = deepcopy(messages)
        release.set()
        assert not run(c, messages)
        assert messages == expected
        assert c.memory is None


def test_null_tool_calls_length_response_and_recovery_notice_are_complete_turn():
    messages = history()
    messages += [
        {"role": "assistant", "content": None, "tool_calls": None},
        {"role": "user", "content": "Previous response hit output limit; continue concisely."},
    ]
    retained = deepcopy(messages[-4:])
    with AsyncCompactor(config(), lambda *args, **kwargs: json.dumps(memory())) as c:
        assert run(c, messages)
        assert messages[3:] == retained

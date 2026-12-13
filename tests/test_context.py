import pytest

from loola_agent.config import ExperimentConfig, ModelConfig
from loola_agent.features.context import drop_oldest_turn, fit_context
from loola_agent.models.client import ContextLimit


def test_drop_is_atomic_for_multi_tool_turn():
    messages = [
        {"role": "system", "content": "stable"},
        {"role": "user", "content": "task"},
        {"role": "assistant", "tool_calls": [{"id": "a"}, {"id": "b"}]},
        {"role": "tool", "tool_call_id": "a"},
        {"role": "tool", "tool_call_id": "b"},
        {"role": "assistant", "content": "recent"},
        {"role": "tool", "tool_call_id": "c"},
    ]
    removed = drop_oldest_turn(messages)
    assert len(removed) == 3
    assert [m["role"] for m in messages] == ["system", "user", "assistant", "tool"]
    assert messages[2]["content"] == "recent"
    assert messages[0]["content"] == "stable"
    assert messages[1]["content"] == "task"


def test_fifo_fits_reserved_output_budget():
    messages = [
        {"role": "system"},
        {"role": "user"},
        {"role": "assistant"},
        {"role": "tool"},
        {"role": "assistant"},
        {"role": "tool"},
    ]

    class Client:
        def count_tokens(self, messages, tools, remaining):
            return len(messages) * 100

    config = ExperimentConfig(model=ModelConfig(context_window=1000, max_output_tokens=300))
    events = []
    count = fit_context(messages, config, Client(), [], events.append, 10)
    assert count == 400
    assert events[0]["tokens_removed"] == 200
    assert events[0]["turns"] == 1
    assert len(messages) == 4


def test_original_task_is_never_dropped():
    with pytest.raises(ContextLimit):
        drop_oldest_turn([{"role": "system"}, {"role": "user"}])

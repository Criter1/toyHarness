from copy import deepcopy

from loola_agent.features.compaction import MEMORY_PREFIX
from loola_agent.features.context import drop_oldest_turn


def test_fifo_preserves_memory_then_evicts_it_only_as_last_resort():
    messages = [
        {"role": "system", "content": "stable"},
        {"role": "user", "content": "task"},
        {"role": "user", "content": MEMORY_PREFIX + "{}"},
        {"role": "assistant", "tool_calls": [{"id": "a"}, {"id": "b"}]},
        {"role": "tool", "tool_call_id": "a"},
        {"role": "tool", "tool_call_id": "b"},
        {"role": "user", "content": "Recover output limit"},
        {"role": "assistant", "content": "recent"},
    ]
    pinned = deepcopy(messages[:3])
    assert len(drop_oldest_turn(messages)) == 4
    assert messages[:3] == pinned
    assert drop_oldest_turn(messages)[0]["content"] == "recent"
    assert messages == pinned
    assert drop_oldest_turn(messages)[0]["content"].startswith(MEMORY_PREFIX)
    assert messages == pinned[:2]


def test_recovery_notice_without_preceding_assistant_is_evictable():
    messages = [
        {"role": "system"},
        {"role": "user"},
        {"role": "user", "content": "budget warning"},
        {"role": "assistant", "content": "recent"},
    ]
    assert drop_oldest_turn(messages) == [{"role": "user", "content": "budget warning"}]
    assert messages[-1]["content"] == "recent"

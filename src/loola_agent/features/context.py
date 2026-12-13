"""Baseline FIFO context management. Never leaves orphaned tool messages."""

from loola_agent.features.compaction import MEMORY_PREFIX
from loola_agent.models.client import ContextLimit


def drop_oldest_turn(messages):
    """Keep system + original user task; remove one whole completed assistant/tool group."""
    if len(messages) <= 2:
        raise ContextLimit("Original task and tool definitions exceed the context budget")
    start = 2
    if messages[2].get("role") == "user" and str(messages[2].get("content", "")).startswith(
        MEMORY_PREFIX
    ):
        start = 3
    if start == len(messages):
        # Memory is expendable only after all conversation turns are gone.
        return [messages.pop(2)]
    if messages[start].get("role") == "tool":
        raise ValueError("Orphaned tool result after pinned context")
    end = start + 1
    while end < len(messages) and messages[end]["role"] != "assistant":
        end += 1
    removed = messages[start:end]
    del messages[start:end]
    return removed


def fit_context(messages, config, client, tools, emit, remaining_seconds):
    budget = config.model.context_window - config.model.max_output_tokens - 256
    before = client.count_tokens(messages, tools, remaining_seconds)
    count = before
    removed_turns = 0
    removed_messages = 0
    while count > budget:
        removed_messages += len(drop_oldest_turn(messages))
        removed_turns += 1
        count = client.count_tokens(messages, tools, remaining_seconds)
    if removed_turns:
        emit(
            {
                "type": "context_drop",
                "turns": removed_turns,
                "messages": removed_messages,
                "tokens_before": before,
                "tokens_after": count,
                "tokens_removed": before - count,
            }
        )
    return count

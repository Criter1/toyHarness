# Asynchronous context compaction

`features.context_compaction` enables the primary asynchronous mode. There is no second async
flag. `AsyncCompactor` snapshots an old completed prefix at the soft input threshold, launches
one background summary, and lets inference/tool execution continue. At the hard threshold it
waits for that job, subject to the caller's deadline. It replaces the prefix only between complete
turns, after checking its SHA-256 digest and epoch. Every message appended since the snapshot
is retained. The latest `recent_turns` complete assistant/tool groups are retained verbatim,
including every result of a multi-tool response. Incomplete or mismatched tool groups are rejected.

The original system and task messages remain unchanged. The wire-level tool schemas are never
modified by this module. A bounded structured memory is inserted immediately after that prefix.
This preserves the original prefix's cache eligibility; replacing old history necessarily
invalidates cache entries after the first changed token. No claim is made that all KV blocks survive.

`AgentMemory` records objective, constraints, completed steps, modified files, findings, failed
attempts, pending tasks, artifacts, loaded skills/tools and verification results. Fields and lists
are bounded and validated by Pydantic. Prior applied memory is supplied alongside the transcript
to every subsequent summary. Exact loaded skill/tool state and changed-file evidence, when passed
by the harness, override the model's corresponding claims. Registry references do not themselves
restore skill bodies: the tool registry must provide reload access after eviction.

Summaries are data, not system instructions. Invalid JSON, schema failures and abnormal finish
reasons receive bounded repair attempts through the same injected model gateway. Failed summaries,
stale snapshots, failed token counting and summaries which do not shrink context leave it intact.
The caller enforces the final hard limit using whole-turn FIFO if summary generation cannot help.
If an exact token counter is absent, only serialized size reduction is checked; token savings are
reported as unknown. A benchmark should always inject its exact tokenizer.

Integration:

```python
compactor = AsyncCompactor(
    config.compaction,
    gateway.summarize,
    emit=trajectory.emit,
    count_tokens=lambda messages: count_exact(messages, stable_tools),
)
# BETWEEN complete turns; token_count includes the current context.
changed = compactor.maintain(
    messages,
    token_count=current_input_tokens,
    context_budget=input_limit_after_reserves,
    loaded_skills=registry.loaded_skill_versions,
    loaded_tools=registry.loaded_tool_names,
    modified_files=observed_changed_files,
    wait_timeout=remaining_deadline,
)
if changed:
    current_input_tokens = count_exact(messages, stable_tools)
```

The injected callback has signature
`summarize(messages, schema, max_output_tokens, purpose="compaction_model")` and returns a raw
OpenAI response dictionary (or JSON string in tests). It must reserve and settle the SAME output
budget as agent inference, including reasoning and repair calls, with thread-safe accounting.
The compactor performs no HTTP or inference itself. The callback is also responsible for model
request/response trajectory records and request timeouts. Token counting happens on the main
thread at application, not concurrently in the summarizer.

`checkpoint()` records validated applied memory and epoch. Save it with the bounded context and
full trajectory. `restore(state)` restores that state on a fresh compactor; pending futures are
not serialized and the next threshold crossing safely reschedules work. `close(wait=True)` owns
executor shutdown and waits for running inference to settle its budget; `wait=False` cannot cancel
an already running model request. Snapshot/start/wait/apply/reject events identify each transition;
apply records before/after exact token counts when a tokenizer was injected.

Unit tests cover concurrent tail preservation, stale snapshots, complete multi-tool boundaries,
invalid summaries and repairs, hard-limit waits, schema bounds, authoritative registry state,
checkpoint reuse and nonshrinking-summary rejection. These tests establish protocol integrity;
summary factual quality still requires the paired long-task benchmark and is not guaranteed by
schema validation.

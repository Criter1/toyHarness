# Trajectory diagnostics

The read-only analyzer reads only model/tool trajectories, task result metadata and
optional selected task IDs. It never reads reference patches, test patches, grader
hints or evaluation test lists. It does not mutate the run.

```sh
python scripts/analyze_trajectories.py RUN_DIRECTORY --summary
python scripts/analyze_trajectories.py RUN_DIRECTORY --subset configs/subset16.json --output diagnostics.json
```

It tolerates an incomplete final JSONL line while a run is active. Malformed complete
records are counted. Reports separate main-agent, compaction and child output usage;
finish reasons; discovery calls/response bytes; errors; repeated identical requests;
checkpoint/compaction events; child completions, collected patches and explicit patch
application attempts. Request transcripts are checked for orphaned/missing tool results.
Exact discovery marginal token cost and causal child quality benefit are not inferred.
Per-task details are retained even when `--summary` hides them from console output.

## Frozen baseline observations

Run `20261213T114250Z-35521b0c`, the fixed 16-task selection in
`configs/subset16.json`: 12 natural-language completions and 4 output-limit stops;
489 model requests, 616 bash calls, 294,335 completion tokens, 10,943,700 input tokens
and 10,064,000 reported cached tokens. Summed model-request time is 7,673.5 seconds;
this is concurrent accumulated request time, **not run wall time**.

All four selected output-limit failures ended at exactly 8,192 completion tokens,
with empty visible content and no tool calls. Their final input contexts ranged from
10,579 to 15,668 tokens, so these failures were output/thinking exhaustion, not the
200K input-window boundary. They were `django__django-11551`,
`django__django-11749`, `django__django-14493` and `sphinx-doc__sphinx-9281`.
Increasing per-response output to 16,384 and handling `finish_reason=length` directly
addresses this observed mechanism; it does not guarantee those tasks become correct.

The selected trajectories contain 39 explicit tool errors: 22 otherwise unclassified
nonzero commands, 7 missing-dependency signals, 3 missing-path signals, 1 syntax error,
5 test-failure signals and 1 invalid tool call. There were 13 repeated exact requests,
none matching a previously classified failed request. Repetition alone is not a bug:
reading the same file or rerunning validation can be legitimate.

A separate verification concern is pipeline exit status. There were 129 test-command
pipelines without explicit `pipefail`. The analyzer found 48 zero-exit responses with
failure-like output text; these are inspection candidates, not 48 proven failed tests
(some commands intentionally demonstrate pre-existing failures). The four selected
unresolved-but-finished trajectories all used test output piped to `tail`/`grep`, and
all ended with confident completion language. Existing-test output and a final answer
are therefore not equivalent to official resolution. No gold patch was examined to
explain the unresolved cases.

## Changes prompted by diagnosis and smoke tests

`pipefail` is an independent feature flag, off by default. When enabled, legacy bash,
bounded bash and vendored pi bash prepend `set -o pipefail`; child containers inherit
it. This preserves failed-test pipeline exit codes, allowing error feedback and
transaction rollback to observe failure. The vendored tool runtime/catalog was not
modified. A shell control test confirms `false | tail -1` exits zero normally and
nonzero with the flag; transport tests verify both dispatch paths and argument copying.

An actual inference smoke exposed an aliasing bug: draining `pending_calls` also
emptied the assistant message's `tool_calls`. Pending queues now deep-copy model and
restored calls. The regression asserts that the next request still contains both
original tool calls and both corresponding results; it compares against an independent
snapshot, avoiding an equally mutated expected list. The frozen baseline used a
separate loop and is unaffected by this new-loop smoke bug.

Full-filesystem rollback removes artifacts created by the failed command, including
its `/tmp` full-output artifact. The bounded error/output remains in the trajectory,
but the returned artifact path can cease to exist after rollback. This limitation is
explicit; durable failed-output artifact extraction is not yet implemented. Successful
command artifacts survive subsequent successful snapshots.

## Optional tool compatibility (prepared locally, not enabled in the active run)

`tool_compatibility=false` preserves existing wire-name and argument validation.
With the flag enabled, case-only aliases are accepted **only for names already
exposed in the fixed wire schemas**. Direct `Grep`, `Glob` and other lazy tools are
not exposed by this normalization, including after loading: the model must still
use `load_tool` then `invoke_tool`. Unknown-tool feedback lists the exact available
wire names and this loading rule, within a fixed length bound.

For exposed read/edit/write operations, `file_path` can become `path`; unequal
simultaneous values are rejected. Read `offset`/`limit` strings convert only when
positive canonical decimal integers of at most 15 digits, preserving exact numeric
representation. Whitespace, signs, decimal points, zero and leading zeroes are not
coerced. No general coercion, guessed tool synonym or guessed edit structure exists.
All normalized arguments pass the same JSON Schema validation before execution.
Invalid-argument feedback includes field path, expected required names/types and
bounded schema information. The mutation check performs the same normalization and
validation so a valid `Write`/`Edit`/`Bash` is checkpointed, while an invalid call is
never executed. Input argument dictionaries remain unchanged.

Accepted transformations emit `tool_normalization` with canonical name and changed
field/type names; path conflicts emit `tool_normalization_rejected`. These events
allow measured alias frequency and intervention cost to be separated from genuine
model actions. The active run remains frozen without this flag; any evaluation of
compatibility requires a new run/version and explicit configuration.

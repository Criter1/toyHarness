# Harness design

## Modules and next steps

`agent/`: orchestration, full transcript, budgets and explicit finish/limit/error status.
`models/`: OpenAI-compatible requests, timeouts, retry policy and server token usage.
`sandbox/`: one isolated container per task, workspace lifecycle and bash execution.
`features/`: independent dynamic loading and compaction policies.
`skills/catalog/`: versioned skill text and schemas loaded only on demand.
`evaluation/`: dataset projection, predictions in SWE-bench format, official grader adapter.

The CLI prepares runs/images and executes up to 16 parallel task agents; see baseline.md.
Dynamic loading, asynchronous compaction, pi tools, skills, recovery, checkpoints and child agents
are implemented behind typed flags. The frozen baseline remains the original bash-only profile.
FIFO whole-turn eviction is enabled by the user's baseline requirement.

## Prefix caching

Keep the system prompt and wire-level tool schemas byte/token-stable. Use a small permanent
set (search_tools, load_tool, invoke_tool, search_skills, load_skill). Return selected skill instructions and
schemas in appended tool responses; `invoke_tool` validates against the loaded schema.
Do not mutate the top-level `tools` list every turn. Discovery should search a registry rather
than include every full description in the prompt. Version and cache each loaded skill.

For the static comparison, expose the same skill contents/operations up front through the same
dispatcher, so capability stays equal. Also report the unmodified bash-only baseline separately:
a one-tool agent alone cannot demonstrate savings from lazy-loading dozens of descriptions.

Keep the full transcript as an artifact; construct a bounded model context separately.
Compact only near a configurable threshold, reserving room for output and tool responses.
Keep the stable prefix and original task, replace a completed old conversation segment with a
structured checkpoint, then preserve recent complete assistant/tool exchanges verbatim.
Checkpoint: objective, constraints, files changed, evidence/tests, errors, next steps and loaded
skill references. Preserve unfinished tool calls and their matching results as indivisible units.
Pin important facts and reload any skill needed after its description falls outside the window.

Compaction necessarily invalidates KV entries after the first changed token. It cannot retain
all old cache entries while replacing old text. Preserve the immutable prefix, compact in large
infrequent segments, and append within each epoch. Measure cached input tokens and prefill/TTFT;
a stable serialized prefix alone does not guarantee hits on every serving backend. Hybrid
attention models also require validating the engine's actual prefix-cache support.

## Error routing

| Error | Owner/action |
| --- | --- |
| Invalid tool JSON, missing argument, unknown tool, unloaded tool | Harness validates; send concise structured correction to model |
| File not found, patch mismatch, syntax/build/test failure | Return exit code and relevant output so model can revise its action |
| Command timeout/output limit | Harness kills process group or stores bounded output; tell model about timeout/truncation and artifact |
| HTTP 429, transient 5xx/connectivity | Bounded backoff honoring Retry-After; do not spend model turns repeating an infrastructure error |
| Invalid credentials/config, unavailable container daemon | Fail the run with infrastructure status; do not ask model to fix secrets or the host |
| Policy/path denial | Enforce in harness; return a safe actionable denial, never bypass |
| Interrupted mutating command | Do not retry blindly; inspect state before any retry |
| Internal unexpected exception | Preserve diagnostic in run logs, stop/mark infrastructure error; avoid broad exception-as-tool-text masking |

An LLM request retry is different from replaying a tool call. Tool-call IDs and execution receipts
must prevent accidental duplicate execution after network interruptions.

## Experimental protocol

Required 2×2 ablation: baseline; dynamic loading only; compaction only; both. Output truncation is implemented and should be held constant across the paired profiles.
Repository-map/self-verification remain unimplemented and enabling either fails explicitly.
Use identical model/revision, prompts, task IDs, sampling, tool capabilities, limits and containers.
Fix and persist a seeded subset for iteration; use held-out tasks/full 500 for final reporting.
Use repeated paired runs for stochastic variation, not a single lucky trajectory.

Add a controlled long workflow which actually crosses the context threshold and requires several
skills; SWE-bench alone may not exercise either mechanism. Compare at the same context budget.
A baseline overflow drops oldest complete turns, preserving system/task; log dropped turns/tokens.
Only an original task that cannot fit by itself is irreducibly oversized.

Track grader-resolved rate, per-task status, prompt/completion/cached tokens, compaction-call tokens,
wall time, TTFT, steps, tool errors, cache-hit ratio and peak context. Report infrastructure failures
separately as well as the overall denominator. Use server usage rather than character estimates;
if cached-token data is unavailable, report it as unknown, not zero.

## Issues already visible in the supplied baseline

- Multiple tool calls from one response are recorded as repeated assistant messages. Record the
  original assistant message once, then all tool responses with matching IDs.
- Tool JSON parsing is outside error handling; malformed arguments crash the loop.
- HTTP request has no timeout/retry policy; there is no usage accounting or durable trajectory.
- Shell executes directly on the host; subprocess timeout may leave descendant processes alive.
- No context budget, output bound, run manifest or reproducible evaluation.
- A natural-language final answer is not evidence that the task passes its tests.

## Implementation references

See compaction.md, tools-and-skills.md, pi-tools.md, resilience.md and subagents.md for
implemented contracts and limitations. scripts/prepare_ablations.py derives the output budget
only after all baseline results exist, records the measured maximum, and writes paired improved
profiles with the latest user override: 200,000 total output tokens and 16,384 per response. The fixed original
baseline differs in capability/recovery and is not the sole control for lazy loading.

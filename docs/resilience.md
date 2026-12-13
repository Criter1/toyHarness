# Runtime resilience and accounting

Behavior is selected through typed flags in the recorded run configuration. Legacy
`max_steps` remains for reproducing the original baseline. With `token_budget=true`,
completion tokens replace the turn cap; `budget.output_tokens` must be set explicitly
The measured baseline maximum was 86,481 (twice: 172,962); the user subsequently
set the output budget to 200,000. Input and cached tokens do not
consume it. OpenAI `completion_tokens` already includes reasoning; reasoning details
are not added a second time. Foreground, asynchronous compaction and child requests
reserve from one locked budget before inference. The final-answer allowance is kept
aside. Missing usage and uncertain failed requests are conservatively charged, never
silently counted as free generation.

`recover_output_limit` continues a truncated response with a bounded correction,
including complete tool calls that were present before truncation. Incomplete tool
JSON is returned for correction. Nonempty `stop` without calls is a final answer;
refusal/content filtering stops without bypass. Unknown protocol results and empty
answers get bounded correction. A final answer is not a claim that SWE-bench passed.
At the budget boundary, tools and thinking are disabled for the reserved final answer.
Model output limits, deadline, infrastructure failure and budget exhaustion remain
explicit statuses if no useful final answer can be obtained.

Malformed tool arguments, missing files, mismatched edits and failing tests belong
in structured tool responses. Transient HTTP 429/5xx/transport failures use bounded
client backoff; context rejection triggers whole-turn FIFO eviction. Credentials,
container-daemon failures, malformed runtime transport and unexpected implementation
exceptions fail as infrastructure errors with a traceback. They are not disguised
as repository problems for the model to solve.

## Isolation, output and transactions

Every task and child uses an independent Docker container with network disabled,
all capabilities dropped, no host mounts/socket/GPU and memory/process limits.
`tool_output_truncation` redirects bash output to a container artifact, reading at
most the configured byte/line cap into the host and context. The response names the
artifact when truncated. The actual vendored pi runtime runs only inside the task
container. Timeout wrappers terminate command process groups; uncertain outer
transport failures are not blindly retried.

`checkpointing` snapshots the whole container writable filesystem before mutating
operations. A durable intent precedes dispatch; failed commands restore the snapshot
by destroying/recreating the container, so descendants cannot keep modifying it.
Successful prior changes survive. Runtime state includes conversation, pending calls,
receipts, registry versions, budget, compaction memory and child states. A receipt
prevents a repeated call ID from executing twice. A restart restores the last saved
filesystem, rolls back unacknowledged work and resumes the pending call/receipt, rather
than replaying the entire trajectory. Unknown in-flight model reservations are
charged at their full allowance after restart.

Filesystem snapshots do not preserve process state. External effects are excluded
by the no-network/no-host-mount sandbox. Docker commits add latency and disk usage;
one current snapshot is retained per active task, and completed snapshots should be
cleaned after results are durably saved. A daemon/host crash during snapshot creation
can leave an orphan image requiring operator cleanup. Process-only background work
is intentionally not resumed. Checkpoint recovery currently requires the same Docker
daemon and image store; this is not cross-machine disaster recovery.

## Trajectories and evidence

The runner serializes and fsyncs JSONL events under a lock, including actual request
payloads, responses, finish reasons, server usage, timings, retries, tool receipts,
budget changes, compaction and checkpoint transitions. This is operational model
output, not the development assistant's private reasoning. Failed attempts retain
tracebacks and partial patches. Interrupted checkpoint-enabled tasks resume their
existing attempt and append to its trajectory. Completed results remain immutable
under ordinary runner resume. Real inference and Docker integration validation are
separate from fake-client contract tests; unit tests do not establish benchmark quality.

## Final-answer recovery and crash boundaries

Repeated truncation/protocol recovery now makes one final attempt with tools and
thinking disabled before reporting a terminal limit. The last min(30 seconds, 10%
of task timeout) is reserved for finalization: additional commands are declined,
and compaction/token counting is skipped to leave time for the answer request.
Every normal terminal path writes `final_answer`; when inference is unavailable,
its deterministic fallback states the actual status and recorded tool/error counts.
Fallback does not change a timeout/infrastructure failure into `finished`, and never
claims grading success. Result JSON distinguishes fallback and forced finalization.

A transaction's receipt and post-command filesystem image are published in the same
atomic checkpoint write. Asynchronous budget updates cannot publish a receipt against
the preceding filesystem snapshot. Budget writes obtain the current shared accounting
under the checkpoint lock, so an older waiting background callback cannot overwrite
newer usage. Regression tests inject budget updates at this publication boundary.

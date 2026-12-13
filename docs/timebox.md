# Deadline experiment plan

User approved an approximately80-minute plan on2026-12-13 around12:39UTC (target13:59UTC).
Run full16 first, then inspect logs and perform mechanism probes; reserve final10minutes for report.
A short real-model smoke precedes the run. No parallel inference probes during the measured run,
so global serving counters remain attributable to that run.

The fixed subset is configs/subset16.json:8 resolved finals,4 unresolved finals,4 output-limit cases.
The full profile is configs/measured/subagents.toml:200000 output tokens per task shared by all
agents and compaction;16384 per model response;200000 context;16 tasks;at most2 children per task.
The original subset result is8/16 by construction. This is diagnostic, not a population estimate.

The comparison measures the whole updated harness. It cannot isolate feature causality: tools,
recovery, budgets and server scheduler capacity differ from the frozen baseline. Memory probes
use identical saved contexts and factual checks against FIFO. Checkpoint guarantees use deliberate
side effects/failures, not a separate SWE-bench run. Discovery overhead is measured from traces.
Latest user instruction prohibits further restarts. Final run20261213T131745Z-324900ba remains
frozen; later `/goal` code is tested locally and excluded from its measured behavior. No targeted
task reruns are planned. Memory probes begin only after generation and its server counters are saved.

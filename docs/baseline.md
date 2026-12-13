# Bash + FIFO baseline

Implemented: 16 independent task workers, one task-specific official Docker image/container each,
OpenAI-compatible client, sequential tool loop within a task, per-task checkpoints and trajectories,
SWE-bench patch export, official grading, transport retry and time/resource budgets.

`features.drop_old_turns=true` is the user-selected baseline policy. Before a model call the server's
`/tokenize` counts the rendered chat including tool definitions and preserved reasoning. Reserve
max_output_tokens + 256 tokens. Remove oldest complete assistant/tool groups until the remaining
context fits. Keep the system prompt and original problem. A server context error also triggers
whole-turn removal and retry. Log events, discarded turns and token counts; no summarization occurs.
An original task that alone exceeds the window cannot be shortened by this policy.

Dynamic loading, smart compaction, output truncation, repository maps and self-verification are
not implemented and enabling them fails explicitly. The 2 MB tool-output limit is a fixed resource
budget: exceeding it stops that task rather than silently presenting a truncated success output.

## Reproduce on Oscar

```sh
cd /home/benchmark/loola-agent
uv sync --locked --extra eval
.venv/bin/loola prepare --config configs/oscar-baseline.toml --limit 32
.venv/bin/loola images --run-dir runs/RUN_ID
.venv/bin/python scripts/run_pipeline.py runs/RUN_ID
```

Resume generation with the same `run` command/run directory. Completed task checkpoints are skipped;
partially executed tasks start in a fresh container. A run lock prevents two local coordinators
executing the same plan. Code hashes prevent accidentally mixing implementations in a resumed run.
A changed experiment or patch set must use a new grading run ID (official grader caches by run ID).

Task containers have no host/data mounts, no Docker socket, no network and no GPU access. Only issue
text enters the model prompt; reference patches/test lists stay in the host-only grading dataset.
Each container uses2 CPUs and4GB RAM; runtime limit30min/task,100 model turns,120s/command.
Images contain a SWE-bench setup commit after base_commit; verify ancestry and allow at most one
setup commit. Extract patches against that initial image commit, excluding installation/mode noise.

## Measurements

`generation-summary.json`: task status counts, wall time, token totals and output tokens/wall second.
`tasks/INSTANCE/result.json`: per-task time, model/tool calls/errors, FIFO events, image ID.
`tasks/INSTANCE/attempt-*/trajectory.jsonl`: model usage/latency/per-request server metrics and tools.
`predictions.jsonl`: official SWE-bench format. `grading_dataset.jsonl`: pinned selected rows for grader.
`metrics-before/after-*.txt`: server Prometheus counters, excluding earlier serving probes.
`summary.json`: official resolved results merged with generation metrics.
`timing.json`: generation, grading and complete pipeline durations; excludes image/model downloads.

No generation status is labeled resolved until official tests report success. Missing grader reports
and infrastructure errors are listed separately. The32 fixed-seed tasks are an exploratory sample,
not the full500-task Verified leaderboard score. Seed fixes selection/sampling requests; parallel
GPU execution is not guaranteed bitwise deterministic.

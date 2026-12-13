# Loola coding-agent experiments

Python 3.12 + uv. A parallel coding-agent harness with isolated task containers, official
SWE-bench grading, asynchronous structured compaction, lazy pi tools and versioned skills.
Output-token budgets, recovery, checkpoints and up to two isolated child agents are feature flagged.

**Measured diagnostic result:** 11/16 resolved vs 8/16 for the original harness on the same
outcome-balanced subset; output tokens increased from 294,335 to 527,381. Final pipeline:30m48s.
This is a bundled comparison, not a full SWE-bench score or individual feature attribution.
The later goal/environment fixes are not included in that measured run.
[Results and limitations](docs/results.md) · [Assignment answers](docs/assignment-answer.md) ·
[Per-task comparison](docs/comparison.md)

```sh
uv sync --locked --extra eval
uv run python scripts/download_swe_bench.py
uv run loola prepare --config configs/oscar-baseline.toml --limit 32
uv run loola images --run-dir runs/RUN_ID
uv run python scripts/run_pipeline.py runs/RUN_ID
```

Run these benchmark commands on the Docker/GPU host. The Oscar config uses local port18000 and
`sudo -n docker`. The pipeline runs up to16 agent tasks concurrently, then grades up to16 patches.
SWE-bench Verified is downloaded locally:500 test instances with revision and hashes recorded.
Only issue/repository metadata is exposed to the agent; full grading records stay on the host.

```text
configs/                 baseline, Oscar profile, paired feature variants
src/loola_agent/
  config.py              validated settings and explicit flags
  cli.py                 config / prepare / /goal / images / run
  agent/                 main/child loops, shared output budget, trajectories
  models/                model requests, usage, retries, exact token counting
  sandbox/               isolated Docker command executor
  features/              FIFO fallback and asynchronous structured compaction
  tools/                 stable meta-tools and versioned skill/tool registry
  evaluation/            dataset, parallel runner, checkpoints, prediction export
skills/catalog/          versioned coding-workflow manifests
deploy/oscar/            pinned model-serving launch and validation probes
scripts/                 download, official grading, quality/performance reports
reference/               original user-supplied harness
tests/                   parallelism, resume, tool protocol, context, answer isolation
docs/                    design, model choice, session log, measured reports
data/                    ignored dataset and provenance manifest
runs/                    ignored per-run trajectories, patches and metrics
```

Experimental flags default off; `drop_old_turns=true` is the user-selected baseline fallback.
It drops entire old assistant/tool exchanges, retaining the system prompt and original task.
Unimplemented experimental features are rejected during execution, not silently ignored.

[Baseline/run instructions](docs/baseline.md) · [Design](docs/design.md) ·
[Model research](docs/models.md) · [Assignment](docs/task.md)

For new pi-enabled profiles, prepare the pinned Linux runtime before running tasks:

```sh
uv run python scripts/build_pi_runtime.py
uv run python scripts/prepare_ablations.py runs/BASELINE_RUN_ID
uv run python scripts/select_balanced_subset.py runs/BASELINE_RUN_ID
uv run loola prepare --config configs/measured/combined.toml --instance-ids-file configs/subset16.json
uv run pytest -q
```

`prepare_ablations.py` refuses incomplete baseline usage and sets the shared output budget to
200,000 output tokens per the latest user instruction, retaining 2 × the measured maximum as
provenance (including reasoning). It writes paired
reliable/dynamic/compaction/combined profiles plus a separate subagent profile. Generated Oscar
profiles use `/home/benchmark/loola-pi-tools-runtime`; change that explicit runtime path for another host.
The runner has a hard limit of 16 simultaneous benchmark tasks; serving sequence capacity is separate.

[Compaction](docs/compaction.md) · [Tools and skills](docs/tools-and-skills.md) ·
[Pi provenance](docs/pi-tools.md) · [Recovery](docs/resilience.md) · [Subagents](docs/subagents.md) ·
[Persistent goals](docs/goal-mode.md)

`loola /goal --config configs/measured/combined.toml --instance-ids-file configs/subset16.json`
prepares a new experiment with bounded goal continuation. It shares the original task budget and
deadline, persists objective/evidence in checkpoints, and detects premature planning-only finals.
This later feature is not enabled in the frozen final benchmark and has no measured quality claim.

## Privacy of published evidence

Personal filesystem paths, infrastructure addresses, and commit email addresses
were anonymized before submission. `192.0.2.10` and `/home/benchmark` are example
values; configure your own host and runtime paths. Benchmark measurements were
not changed. Historical artifact hashes describe the original experiment files,
not the anonymized copies published here.

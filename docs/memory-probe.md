# Controlled memory-retention probe

The probe uses three frozen baseline pre-request snapshots with the largest recorded inputs:

| Task | Recorded input tokens | Frozen observation checks |
| --- | ---: | ---: |
| sympy__sympy-14248 | 123,376 | 7 |
| sphinx-doc__sphinx-7440 | 105,317 | 6 |
| astropy__astropy-14096 | 104,737 | 6 |

Sources are exclusively `initial_messages`, `model`, `tool` and `context_drop` events from
`runs/20261213T114250Z-35521b0c/tasks/*/attempt-*/trajectory.jsonl`. The original baseline loop
appended raw assistant messages and JSON-serialized tool results; replay follows that exact
format. The selected snapshot is immediately before its peak-input model request, never after
its final answer. Fixture and source hashes identify the frozen inputs. No grading dataset,
reference patch, test patch, grader report or generated solution patch is read by this script.

Checks contain literal observed source paths, historical failing commands and exception text,
with tool-call ID, source message index and trajectory line provenance. For example, Astropy
observed `TypeError: unhashable type: 'custom_coord'`; SymPy observed the failed `pretty_str`
import. Failures are historical: the probe does not claim they were still unresolved at the
snapshot. Facts are selected deterministically from the old segment eligible for compaction;
this intentionally stresses memory loss and is not a random sample of all task facts.

`memory-manifest.json` and the three `memory-<task>.json` fixtures are prepared before inference.
The fact checklist is never supplied to the summarizer. It receives only the ordinary transcript
through the actual `AsyncCompactor`. Both 32,768 and 65,536 token windows use identical frozen
inputs, original pinned task/system messages, six recent complete turns, and the same generated
summary. Output/headroom reserve is 4,096 + 256 tokens. Both variants use whole-turn FIFO to fit
the remaining input budget; the compaction variant does so after applying its structured memory.
The report separately records fallback turns, rejected summaries and exact final input sizes.

## Offline result, completed without inference

Offline preparation uses serialized UTF-8 byte sizes calibrated against each snapshot's recorded
prompt-token count. This is explicitly an **estimate**, not a serving tokenizer count. Resulting
byte sizes and literal-check results are exact for the generated offline FIFO contexts:

| Task | 32K FIFO checks retained | 64K FIFO checks retained |
| --- | ---: | ---: |
| sympy__sympy-14248 | 4/7 | 6/7 |
| sphinx-doc__sphinx-7440 | 1/6 | 3/6 |
| astropy__astropy-14096 | 3/6 | 4/6 |
| Total | 8/19 | 13/19 |

These are **literal availability** checks. A matching path or command elsewhere in retained
context counts as available; the metric does not prove preserved causal meaning, correct failure
attribution, successful code repair or overall summary quality. Conversely, a correct paraphrase
may fail an exact-string check. Inspect structured memory and evidence alongside these scores.
At offline preparation time no model inference had run; completed live results are recorded below.

```sh
uv run python scripts/memory_probe.py prepare
uv run pytest tests/test_memory_probe.py -q
```

## Live phase, only after the main profiling window

Inference is gated by an explicit flag. Do not run it concurrently with the main benchmark;
shared serving load would contaminate throughput, latency and cache measurements.

```sh
uv run python scripts/memory_probe.py run \
  --manifest docs/evidence/memory-manifest.json \
  --endpoint http://localhost:18000/v1 \
  --model Qwen/Qwen3.8-27B-FP8 \
  --allow-inference
```

Use the actual served model name and the same pinned serving revision as the main run.
Authentication comes from `LLM_API_KEY` if needed. The probe uses server `/tokenize` for exact
counts and captures raw summary responses/usage, summary latency, total wall time, compaction
events, final compacted context, retained checks, token reductions and fallback counts. Summary
settings match the harness: strict JSON schema, thinking disabled for memory generation,
temperature 1.0, top-p 0.95, top-k 20, seed 42, at most 4,096 output tokens per attempt and two
repair retries. Every summary request settles a shared bounded output budget; uncertain failed
requests are conservatively charged their reserved allowance.

A single summary is reused for both controlled windows per task. Therefore summary token and
latency fields explicitly say `shared_between_windows`; do not add them twice. `output_budget`
records the actual aggregate charge. Missing token usage is reported as unknown, never zero.
Live results are written incrementally to `memory-live.json`, with separate response/event
artifacts for each task. There is no additional LLM grading or QA generation: evaluation remains
an independent deterministic literal check, with the limitations above.

Tests use synthetic trajectories and a fake HTTP transport. They cover exact pre-request replay,
complete multi-tool groups, observed-only fact extraction, gold-file exclusion, input hashing,
context-drop replay, explicit inference gating, withheld evaluation checks, constrained summary
requests and single accounting when one summary is reused across both windows.

The live command has a global `--timeout-seconds 300` default. Each HTTP call receives at most
`min(120, remaining_deadline)` seconds, compactor waiting uses only the remaining deadline,
and no new tokenizer/model request starts after expiry. Completed window rows are persisted
immediately. If time expires, the current snapshot is marked partial/deadline-exceeded and
unstarted snapshots are explicitly skipped; completed measurements remain intact. The report
contains overall status, per-snapshot status and actual wall time. `inference_requested` and
`inference_executed` distinguish attempting a model request from receiving a model response.
A tokenizer-only partial run does not claim completed inference.

For the fixed chat template, complete-turn removal produces nested suffixes with decreasing
input length. The live FIFO fitter searches these suffixes by binary search, with cached exact
server counts, reducing tokenizer requests from linear to logarithmic in the number of turns.
A synthetic test verifies the same retained context as sequential FIFO. This keeps the three
snapshot phase within its five-minute target without replacing exact counts with estimates.


## Completed live result — 2026-12-13

All three snapshots and six window comparisons completed. Exact server token counts:

| Task | Original input | Compacted input | FIFO retained checks 32K / 64K | Compaction retained checks | Summary output tokens | Summary latency |
| --- | ---: | ---: | --- | --- | ---: | ---: |
| sympy__sympy-14248 | 123,376 | 6,240 | 4/7 / 6/7 | 3/7 | 2,595 | 60.45 s |
| sphinx-doc__sphinx-7440 | 105,317 | 5,774 | 1/6 / 3/6 | 0/6 | 1,124 | 39.32 s |
| astropy__astropy-14096 | 104,737 | 9,439 | 4/6 / 4/6 | 3/6 | 2,304 | 53.42 s |
| Total | 333,430 | 21,453 | 9/19 / 13/19 | 6/19 | 6,023 | 153.18 s |

Compaction reduced aggregate input by **93.57%**, but retained fewer registered literal checks
than FIFO at both window sizes. All three structured summaries applied successfully, with no
repair retries or subsequent FIFO fallback. The same summary is reused across both windows;
its token cost is counted once. The summaries themselves consumed **353,230 prompt tokens**
and **6,023 output tokens**, so smaller future contexts are not free. This probe does not measure
net savings over a resumed multi-step agent or prove task-quality preservation.

This is a compression/retention tradeoff, including a negative exact-retention result. Exact
checks do not establish semantic correctness: for example, Sphinx memory retained a relative
source path where the registered check expected its absolute spelling. Conversely, inspection
found an epistemic weakness: SymPy memory reported the original agent's speculation about
future test changes as a confident finding. No hidden tests or reference patches were supplied;
these were the original agent's assumptions, which compaction should have kept explicitly
uncertain. Astropy memory did retain the important warning that its current patch was broken
and that its attempted weak-reference strategy conflicted with unhashable objects. These
observations motivate preserving provenance/uncertainty, rather than claiming lossless memory.

The complete probe took **158.24 seconds** (158.59 including process startup), from
13:49:26.319655 to 13:52:04.909135 UTC. Both main generation and CPU grading were already complete
before probe start; their performance snapshot was captured first. Serving-monitor statistics
exclude probe traffic after the conservative 13:48:59.052561 UTC boundary.

Evidence: [aggregate live report](evidence/memory-live.json),
[execution boundary and main-performance hash](evidence/memory-execution-window.json), and
per-task raw summary responses/events/context:
[SymPy](evidence/memory-live-sympy__sympy-14248.json),
[Sphinx](evidence/memory-live-sphinx-doc__sphinx-7440.json),
[Astropy](evidence/memory-live-astropy__astropy-14096.json).

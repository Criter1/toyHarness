# Frozen baseline measurement

Run `20261213T114250Z-35521b0c`: 32 SWE-bench Verified tasks, seed 42, concurrency 16.
Model `Qwen/Qwen3.8-27B-FP8`, pinned revision
`c3a462cc3d38cf351f3b26cbd763469eeb74ef81`, TP=4, FP8 weights/KV, MTP=3, context=200,000.
This is an exploratory subset, not a full SWE-bench Verified score.

| Measurement | Result |
| --- | ---: |
| Official grader resolved | 15/32 (46.88%) |
| Empty patches, unresolved | 12 |
| Per-instance grading reports found | 20 |
| Generation wall time | 2209.81 s |
| Grading wall time | 60.61 s |
| Complete pipeline wall time | 2270.55 s |
| Prompt tokens | 43,688,722 |
| Completion tokens, including reasoning | 931,900 |
| Cached prompt tokens | 41512000 |
| Aggregate output tokens / generation wall second | 421.83 |
| Mean server TTFT | 0.837 s |
| Client request latency p50 / p95 | 6.445 / 68.968 s |
| Server prefix-cache hit fraction | 95.02% |
| MTP draft-token acceptance | 66.14% |
| Server preemptions | 0.0 |

Generation statuses: `{"finished": 18, "max_steps": 1, "output_limit": 11, "timeout": 2}`.
A natural-language finish is distinct from grader success. All saved patches, including patches
from output-limit/step-limit/timeout tasks, are submitted to grading. Empty patches are skipped by
the grader and remain unresolved. Unexplained missing grading reports:
`[]`.

The maximum measured per-task output is **86,481 tokens** on
`astropy__astropy-14096`. Twice that measurement is 172,962 tokens;
the user subsequently set the shared task output budget to **200,000 tokens**, including
main-agent, compaction and child outputs.
Input and cached tokens do not consume that budget. Uncertain transport retries are conservatively
charged separately by the new harness.

## Per-task results

| Instance | Generation status | Official resolved | Output tokens | Generation seconds |
| --- | --- | --- | ---: | ---: |
| astropy__astropy-14096 | timeout | empty patch | 86481 | 1802.30 |
| django__django-11299 | finished | True | 28948 | 890.01 |
| django__django-11551 | output_limit | empty patch | 15600 | 406.81 |
| django__django-11749 | output_limit | empty patch | 15004 | 416.79 |
| django__django-12143 | finished | True | 8321 | 378.68 |
| django__django-12193 | finished | True | 11231 | 355.41 |
| django__django-13012 | finished | True | 9022 | 297.34 |
| django__django-13809 | output_limit | empty patch | 43702 | 884.78 |
| django__django-14493 | output_limit | empty patch | 12052 | 344.50 |
| django__django-14608 | output_limit | empty patch | 23359 | 510.95 |
| django__django-14631 | finished | True | 35810 | 993.62 |
| django__django-14672 | finished | True | 5943 | 222.98 |
| django__django-15916 | finished | False | 20308 | 612.50 |
| django__django-15930 | output_limit | empty patch | 32396 | 862.88 |
| django__django-15957 | max_steps | False | 74738 | 1391.52 |
| django__django-16082 | finished | True | 5692 | 206.19 |
| django__django-16485 | output_limit | empty patch | 16694 | 405.98 |
| django__django-16901 | finished | True | 16751 | 459.59 |
| django__django-17084 | output_limit | empty patch | 8715 | 153.77 |
| django__django-7530 | finished | True | 48660 | 1179.03 |
| pallets__flask-5014 | finished | True | 12615 | 310.52 |
| pydata__xarray-6938 | finished | False | 32759 | 1069.47 |
| pylint-dev__pylint-4551 | output_limit | empty patch | 29914 | 719.06 |
| pytest-dev__pytest-5262 | finished | True | 16827 | 505.04 |
| scikit-learn__scikit-learn-14629 | finished | False | 15855 | 442.48 |
| sphinx-doc__sphinx-10449 | finished | True | 27919 | 806.77 |
| sphinx-doc__sphinx-7440 | finished | True | 64890 | 1425.70 |
| sphinx-doc__sphinx-8459 | output_limit | empty patch | 8463 | 200.59 |
| sphinx-doc__sphinx-9281 | output_limit | empty patch | 12871 | 342.54 |
| sympy__sympy-14248 | timeout | True | 83255 | 1801.44 |
| sympy__sympy-17655 | finished | True | 65936 | 1508.85 |
| sympy__sympy-20916 | finished | False | 41169 | 1264.23 |

## Interpretation and comparison

Baseline behavior is frozen: bash only, FIFO on context overflow, at most 100 model turns,
8192 output tokens per response, and a 1800-second task deadline. The new output budget replaces
the turn cap. The original max-turn/MAX_TURNS=1000 reference is preserved separately.
Output-limit stops motivate explicit finish-reason recovery; token budgets avoid uneven work limits
from differing numbers of small tool calls. The new reliable profile also changes coding tool
capabilities and recovery, so use paired reliable/dynamic/compaction/combined profiles to isolate
feature effects. Subagents have a separate profile. No improvement in quality is claimed before
these configurations are evaluated. Prefix caching metrics are actual server counters; stable
schemas do not imply an unchanged cache after compaction.

Serving startup and prior calibration probes are excluded from generation/grading duration.
Client latency includes queueing. Aggregate throughput includes the long tail of partly idle GPUs.
The counter snapshots cover only this run; a later max_num_seqs=256 restart is a separate serving
configuration and must be recorded for subsequent comparisons.

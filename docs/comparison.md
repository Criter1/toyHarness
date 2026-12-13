# Diagnostic16-task comparison

Frozen baseline `20261213T114250Z-35521b0c` vs full harness `20261213T131745Z-324900ba`.

The selected set contains8 original successes,4 normal-final failures,4 truncated cases.
It is a deliberately balanced diagnostic sample. This comparison evaluates the complete bundle;
it does not identify the causal contribution of any single feature.

| Measurement | Original selected16 | Full harness16 |
| --- | ---: | ---: |
| resolved | 8 | 11 |
| selected | 16 | 16 |
| non_markup_final_answers | 12 | 11 |
| false_markup_final_answers | 0 | 0 |
| no_action_finishes | 0 | 1 |
| empty_patches | 4 | 2 |
| completion_tokens | 294335 | 527381 |
| prompt_tokens | 10943700 | 27221939 |
| cached_tokens | 10064000 | 25782400 |
| median_task_seconds | 411.8039295664057 | 1075.2462503802963 |
| tool_errors | 39 | 181 |

Candidate generation: 1806.06s; grading: 41.25s; total: 1848.13s.
The original16 ran inside a32-task batch, so its subset has no separately measured wall time.
Rescued: `["django__django-11551", "django__django-14493", "django__django-15916", "sphinx-doc__sphinx-9281"]`.
Regressed: `["django__django-12193"]`.
Markup-only false finals (excluded from non_markup_final_answers): `[]`.

| Instance | Old resolved | New resolved | Old status | New status | Old output | New output |
| --- | --- | --- | --- | --- | ---: | ---: |
| django__django-14672 | True | True | finished | finished | 5943 | 5885 |
| django__django-12143 | True | True | finished | timeout | 8321 | 59722 |
| django__django-11749 | False | False | output_limit | timeout | 15004 | 55313 |
| django__django-11551 | False | True | output_limit | finished | 15600 | 34151 |
| django__django-12193 | True | False | finished | finished | 11231 | 3697 |
| django__django-14631 | True | True | finished | timeout | 35810 | 52843 |
| sphinx-doc__sphinx-9281 | False | True | output_limit | finished | 12871 | 24903 |
| scikit-learn__scikit-learn-14629 | False | False | finished | timeout | 15855 | 55585 |
| pallets__flask-5014 | True | True | finished | finished | 12615 | 26743 |
| sympy__sympy-20916 | False | False | finished | finished | 41169 | 21593 |
| django__django-13012 | True | True | finished | finished | 9022 | 13500 |
| django__django-14493 | False | True | output_limit | finished | 12052 | 26088 |
| django__django-11299 | True | True | finished | finished | 28948 | 20701 |
| pydata__xarray-6938 | False | False | finished | timeout | 32759 | 54467 |
| django__django-15916 | False | True | finished | finished | 20308 | 38252 |
| pytest-dev__pytest-5262 | True | True | finished | finished | 16827 | 33938 |

Actual server performance and complete machine-readable metrics are in the adjacent JSON report.
Final natural-language answers are operational completion; only the official grader defines resolved.
Partial patches from limited tasks remain eligible for grading. Empty patches count as unresolved.

## Measurement limits

- Outcome-balanced diagnostic selection; baseline8/16 by construction, not an unbiased score.
- Whole-harness comparison: output budgets, tools, recovery and serving scheduler differ.
- Original selected tasks ran within a32-task run; no isolated16-task baseline wall time exists.
- Token usage includes reasoning, child agents and compaction; input/cached tokens separate.
- Final run used pi bash without automatic testbed conda activation; the local repair is not measured.
- Server prefix cache was warm from earlier diagnostic runs; no cold-cache comparison is claimed.
- Goal continuation was implemented after the final run started and is excluded from its results.

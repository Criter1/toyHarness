# Persistent goal continuation (local implementation, not active benchmark behavior)

Enable `features.goal_mode=true` in a new experiment, or prepare it explicitly:

```sh
loola /goal --config configs/baseline.toml --limit 1
# Equivalent preparation command:
loola prepare --goal --config configs/baseline.toml --limit 1
```

Then use the ordinary `images` and `run --run-dir ...` commands. `/goal` is a public
CLI preparation command, not text parsed from benchmark problems, repository files,
tool results or model responses. It creates a new manifest; it never changes an
active run. The objective is the original per-task user problem, persisted with
continuation state in checkpoints. The feature defaults off.

Before accepting a natural-language final answer, goal mode checks observed execution
evidence. In `goal.mode="coding"` (default), it requires an actual nonempty repository
patch and a successful test receipt associated with the same patch fingerprint. A
successful `ls`, a self-reported edit, or prose saying “all tests pass” does not count.
A successful recognized test launcher must produce positive test-run output without
failure markers. A recognized test pipeline through head/tail/grep/sed/cat is accepted
only when the actual harness pipefail flag is enabled; a trailing echo/true or disabled
pipefail is rejected. Python module/script launchers and explicit environment-variable
prefixes are supported. Custom test launchers or unusual output can be false negatives.

`goal.mode="inspection"` explicitly permits completion after observed successful
inspection actions without requiring a patch/test run. The mode is configured rather
than guessed from wording. Future-plan-only final answers and finals with no observed
actions receive a continuation prompt carrying the original goal. The harness does
not execute code fences or markup from an answer.

All continuations remain in the same loop, sandbox, trajectory, output-token budget
and deadline. No inference limit is reset and no hidden verification model call is
made. `goal.max_continuations` defaults to 3; `goal.no_progress_limit` defaults to 2.
Exhausting continuation/no-progress bounds returns `goal_incomplete`, preserving the
last answer and partial patch. Refusals and exhausted budgets/deadlines stop normally;
reserved finalization never restarts another goal cycle. Goal decisions are explicit
trajectory events; objective, receipt IDs and validation fingerprints survive resume.

This is a completion heuristic, not proof of semantic correctness. A nonempty patch
and passing selected tests can still miss the issue or fail official grading. It is
not an oracle and does not claim 100% task success. No SWE-bench reference patch or
grader test list is consulted. The currently running benchmark remains unchanged;
this behavior requires a separate run with its actual configuration recorded.

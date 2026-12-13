# Working agreement

- Current scope: Oscar FP8 serving, a 32-task parallel SWE-bench baseline, and feature-flagged harness improvements with quality/performance reporting.
- Keep `reference/minimal_agent.py` as the supplied baseline; do not silently fix it.
- Behavioral experiments need explicit typed feature flags. User-selected baseline exception:
  `drop_old_turns=true` enables FIFO eviction when smart compaction is off.
- Required independent flags: `dynamic_loading` and `context_compaction`.
- Preserve stable system/tool prefixes; record the actual configuration of every run.
- Evaluate the same task IDs, model revision, budgets, seeds and sandbox conditions across variants.
- Never expose SWE-bench reference patches, test patches, grader lists or hints to the agent.
- Execute benchmark shell commands in isolated task containers, never on the development host.
- Do not fabricate benchmark results. Planned runs are not completed runs.
- Record public user instructions, changes, checks and limitations in docs/session-log.md.
  This is a human-readable session log, not private chain-of-thought.
- Read docs/design.md before implementing the harness. Tests should target behavioral contracts.
- Do not push or publish until the user moves this scaffold to the submission stage.

- Serving may schedule 256 sequences after the baseline; runner concurrency stays 16 tasks.
- Harness children are limited to two per main agent, with isolated snapshots and shared output budget.
- Async compaction is the primary mode, controlled only by context_compaction.

- Latest benchmark settings: fixed diagnostic16 subset,200000 output tokens per task,16384 per response.
- Keep the active remote experiment frozen; user explicitly requested observing it while fixes are prepared locally.
- Basic pi bash/read/edit/write always remain directly exposed; other operations load through fixed meta schemas.

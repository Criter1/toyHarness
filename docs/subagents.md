# Harness subagents

`features.subagents=true` adds the permanent `spawn_agent` and `agent_result` schemas.
`subagents.max_agents` defaults to two and cannot exceed two. This limits active children per
task; the evaluation runner still runs at most 16 tasks concurrently. Serving's 256-sequence cap
is separate and includes foreground, child and asynchronous summary requests. KV availability
still governs actual batching; a large sequence cap is not a memory guarantee.

Each child starts from a snapshot of the parent's current container filesystem and runs in its
own container. It has coding tools but cannot spawn grandchildren. Parent and child share one
locked output-token budget and deadline; child requests are marked in the durable trajectory.
A child may edit and test without changing the parent's files. Collection returns a bounded report
and a patch artifact. The main agent must inspect/apply the patch against its current repository;
changes are never silently merged. Snapshot isolation prevents concurrent tool rollback from
undoing another agent's work.

Children can be polled without waiting or awaited for up to ten seconds per tool call. Parent
completion stops further child turns and waits for in-flight requests to settle their budget.
Completed child results are checkpointed; interrupted children are explicitly reported as
interrupted after process recovery, not silently rerun. Their unknown in-flight output allowance
is charged conservatively. Separate snapshots increase Docker disk/CPU usage; use the independent
subagents profile to measure whether extra work improves resolved rate and wall time.

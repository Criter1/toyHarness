# Tools and skills

`features.pi_tools` enables the seven coding operations ported from the configured pi installation:
read, edit, write, bash, grep, find and ls. See `pi-tools.md` for provenance and runtime construction.
Every operation executes in the task container. No user-interaction or browser operations are exposed.

`features.dynamic_loading` keeps `bash`, `read`, `edit`, and `write` permanently exposed and adds three constant schemas:
`search_tools`, `load_tool`, `invoke_tool`. Search returns short descriptions; load returns the exact
versioned schema and usage guidance. The core four operations need no discovery/loading. `grep`, `find`, and `ls` use the lazy route. Invoke accepts only loaded operations and validates arguments
against their actual JSON Schema. Invalid arguments, unknown names and unloaded tools return
structured corrective feedback without executing anything. Discovery/loading never changes the
wire `tools` list or the system prompt. The eager comparison uses exactly the same implementation.

`features.skills` adds constant `search_skills` and `load_skill` schemas. Skills live in
`skills/catalog/*.json`, with instructions, short discovery description, and required tools.
Loading a skill also loads available required tool schemas. A bash-only configuration explicitly
reports unavailable structured operations and offers bash as fallback. Skill and tool versions are
content hashes, persisted in checkpoint state; restoring changed definitions fails explicitly.
After compaction or FIFO eviction, the model can reload the original definitions on demand.

Keep the same pi_tools/skills/recovery/output-limit flags for paired dynamic-loading experiments.
Compare dynamic_loading=false vs true separately from the original bash-only baseline. Seven
operations and three concise skills are a small catalog; do not claim large prompt savings without
measurement. Stable prefixes allow reuse but compaction necessarily invalidates cache after the
first replaced token. Server cached-token counters, not schema stability alone, measure reuse.

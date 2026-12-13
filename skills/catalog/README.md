# Versioned skills

Each JSON manifest contains `name`, `description`, `instructions`, and required `tools`.
The registry computes a SHA-256 content version. `search_skills` returns short metadata;
`load_skill` appends the full instructions and available required tool schemas as a tool result.
Missing pi tools fall back to bash and are explicitly listed. No system prompt or wire schema
changes when a skill is loaded. Checkpoints reject changed manifests on restore.

The initial catalog covers repository navigation, exact editing, and reproduction/verification.
These are trusted local harness instructions, not automatically imported repository instructions.
Loaded names are reconciled into compaction memory; call `load_skill` again when details are needed.

# Loola test assignment

Source: user-provided Notion text and Python code, 2026-12-13.
https://app.notion.com/p/Test-Task-_-Loola-4142cf71694e8041897ed3b4606f2a71

Implement dynamic skill/tool loading and smart context compaction in the supplied bash-only
coding-agent harness. Compare before/after on a long multi-step task: token usage and success.
Improve the original code as appropriate. Explain prefix-cache preservation and which tool
errors should be returned to the model versus handled deterministically.

Deliver code on GitHub, including AGENTS.md and an agent-session log.
Current user scope is only project scaffolding, feature flags, SWE-bench Verified download,
and model selection for 4× NVIDIA L40S. Implementation and publication are future stages.

Original source is preserved in reference/minimal_agent.py; it is not the experiment runner.

# Strict tool calling verification

The initial harness used tool_choice=auto without function.strict. Passing tool schemas in the
request did not itself enable constrained decoding. Installed vLLM0.25.1 source confirms that
this auto-mode path extracts calls from freely generated text. This explains Bash/Read aliases
and invalid parameter names in early trajectories; it was a harness configuration omission.

The installed qwen3_coder alias resolves to Qwen3EngineToolParser and the qwen_3_coder structural
format. VLLM_ENFORCE_STRICT_TOOL_CALLING defaults to true and has no container override. With a
strict tool, the installed xgrammar0.2.3 builder creates literal function-name tags from the
provided tool list. Evidence with source hashes/line references is in
../deploy/oscar/results/seq256/strict-installed-source.json.

Six short live requests checked strict=false/true for tool spelling, argument spelling and a
normal final answer. Both modes returned valid outputs on these simple prompts, so this alone
is not an error-rate comparison. Two actual failed-request contexts were then replayed with the
full strict wire catalog: both returned valid tool names/arguments and HTTP200. One chose bash;
the other chose search_tools. We do not claim identical decisions between constrained and free
sampling. Raw responses are in evidence/strict-probe-20261213.

features.strict_tool_calls enables strict=true on the immutable wire schemas and closes objects
with explicitly declared properties, including nested edit entries. Optional fields remain
optional. The first strict run kept invoke_tool.arguments as an open object. Live traces exposed malformed
nested arguments in that XML format. The final experiment uses arguments_json:string,
then parses and validates the decoded object against the loaded schema. Stable enums constrain
load_tool/invoke_tool names to the fixed catalog; loading still does not rewrite wire schemas.
Semantic payload and loaded-state checks remain harness responsibilities. The correction was
deployed before final run20261213T131745Z-324900ba, after the user authorized one restart.

The core run20261213T124953Z-4043f1ae was stopped and preserved as a diagnostic. These diagnostic
requests overlapped its server counters; they are not attributed to its task usage. The new
strict run20261213T130215Z-d83873b0 started afterward with new before/after snapshots. Server
prefix cache was not reset, so the restart has warm-cache conditions from earlier requests.

Reference: https://docs.vllm.ai/en/v0.25.1/features/tool_calling/#constrained-decoding-behavior

Further live observation: malformed XML tool intent can enter the free-text answer branch and
arrive as finish_reason=stop with no parsed calls. Therefore strict mode does not make every
possible textual tool-like output valid. A prepared main/child guard treats markup-only answers
as protocol errors with bounded repair, never executes raw XML, and leaves ordinary prose intact.
This guard is enabled in the final experiment. The exact auto-mode structural trigger is
`<tool_call>\n<function=`; text that misses this trigger can still take the unconstrained prose branch.
The final experiment remains frozen. The later `/goal` continuation feature is local only and
is not part of its measured behavior; the user explicitly prohibited further restarts.

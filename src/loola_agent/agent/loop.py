"""Corrected bash-only baseline. Finishing is not the same as passing the grader."""

import json
import re
import time
from copy import deepcopy

from loola_agent.features.context import drop_oldest_turn, fit_context
from loola_agent.models.client import ContextLimit

SYSTEM = """You are a coding agent fixing a software issue in /testbed.
Use the bash tool to inspect the repository, edit source files and run relevant tests.
Each command starts in /testbed with the testbed conda environment activated.
Network access is disabled. Do not install packages or alter the environment.
Make a minimal source fix. Do not change tests or commit changes.
Finish with a concise natural-language answer when your fix is ready.
"""
TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "bash",
            "description": "Execute a shell command in the task repository.",
            "parameters": {
                "type": "object",
                "properties": {"command": {"type": "string"}},
                "required": ["command"],
                "additionalProperties": False,
            },
        },
    }
]


def unparsed_tool_markup(content):
    """Detect raw tool intent, never execute text or reject prose discussing tags."""
    text = content.strip()
    if text.startswith("```"):
        match = re.fullmatch(r"```[^\n]*\n(.*?)\n?```", text, re.DOTALL)
        if not match:
            return False
        text = match.group(1).strip()
    if not re.match(r"<(?:tool_call(?:>|\s)|function=)", text):
        return False
    closing = list(re.finditer(r"</(?:tool_call|function)>", text))
    return not (closing and text[closing[-1].end() :].strip())


def run_loop(task, config, client, sandbox, emit, *, checkpoint_path=None):
    from loola_agent.agent.budget import BudgetExhausted, OutputBudget
    from loola_agent.agent.errors import feedback, tool_error
    from loola_agent.tools.registry import ToolRegistry

    registry = ToolRegistry(config, sandbox, emit=emit)
    tools = registry.schemas
    system = SYSTEM
    if config.features.pi_tools or config.features.dynamic_loading:
        system = system.replace(
            "Use the bash tool to inspect the repository, edit source files and run relevant tests.",
            "Use the available coding tools to inspect the repository, edit source files and run relevant tests.",
        )
    if config.features.dynamic_loading:
        system += "Only call tool names present in the provided schemas. Follow the tool-loading instructions below.\n"
    messages = [
        {"role": "system", "content": system + registry.system_instructions},
        {"role": "user", "content": task.problem_statement},
    ]
    deadline = time.monotonic() + config.timeout_seconds
    if config.features.token_budget and config.budget.output_tokens is None:
        raise ValueError("token_budget requires measured output_tokens")
    budget = OutputBudget(
        config.budget.output_tokens if config.features.token_budget else None,
        config.budget.final_answer_reserve if config.features.token_budget else 0,
    )
    receipts = {}
    pending_calls = []
    turn = 0
    recoveries = 0
    finalizing = False
    checkpoints = None
    compactor = None
    goal = None
    if config.features.goal_mode:
        from loola_agent.agent.goal import GoalGate, validation_evidence

        goal = GoalGate(task.problem_statement, config.goal)

    final_recorded = False
    wall_reserve = (
        min(30.0, config.timeout_seconds * 0.1)
        if (config.features.recover_output_limit or config.features.token_budget)
        else 0.0
    )

    def finish(status, answer=None):
        nonlocal final_recorded
        if not final_recorded:
            failed_calls = sum(
                bool(result.get("error") or result.get("isError") or result.get("exit_code", 0))
                for result in receipts.values()
            )
            fallback = answer is None
            if fallback:
                answer = (
                    f"Task stopped with status {status}. Recorded {len(receipts)} tool calls; "
                    f"{failed_calls} reported errors. A validated final model answer was not obtained. "
                    "Inspect the trajectory and extracted patch for actual changes and validation evidence."
                )
            emit(
                {
                    "type": "final_answer",
                    "status": status,
                    "content": answer,
                    "fallback": fallback,
                    "forced_finalization": finalizing,
                    "quality_verified": False,
                }
            )
            final_recorded = True
        return status

    def request(context, schemas, maximum, purpose="agent", schema=None, final=False):
        if checkpoints and purpose == "agent":
            checkpoints.persist(runtime())
        claimed = budget.claim(maximum, final=final)
        if checkpoints:
            checkpoints.note_budget(budget.snapshot())
        emit({"type": "budget", **budget.snapshot(), "purpose": purpose})

        def uncertain_retry():
            nonlocal claimed
            budget.settle(claimed, {"completion_tokens": claimed})
            claimed = 0
            claimed = budget.claim(maximum, final=final)
            if checkpoints:
                checkpoints.note_budget(budget.snapshot())
            emit({"type": "budget_retry", **budget.snapshot(), "purpose": purpose})
            return claimed

        try:
            response, elapsed, attempts = client.complete(
                context,
                schemas,
                config.seed,
                max(0, deadline - time.monotonic()),
                max_output_tokens=claimed,
                final=final,
                schema=schema,
                emit=emit,
                on_uncertain_retry=uncertain_retry,
            )
        except ContextLimit:
            budget.release(claimed)
            raise
        except BaseException:
            # A transport exception may hide a generated completion: charge conservatively.
            if claimed:
                budget.settle(claimed, {"completion_tokens": claimed})
            raise
        usage = response.get("usage")
        choice = (response.get("choices") or [{}])[0]
        emit(
            {
                "type": "model",
                "turn": turn,
                "purpose": purpose,
                "message": choice.get("message"),
                "response": response,
                "usage": usage,
                "metrics": response.get("metrics"),
                "seconds": elapsed,
                "attempts": attempts,
                "finish_reason": choice.get("finish_reason"),
            }
        )
        if config.features.token_budget:
            budget.settle(claimed, usage)
        else:
            budget.settle(claimed, usage or {"completion_tokens": 0})
        if checkpoints:
            checkpoints.note_budget(budget.snapshot())
        return response

    request.count_tokens = client.count_tokens

    subagent_manager = None
    if config.features.subagents:
        from loola_agent.agent.subagents import SubagentManager

        subagent_manager = SubagentManager(config, sandbox, request, emit, deadline)
        registry.subagent_manager = subagent_manager

    if config.features.context_compaction:
        from loola_agent.features.compaction import AsyncCompactor

        compactor = AsyncCompactor(
            config.compaction,
            lambda messages, schema, max_output_tokens, purpose="compaction_model": request(
                messages, [], max_output_tokens, purpose, schema
            ),
            emit=emit,
            count_tokens=lambda context: client.count_tokens(
                context, tools, deadline - time.monotonic()
            ),
        )

    def runtime():
        return {
            "messages": messages,
            "turn": turn,
            "remaining_seconds": max(0, deadline - time.monotonic()),
            "receipts": receipts,
            "pending_calls": pending_calls,
            "budget": budget.snapshot(),
            "registry": registry.checkpoint(),
            "compaction": compactor.checkpoint() if compactor else None,
            "recoveries": recoveries,
            "finalizing": finalizing,
            "subagents": subagent_manager.checkpoint() if subagent_manager else None,
            "goal": goal.checkpoint() if goal else None,
        }

    if config.features.checkpointing:
        from loola_agent.sandbox.checkpoint import Checkpoints

        if checkpoint_path is None:
            raise ValueError("checkpointing requires durable checkpoint_path")
        checkpoints = Checkpoints(sandbox, checkpoint_path, emit)
        checkpoints.budget_provider = budget.snapshot
        restored = checkpoints.recover()
        if restored:
            deadline = min(
                deadline,
                time.monotonic() + restored.get("remaining_seconds", config.timeout_seconds),
            )
            messages = restored["messages"]
            turn = restored["turn"]
            receipts = restored["receipts"]
            pending_calls = deepcopy(restored["pending_calls"])
            budget.restore(restored["budget"])
            registry.restore(restored["registry"])
            recoveries = restored.get("recoveries", 0)
            finalizing = restored.get("finalizing", False)
            if compactor and restored.get("compaction"):
                compactor.restore(restored["compaction"])
            if subagent_manager:
                subagent_manager.deadline = deadline
                if restored.get("subagents"):
                    subagent_manager.restore(restored["subagents"])
            if goal and restored.get("goal"):
                goal.restore(restored["goal"])
            emit({"type": "runtime_restored", "turn": turn})
    emit({"type": "initial_messages", "messages": messages})

    try:
        while config.features.token_budget or turn < config.max_steps:
            if time.monotonic() >= deadline:
                return finish("timeout")
            # Pending calls survive interruption; acknowledged receipts prevent replay.
            while pending_calls:
                call = pending_calls[0]
                identifier = call.get("id")
                if not isinstance(identifier, str):
                    return finish("protocol_error")
                if identifier in receipts:
                    result = receipts[identifier]
                else:
                    try:
                        arguments = json.loads(call["function"]["arguments"])
                        name = call["function"]["name"]
                        if not isinstance(arguments, dict):
                            raise TypeError("Tool arguments must be an object")
                    except (ValueError, TypeError, KeyError) as exc:
                        result = tool_error("invalid_tool_call", exc)
                    else:

                        def operation(name=name, arguments=arguments):
                            if deadline - time.monotonic() <= wall_reserve:
                                return tool_error(
                                    "finalization_deadline",
                                    "Tool was not executed: remaining time is reserved for the final answer.",
                                )
                            return registry.dispatch(name, arguments, deadline - time.monotonic())

                        if checkpoints and (
                            registry.is_mutating(name, arguments)
                            or config.tools.checkpoint_policy == "always"
                        ):
                            result = checkpoints.execute(identifier, operation, runtime())
                        else:
                            result = operation()
                    result = feedback(result, config.features.structured_errors)
                    receipts[identifier] = result
                if goal:
                    try:
                        observed_name = call["function"]["name"]
                        observed_args = json.loads(call["function"]["arguments"])
                        if config.features.tool_compatibility:
                            observed_name, observed_args, _, conflict = registry._normalize_wire(
                                observed_name, observed_args
                            )
                            if conflict:
                                observed_name = None
                        if observed_name == "invoke_tool" and isinstance(observed_args, dict):
                            decoded, invalid = registry._invoke_arguments(observed_args)
                            observed_name, observed_args = (
                                observed_args.get("name"),
                                decoded if not invalid else {},
                            )
                    except (ValueError, TypeError, KeyError):
                        pass  # Invalid tool envelopes are not goal evidence.
                    else:
                        validated_patch = (
                            sandbox.patch()
                            if validation_evidence(
                                observed_name,
                                observed_args,
                                result,
                                pipefail=config.features.pipefail,
                            )
                            else None
                        )
                        goal.observe(
                            identifier,
                            observed_name,
                            observed_args,
                            result,
                            validated_patch=validated_patch,
                        )
                emit({"type": "tool", "turn": turn, "tool_call_id": identifier, "result": result})
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": identifier,
                        "content": json.dumps(result, ensure_ascii=False),
                    }
                )
                pending_calls.pop(0)
                if checkpoints:
                    checkpoints.persist(runtime())
            if not finalizing and deadline - time.monotonic() <= wall_reserve:
                finalizing = True
                messages.append(
                    {
                        "role": "user",
                        "content": "The task deadline is approaching. Give a concise final answer now describing actual changes, validation and unfinished work. Do not call tools.",
                    }
                )
            if compactor and not finalizing:
                count = client.count_tokens(messages, tools, deadline - time.monotonic())
                compactor.maintain(
                    messages,
                    token_count=count,
                    context_budget=config.model.context_window
                    - config.model.max_output_tokens
                    - 256,
                    loaded_skills=sorted(registry.loaded_skills),
                    loaded_tools=sorted(registry.loaded_tools),
                    wait_timeout=max(0, deadline - time.monotonic()),
                )
            if config.features.drop_old_turns and not finalizing:
                fit_context(messages, config, client, tools, emit, deadline - time.monotonic())
            try:
                response = request(
                    messages, tools, config.model.max_output_tokens, final=finalizing
                )
            except BudgetExhausted:
                if finalizing:
                    return finish("output_budget")
                finalizing = True
                messages.append(
                    {
                        "role": "user",
                        "content": "Output budget is nearly exhausted. Give a concise final answer describing changes, validation and any unfinished work. Do not call tools.",
                    }
                )
                continue
            except ContextLimit:
                if not config.features.drop_old_turns:
                    raise
                removed = drop_oldest_turn(messages)
                emit(
                    {
                        "type": "context_drop",
                        "turns": 1,
                        "messages": len(removed),
                        "tokens_removed": None,
                        "reason": "server_context_limit",
                    }
                )
                continue
            choice = (response.get("choices") or [{}])[0]
            message = choice.get("message") or {}
            reason = choice.get("finish_reason")
            calls = message.get("tool_calls") or []
            content = message.get("content") or ""
            if reason in ("content_filter", "refusal") or message.get("refusal"):
                return finish(
                    "refused", message.get("refusal") or content or "Model refused the request."
                )
            if message.get("role") != "assistant":
                reason = "invalid_message"
                calls = []
            if message.get("role") == "assistant":
                messages.append(message)
            turn += 1
            if reason == "stop" and content.strip() and not calls:
                if unparsed_tool_markup(content):
                    reason = "unparsed_tool_markup"
                else:
                    if goal:
                        decision = goal.assess(
                            content, sandbox.patch(), allow_continue=not finalizing
                        )
                        emit(
                            {
                                "type": "goal_decision",
                                **{
                                    key: value for key, value in decision.items() if key != "prompt"
                                },
                                "continuations": goal.state["continuations"],
                                "no_progress": goal.state["no_progress"],
                            }
                        )
                        if decision["decision"] == "continue":
                            messages.append({"role": "user", "content": decision["prompt"]})
                            if checkpoints:
                                checkpoints.persist(runtime())
                            continue
                        if decision["decision"] == "stop":
                            return finish("goal_incomplete", content)
                    return finish("goal_incomplete" if goal and finalizing else "finished", content)
            if calls and reason not in ("tool_calls", "stop", "length"):
                return finish("protocol_error")
            if calls:
                recoveries = 0
                if finalizing:
                    return finish("protocol_error")
                pending_calls = deepcopy(calls)
                if checkpoints:
                    checkpoints.persist(runtime())
                # Complete JSON calls are safe to execute even when a response was truncated.
                continue
            if reason == "length" and not config.features.recover_output_limit:
                return finish("output_limit")
            recoveries += 1
            emit({"type": "protocol_recovery", "reason": reason, "attempt": recoveries})
            if recoveries > config.budget.recovery_attempts:
                if not finalizing and config.features.recover_output_limit:
                    finalizing = True
                    messages.append(
                        {
                            "role": "user",
                            "content": "Recovery attempts are exhausted. Give a concise final answer now, stating changes, validation and unfinished work. Do not call tools.",
                        }
                    )
                    continue
                return finish("output_limit" if reason == "length" else "protocol_error")
            messages.append(
                {
                    "role": "user",
                    "content": (
                        "Your previous response reached its output limit. Continue from the current repository state; use concise reasoning and small tool calls, and avoid repeating completed work."
                        if reason == "length"
                        else "The previous response did not contain a valid final answer or tool call. Continue with a valid tool call or a concise final answer."
                    ),
                }
            )
        return finish("max_steps")
    except BaseException as exc:
        finish("timeout" if isinstance(exc, TimeoutError) else "infrastructure_error")
        raise
    finally:
        if subagent_manager:
            subagent_manager.close()
        if compactor:
            compactor.close(wait=True)
        emit({"type": "budget_final", **budget.snapshot()})

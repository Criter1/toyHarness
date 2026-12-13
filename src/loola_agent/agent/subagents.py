"""At most two isolated child agents sharing the parent inference budget/deadline."""

import json
import time
from concurrent.futures import ThreadPoolExecutor
from threading import Event, Lock
from uuid import uuid4

from loola_agent.tools.registry import STRING, ToolRegistry, error, schema

SCHEMAS = [
    schema(
        "spawn_agent",
        "Delegate a focused coding task to an isolated repository snapshot. "
        "At most two children run at once. They share your output budget. Changes are returned "
        "as a patch for you to review; they are not applied automatically.",
        {"task": {"type": "string", "minLength": 1, "maxLength": 16000}},
        ["task"],
    ),
    schema(
        "agent_result",
        "Poll a child result, or wait up to 10 seconds. Returns its summary "
        "and a patch artifact when finished.",
        {"agent_id": STRING, "wait": {"type": "boolean"}},
        ["agent_id"],
    ),
]


class SubagentManager:
    def __init__(self, config, sandbox, request, emit, deadline):
        self.config, self.sandbox, self.request = config, sandbox, request
        self.emit, self.deadline = emit, deadline
        self.limit = config.subagents.max_agents
        if not 1 <= self.limit <= 2:
            raise ValueError("At most two subagents are allowed")
        self.pool = ThreadPoolExecutor(max_workers=self.limit, thread_name_prefix="coding-child")
        self.jobs = {}
        self.lock = Lock()
        self.stopping = Event()
        self.schemas = SCHEMAS

    def dispatch(self, name, args, remaining_seconds=None):
        if name == "spawn_agent":
            with self.lock:
                if self.stopping.is_set():
                    return error("subagents_stopped", "Parent agent has stopped")
                active = sum(
                    j.get("future") is not None and not j["future"].done()
                    for j in self.jobs.values()
                )
                if active >= self.limit:
                    return error(
                        "subagent_limit", "Child limit reached; collect existing results first."
                    )
                if time.monotonic() >= self.deadline:
                    return error("deadline", "Task deadline reached")
                identifier = uuid4().hex[:12]
                child = self.sandbox.fork()
                try:
                    self.emit(
                        {"type": "subagent_spawn", "agent_id": identifier, "task": args["task"]}
                    )
                    future = self.pool.submit(self._run, identifier, args["task"], child)
                except BaseException:
                    child.close()
                    raise
                self.jobs[identifier] = {"future": future, "task": args["task"]}
            return {"agent_id": identifier, "status": "running"}
        if name != "agent_result" or args["agent_id"] not in self.jobs:
            return error("unknown_agent", "Unknown child agent ID")
        job = self.jobs[args["agent_id"]]
        future = job.get("future")
        if future and not future.done() and args.get("wait"):
            try:
                future.result(timeout=min(10, max(0, self.deadline - time.monotonic())))
            except TimeoutError:
                pass
        if future and not future.done():
            return {"agent_id": args["agent_id"], "status": "running"}
        result = job.get("result")
        if result is None:
            result = future.result()
            job["result"] = result
        response = {key: value for key, value in result.items() if key != "patch"}
        if result.get("patch"):
            # Collection happens between parent tool transactions; never apply automatically.
            if "patch_artifact" not in job:
                job["patch_artifact"] = self.sandbox.save_artifact(
                    "subagent-" + args["agent_id"] + ".patch", result["patch"]
                )
            response["patch_artifact"] = job["patch_artifact"]
            response["patch_instructions"] = (
                "Review this patch against current files before applying; "
                "the parent may have changed since the snapshot."
            )
        return {"agent_id": args["agent_id"], **response}

    def _tool(self, registry, sandbox, call, receipts, config):
        """Validation before transaction; execution failures always roll back first."""
        identifier = call["id"]
        fingerprint = json.dumps(call.get("function"), sort_keys=True)
        if identifier in receipts:
            old_fingerprint, result = receipts[identifier]
            if old_fingerprint != fingerprint:
                return error("tool_id_conflict", "Reused tool call ID with different arguments")
            return result
        try:
            args = json.loads(call["function"]["arguments"])
            name = call["function"]["name"]
            if not isinstance(args, dict) or not isinstance(name, str):
                raise TypeError("Tool requires string name and object arguments")
        except (ValueError, TypeError, KeyError) as exc:
            result = error("invalid_arguments", str(exc)[:1000])
        else:
            snapshot = None
            try:
                if config.features.checkpointing and registry.is_mutating(name, args):
                    snapshot = sandbox.snapshot()
                result = registry.dispatch(name, args, self.deadline - time.monotonic())
                from loola_agent.agent.errors import failed

                if snapshot and failed(result):
                    sandbox.restore_snapshot(snapshot)
                    result = {**result, "state_restored": True}
            except Exception:
                # ValueError/TypeError raised *during execution* are not argument errors.
                if snapshot:
                    sandbox.restore_snapshot(snapshot)
                raise
            finally:
                if snapshot:
                    sandbox.remove_snapshot(snapshot)
        receipts[identifier] = (fingerprint, result)
        return result

    def _run(self, identifier, task, sandbox):
        from loola_agent.agent.budget import BudgetExhausted
        from loola_agent.agent.loop import unparsed_tool_markup
        from loola_agent.features.context import fit_context

        emit = lambda event: self.emit({**event, "agent_id": identifier})
        result = {"status": "incomplete", "summary": "Child did not complete", "patch": ""}
        try:
            flags = self.config.features.model_copy(update={"subagents": False})
            config = self.config.model_copy(update={"features": flags})
            registry = ToolRegistry(config, sandbox, emit)
            messages = [
                {
                    "role": "system",
                    "content": (
                        "You are a coding subagent working in an isolated snapshot of /testbed. "
                        "Complete the delegated task, inspect source and run relevant existing tests. "
                        "No network, package installation, test changes or commits. Your changes will "
                        "be returned as a patch for parent review. Give a concise final report with "
                        "evidence and uncertainties.\n" + registry.system_instructions
                    ),
                },
                {"role": "user", "content": task},
            ]
            emit({"type": "subagent_initial_messages", "messages": messages})
            status, answer, recoveries = "timeout", "", 0
            receipts = {}
            while not self.stopping.is_set() and time.monotonic() < self.deadline:
                if hasattr(self.request, "count_tokens"):
                    fit_context(
                        messages,
                        config,
                        self.request,
                        registry.schemas,
                        emit,
                        self.deadline - time.monotonic(),
                    )
                response = self.request(
                    messages,
                    registry.schemas,
                    config.model.max_output_tokens,
                    purpose="subagent:" + identifier,
                )
                # In-flight inference settles its shared budget, but no new side effects after stop.
                if self.stopping.is_set():
                    break
                choice = response["choices"][0]
                reason = choice.get("finish_reason")
                message = choice["message"]
                calls = message.get("tool_calls") or []
                if reason not in {"stop", "tool_calls", "length"} or message.get("refusal"):
                    status = (
                        "refusal"
                        if message.get("refusal") or reason == "content_filter"
                        else "protocol_error"
                    )
                    break
                ids = [call.get("id") for call in calls]
                if any(not isinstance(i, str) or not i for i in ids) or len(set(ids)) != len(ids):
                    status = "protocol_error"
                    break
                messages.append(message)
                if not calls:
                    answer = message.get("content") or ""
                    if reason == "stop" and answer.strip() and not unparsed_tool_markup(answer):
                        status = "finished"
                        break
                    recoveries += 1
                    if recoveries > config.budget.recovery_attempts:
                        status = "output_limit"
                        break
                    messages.append(
                        {
                            "role": "user",
                            "content": (
                                "Continue concisely from your current state. Give a valid tool call or final report."
                            ),
                        }
                    )
                    continue
                for call in calls:
                    if self.stopping.is_set() or time.monotonic() >= self.deadline:
                        break
                    tool_result = self._tool(registry, sandbox, call, receipts, config)
                    messages.append(
                        {
                            "role": "tool",
                            "tool_call_id": call["id"],
                            "content": json.dumps(tool_result, ensure_ascii=False),
                        }
                    )
                    emit(
                        {"type": "subagent_tool", "tool_call_id": call["id"], "result": tool_result}
                    )
            if self.stopping.is_set():
                status = "cancelled"
            result = {"status": status, "summary": answer[:12000], "patch": sandbox.patch()}
        except BudgetExhausted as exc:
            result = {"status": "output_budget", "summary": str(exc), "patch": ""}
        except Exception as exc:  # noqa: BLE001 -- report child incomplete, never fake success
            emit({"type": "subagent_failure", "error": type(exc).__name__, "message": str(exc)})
            result = {
                "status": "incomplete",
                "summary": f"{type(exc).__name__}: {str(exc)[:1000]}",
                "patch": "",
            }
        finally:
            try:
                sandbox.close()
            except Exception as exc:  # noqa: BLE001 -- cleanup failure is an incomplete child
                emit({"type": "subagent_cleanup_failure", "error": str(exc)[:1000]})
                result = {
                    "status": "incomplete",
                    "summary": "Child sandbox cleanup failed",
                    "patch": "",
                }
        emit({"type": "subagent_complete", "status": result["status"]})
        return result

    def checkpoint(self):
        with self.lock:
            return {
                identifier: {
                    "task": job["task"],
                    "result": job.get("result")
                    or (
                        job["future"].result()
                        if job.get("future") and job["future"].done()
                        else {
                            "status": "interrupted",
                            "summary": (
                                "Child interrupted before durable collection; no patch applied."
                            ),
                            "patch": "",
                        }
                    ),
                }
                for identifier, job in self.jobs.items()
            }

    def restore(self, state):
        with self.lock:
            if self.jobs:
                raise RuntimeError("Restore requires a fresh subagent manager")
            if not isinstance(state, dict):
                raise TypeError("Invalid subagent checkpoint")
            for identifier, job in state.items():
                if (
                    not isinstance(identifier, str)
                    or not isinstance(job, dict)
                    or not isinstance(job.get("task"), str)
                    or not isinstance(job.get("result"), dict)
                    or not {"status", "summary", "patch"} <= job["result"].keys()
                    or any(
                        not isinstance(job["result"][key], str)
                        for key in ("status", "summary", "patch")
                    )
                ):
                    raise ValueError("Invalid subagent checkpoint entry")
            self.jobs = json.loads(json.dumps(state))

    def close(self):
        with self.lock:
            self.stopping.set()
        # Do not cancel queued futures: each owns a fork that its finally block must close.
        self.pool.shutdown(wait=True, cancel_futures=False)

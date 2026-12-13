import json
import time
from copy import deepcopy
from threading import Event, Thread

import pytest

from loola_agent.agent.budget import BudgetExhausted, OutputBudget
from loola_agent.agent.subagents import SubagentManager
from loola_agent.config import ExperimentConfig


class Sandbox:
    def __init__(self, state=None):
        self.state = list(state or [])
        self.children = []
        self.snapshots = {}
        self.restores = 0
        self.closed = False
        self.artifacts = {}
        self.executions = 0
        self.fail = None

    def fork(self):
        child = Sandbox(self.state)
        child.fail = self.fail
        self.children.append(child)
        return child

    def execute(self, command, remaining_seconds):
        self.executions += 1
        self.state.append(command)
        if self.fail == "raise":
            raise ValueError("internal execution failed after mutation")
        return {"exit_code": 1 if self.fail == "nonzero" else 0}

    def snapshot(self):
        identifier = f"snapshot-{len(self.snapshots)}"
        self.snapshots[identifier] = list(self.state)
        return identifier

    def restore_snapshot(self, identifier):
        self.state = list(self.snapshots[identifier])
        self.restores += 1

    def remove_snapshot(self, identifier):
        self.snapshots.pop(identifier)

    def patch(self):
        return "child patch" if self.state else ""

    def close(self):
        self.closed = True

    def save_artifact(self, name, text):
        self.artifacts[name] = text
        return "/tmp/loola-artifacts/" + name


def response(calls=None, content="Done", reason=None):
    return {
        "choices": [
            {
                "finish_reason": reason or ("tool_calls" if calls else "stop"),
                "message": {
                    "role": "assistant",
                    "content": content,
                    **({"tool_calls": calls} if calls else {}),
                },
            }
        ]
    }


def call(identifier="tool-1", command="edit"):
    return {
        "id": identifier,
        "type": "function",
        "function": {"name": "bash", "arguments": json.dumps({"command": command})},
    }


def config(**flags):
    return ExperimentConfig.model_validate({"features": {"subagents": True, **flags}})


def manager(request, sandbox=None, cfg=None, events=None):
    return SubagentManager(
        cfg or config(),
        sandbox or Sandbox(),
        request,
        events.append if events is not None else lambda event: None,
        time.monotonic() + 30,
    )


def spawn(m):
    return m.dispatch("spawn_agent", {"task": "Inspect bug"})["agent_id"]


def collect(m, identifier):
    m.jobs[identifier]["future"].result(timeout=3)
    return m.dispatch("agent_result", {"agent_id": identifier})


def test_two_active_hard_cap_and_own_snapshot_cleanup():
    release = Event()
    entered = Event()

    def request(*args, **kwargs):
        entered.set()
        assert release.wait(3)
        return response()

    parent = Sandbox(["parent modification"])
    m = manager(request, parent)
    try:
        first, second = spawn(m), spawn(m)
        assert entered.wait(1)
        assert m.dispatch("spawn_agent", {"task": "third"})["error"]["code"] == "subagent_limit"
        assert len(parent.children) == 2
        assert parent.children[0] is not parent.children[1]
        parent.state.append("parent changed later")
        assert parent.children[0].state == ["parent modification"]
        release.set()
        assert collect(m, first)["status"] == "finished"
        assert collect(m, second)["status"] == "finished"
    finally:
        release.set()
        m.close()
    assert all(child.closed for child in parent.children)


def test_shared_gateway_budget_and_no_recursive_tools():
    budget = OutputBudget(limit=100)
    observed = []

    def request(messages, tools, max_output_tokens, **kwargs):
        observed.append((deepcopy(messages), deepcopy(tools), kwargs))
        claim = budget.claim(max_output_tokens)
        budget.settle(claim, {"completion_tokens": 10})
        return response()

    m = manager(request)
    try:
        assert collect(m, spawn(m))["status"] == "finished"
        assert collect(m, spawn(m))["status"] == "finished"
    finally:
        m.close()
    assert budget.spent == 20
    assert budget.pending == 0
    assert all(row[2]["purpose"].startswith("subagent:") for row in observed)
    assert all("spawn_agent" not in {t["function"]["name"] for t in row[1]} for row in observed)


def test_patch_artifact_explicit_and_parent_changes_never_automatically_applied():
    responses = iter([response([call()]), response()])
    parent = Sandbox()
    m = manager(lambda *args, **kwargs: next(responses), parent)
    try:
        identifier = spawn(m)
        result = collect(m, identifier)
        assert "patch" not in result
        assert result["patch_artifact"].endswith(".patch")
        assert "Review" in result["patch_instructions"]
        assert parent.state == []
        assert list(parent.artifacts.values()) == ["child patch"]
        assert m.dispatch("agent_result", {"agent_id": identifier}) == result
    finally:
        m.close()


def test_interrupted_checkpoint_restore_never_replays_child():
    release = Event()

    def request(*args, **kwargs):
        assert release.wait(3)
        return response()

    m = manager(request)
    restored = manager(lambda *args, **kwargs: pytest.fail("must not restart child"))
    try:
        identifier = spawn(m)
        checkpoint = m.checkpoint()
        restored.restore(checkpoint)
        result = restored.dispatch("agent_result", {"agent_id": identifier})
        assert result["status"] == "interrupted"
        assert "patch_artifact" not in result
        assert restored.sandbox.children == []
        checkpoint[identifier]["result"]["summary"] = "external mutation"
        assert restored.checkpoint()[identifier]["result"]["summary"] != "external mutation"
    finally:
        release.set()
        m.close()
        restored.close()


@pytest.mark.parametrize("failure", ["raise", "nonzero"])
def test_mutating_errors_rollback_including_internal_valueerror(failure):
    parent = Sandbox()
    parent.fail = failure
    responses = iter([response([call()]), response()])
    events = []
    m = manager(
        lambda *args, **kwargs: next(responses),
        parent,
        cfg=config(checkpointing=True),
        events=events,
    )
    try:
        result = collect(m, spawn(m))
    finally:
        m.close()
    child = parent.children[0]
    assert child.state == []
    assert child.restores == 1
    assert child.closed
    assert child.snapshots == {}
    if failure == "raise":
        assert result["status"] == "incomplete"
    else:
        assert result["status"] == "finished"
        assert next(e for e in events if e["type"] == "subagent_tool")["result"]["state_restored"]


def test_duplicate_call_receipt_prevents_reexecution_and_conflict_is_model_error():
    responses = iter(
        [response([call()]), response([call()]), response([call(command="other")]), response()]
    )
    events = []
    parent = Sandbox()
    m = manager(lambda *args, **kwargs: next(responses), parent, events=events)
    try:
        assert collect(m, spawn(m))["status"] == "finished"
    finally:
        m.close()
    assert parent.children[0].executions == 1
    results = [e["result"] for e in events if e["type"] == "subagent_tool"]
    assert results[0] == results[1]
    assert results[2]["error"]["code"] == "tool_id_conflict"


def test_duplicate_ids_within_response_rejected_before_any_execution():
    parent = Sandbox()
    m = manager(lambda *args, **kwargs: response([call(), call()]), parent)
    try:
        assert collect(m, spawn(m))["status"] == "protocol_error"
    finally:
        m.close()
    assert parent.children[0].executions == 0


def test_child_context_fifo_uses_its_own_schemas():
    responses = iter([response([call(str(i))]) for i in range(5)] + [response()])
    counts, prompts, events = [], [], []

    def request(messages, tools, *args, **kwargs):
        prompts.append(deepcopy(messages))
        return next(responses)

    def count_tokens(messages, tools, remaining_seconds):
        counts.append(deepcopy(tools))
        return len(messages) * 100

    request.count_tokens = count_tokens
    cfg = config().model_copy(
        update={
            "model": config().model.model_copy(
                update={"context_window": 1000, "max_output_tokens": 100}
            )
        }
    )
    m = manager(request, cfg=cfg, events=events)
    try:
        assert collect(m, spawn(m))["status"] == "finished"
    finally:
        m.close()
    assert any(event["type"] == "context_drop" for event in events)
    assert max(len(prompt) for prompt in prompts) <= 6
    assert all(
        "spawn_agent" not in {tool["function"]["name"] for tool in tools} for tools in counts
    )
    assert all(prompt[:2] == prompts[0][:2] for prompt in prompts)


def test_close_stops_after_inflight_request_and_settles_before_return():
    started, release, closed = Event(), Event(), Event()
    parent = Sandbox()

    def request(*args, **kwargs):
        started.set()
        assert release.wait(3)
        return response([call()])

    m = manager(request, parent)
    identifier = spawn(m)
    assert started.wait(1)

    def close():
        m.close()
        closed.set()

    thread = Thread(target=close)
    thread.start()
    assert m.stopping.wait(1)
    assert not closed.is_set()
    assert m.dispatch("spawn_agent", {"task": "late"})["error"]["code"] == "subagents_stopped"
    release.set()
    thread.join(timeout=3)
    assert closed.is_set()
    assert parent.children[0].executions == 0
    assert parent.children[0].closed
    assert collect(m, identifier)["status"] == "cancelled"


def test_budget_exhaustion_is_explicit_and_cleans_up():
    def request(*args, **kwargs):
        raise BudgetExhausted("exhausted")

    m = manager(request)
    try:
        assert collect(m, spawn(m))["status"] == "output_budget"
        assert m.sandbox.children[0].closed
    finally:
        m.close()


def test_child_raw_tool_markup_is_recovered_not_reported_as_finished():
    replies = iter(
        [
            response(content="<tool_call><function=bash>bad</function></tool_call>"),
            response(content="Incomplete: no command was executed."),
        ]
    )
    seen = []

    def request(messages, *args, **kwargs):
        seen.append(deepcopy(messages))
        return next(replies)

    m = manager(request)
    try:
        identifier = spawn(m)
        result = collect(m, identifier)
        assert result["status"] == "finished"
        assert result["summary"] == "Incomplete: no command was executed."
        assert len(seen) == 2
        assert m.sandbox.children[0].executions == 0
    finally:
        m.close()

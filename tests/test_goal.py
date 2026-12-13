import json
from copy import deepcopy
from types import SimpleNamespace

import pytest

from loola_agent.agent.goal import GoalGate, future_plan_only, validation_evidence
from loola_agent.agent.loop import run_loop
from loola_agent.config import ExperimentConfig, GoalConfig


class Sandbox:
    def __init__(self):
        self.diff = ""
        self.commands = []

    def execute(self, command, remaining):
        self.commands.append(command)
        if command == "edit-source":
            self.diff = "actual patch"
        return {
            "exit_code": 0,
            "output": "3 passed in 0.1s" if command == "pytest tests/test_x.py" else "ok",
        }

    def patch(self):
        return self.diff


class Client:
    def __init__(self, replies):
        self.replies = iter(replies)
        self.requests = []

    def count_tokens(self, *args):
        return 100

    def complete(self, messages, tools, seed, remaining, **kwargs):
        self.requests.append(deepcopy(messages))
        message = next(self.replies)
        return (
            {
                "choices": [
                    {
                        "message": {"role": "assistant", **message},
                        "finish_reason": "tool_calls" if message.get("tool_calls") else "stop",
                    }
                ],
                "usage": {"completion_tokens": 2},
            },
            0.01,
            1,
        )


def call(identifier, command):
    return {
        "tool_calls": [
            {
                "id": identifier,
                "type": "function",
                "function": {"name": "bash", "arguments": json.dumps({"command": command})},
            }
        ]
    }


def run(replies, **overrides):
    config = ExperimentConfig(
        features={"goal_mode": True, "token_budget": True},
        budget={"output_tokens": 100, "final_answer_reserve": 10},
        **overrides,
    )
    client = Client(replies)
    sandbox = Sandbox()
    events = []
    status = run_loop(
        SimpleNamespace(problem_statement="Fix bug"), config, client, sandbox, events.append
    )
    return status, client, sandbox, events


def test_planner_final_resumes_with_same_budget_then_real_patch_and_tests_finish():
    status, client, sandbox, events = run(
        [
            {"content": "I'll start by exploring the repository."},
            call("edit", "edit-source"),
            call("test", "pytest tests/test_x.py"),
            {"content": "Fixed the bug; the selected tests passed."},
        ]
    )
    assert status == "finished"
    assert sandbox.commands == ["edit-source", "pytest tests/test_x.py"]
    assert "original goal" in client.requests[1][-1]["content"].lower()
    assert events[-1]["spent"] == 8
    decisions = [e["decision"] for e in events if e["type"] == "goal_decision"]
    assert decisions == ["continue", "accept"]


def test_repeated_no_action_finals_stop_goal_incomplete_with_bounded_budget():
    status, client, _, events = run([{"content": "All done."}] * 3)
    assert status == "goal_incomplete"
    assert len(client.requests) == 2
    assert events[-1]["spent"] == 4


def test_successful_read_only_command_does_not_count_as_mutation():
    status, _, sandbox, _ = run(
        [call("read", "ls"), {"content": "Fixed."}, {"content": "Fixed."}, {"content": "Fixed."}]
    )
    assert sandbox.diff == ""
    assert status == "goal_incomplete"


def test_self_claimed_test_success_without_test_receipt_is_not_evidence():
    status, _, _, _ = run(
        [
            call("edit", "edit-source"),
            {"content": "All tests pass."},
            {"content": "All tests pass."},
            {"content": "All tests pass."},
        ]
    )
    assert status == "goal_incomplete"


def test_refusal_does_not_auto_resume():
    status, client, _, _ = run([{"content": "No.", "refusal": "No."}])
    assert status == "refused" and len(client.requests) == 1


def test_validation_bound_to_actual_patch_and_state_survives_restore():
    gate = GoalGate("Fix bug", GoalConfig())
    gate.observe("test", "bash", {}, {"exit_code": 0}, validated_patch="patch-v1")
    gate.observe("edit", "write", {}, {"isError": False})
    assert gate.assess("Done.", "patch-v2")["decision"] == "continue"
    restored = GoalGate("Fix bug", GoalConfig())
    restored.restore(gate.checkpoint())
    assert restored.checkpoint() == gate.checkpoint()
    with pytest.raises(ValueError):
        GoalGate("Different objective", GoalConfig()).restore(gate.checkpoint())


def test_inspection_mode_accepts_observed_read_without_mutation_or_tests():
    gate = GoalGate("Inspect source", GoalConfig(mode="inspection"))
    gate.observe("read", "read", {"path": "source.py"}, {"isError": False})
    assert gate.assess("The function handles empty lists.", "")["decision"] == "accept"


def test_validation_does_not_trust_echo_or_masking_pipeline():
    result = {"exit_code": 0, "output": "3 passed in 0.1s"}
    for command in [
        "echo 'pytest 3 passed'",
        "pytest tests; echo 3 passed",
        "pytest tests || true",
        "pytest tests | tail -1",
    ]:
        assert not validation_evidence("bash", {"command": command}, result)
    assert validation_evidence("bash", {"command": "cd /testbed && python -m pytest tests"}, result)
    assert not validation_evidence(
        "bash", {"command": "pytest tests"}, {"exit_code": 0, "output": "1 failed, 3 passed"}
    )


def test_future_plan_classifier_does_not_reject_past_tense_report():
    assert future_plan_only("I'll start by inspecting the code.")
    assert not future_plan_only("I fixed the parser and ran its tests.")


def test_goal_text_in_task_does_not_enable_mode():
    client = Client([{"content": "Done."}])
    events = []
    status = run_loop(
        SimpleNamespace(problem_statement="/goal Fix bug"),
        ExperimentConfig(),
        client,
        Sandbox(),
        events.append,
    )
    assert status == "finished"
    assert not any(e["type"] == "goal_decision" for e in events)


@pytest.mark.parametrize(
    "arguments,enabled", [(["/goal"], True), (["prepare", "--goal"], True), (["prepare"], False)]
)
def test_explicit_goal_cli_prepares_new_run_without_changing_existing_run(
    tmp_path, monkeypatch, arguments, enabled
):
    import sys

    from loola_agent import cli
    from loola_agent.evaluation import dataset

    data = tmp_path / "data"
    data.mkdir()
    (data / "manifest.json").write_text('{"sha256":{}}')
    cfg = ExperimentConfig(dataset_dir=data, runs_dir=tmp_path / "runs")
    monkeypatch.setattr(ExperimentConfig, "load", classmethod(lambda cls, path: cfg))
    monkeypatch.setattr(cli, "load_tasks", lambda path: [SimpleNamespace(instance_id="case")])
    monkeypatch.setattr(dataset, "export_grading_dataset", lambda *args: None)
    monkeypatch.setattr(sys, "argv", ["loola", *arguments, "--limit", "1"])
    cli.main()
    manifest = json.loads(next((tmp_path / "runs").glob("*/manifest.json")).read_text())
    assert manifest["config"]["features"]["goal_mode"] is enabled
    assert cfg.features.goal_mode is False


@pytest.mark.parametrize(
    "command",
    [
        "python -m pytest tests/test-hyphenated.py",
        "python tests/runtests.py model_forms",
        "env PYTHONPATH=/testbed python -m pytest tests/test-hyphenated.py",
        "PYTHONPATH=/testbed python -m pytest tests/test-hyphenated.py",
        "python -m pytest tests/test-hyphenated.py 2>&1 | tail -5",
    ],
)
def test_test_receipt_pipeline_through_real_loop_allows_goal_final(command):
    class ValidationSandbox(Sandbox):
        def execute(self, text, remaining):
            result = super().execute(text, remaining)
            if text == command:
                result["output"] = "3 passed in 0.1s"
            return result

    client = Client(
        [
            {"content": "I'll start by inspecting the source."},
            call("edit", "edit-source"),
            call("test", command),
            {"content": "Fixed and verified by the selected tests."},
        ]
    )
    sandbox = ValidationSandbox()
    events = []
    config = ExperimentConfig(
        features={"goal_mode": True, "pipefail": True, "token_budget": True},
        budget={"output_tokens": 100, "final_answer_reserve": 10},
    )
    status = run_loop(
        SimpleNamespace(problem_statement="Fix bug"), config, client, sandbox, events.append
    )
    assert status == "finished"
    assert events[-1]["spent"] == 8
    assert [event["decision"] for event in events if event["type"] == "goal_decision"] == [
        "continue",
        "accept",
    ]


def test_goal_pipeline_requires_pipefail_and_cannot_disable_it():
    good = {"exit_code": 0, "output": "3 passed"}
    args = {"command": "python -m pytest tests | tail -5"}
    assert validation_evidence("bash", args, good, pipefail=True)
    assert not validation_evidence("bash", args, good, pipefail=False)
    assert not validation_evidence(
        "bash", {"command": "set +o pipefail; pytest tests | tail -5"}, good, pipefail=True
    )
    assert not validation_evidence(
        "bash", {"command": "pytest tests; echo 3 passed"}, good, pipefail=True
    )


def test_reserved_final_accepts_existing_goal_evidence_without_more_continuation():
    gate = GoalGate("Fix bug", GoalConfig())
    gate.observe("test", "bash", {}, {"exit_code": 0}, validated_patch="actual patch")
    assert (
        gate.assess("Fixed and tested.", "actual patch", allow_continue=False)["decision"]
        == "accept"
    )
    other = GoalGate("Fix bug", GoalConfig())
    assert other.assess("I'll start later.", "", allow_continue=False)["decision"] == "stop"
    assert other.state["continuations"] == 0

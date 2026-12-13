from types import SimpleNamespace

from loola_agent.agent.loop import run_loop
from loola_agent.config import ExperimentConfig


class Client:
    def __init__(self, responses):
        self.responses = iter(responses)
        self.requests = []

    def count_tokens(self, *args):
        return 100

    def complete(self, messages, tools, seed, remaining, **kwargs):
        self.requests.append(kwargs)
        message, finish, tokens = next(self.responses)
        return (
            {
                "choices": [{"message": {"role": "assistant", **message}, "finish_reason": finish}],
                "usage": {"completion_tokens": tokens},
            },
            0.01,
            1,
        )


class Sandbox:
    def __init__(self):
        self.commands = []

    def execute(self, command, remaining):
        self.commands.append(command)
        return {"exit_code": 0, "output": "ok"}


def run(responses, **config):
    client = Client(responses)
    sandbox = Sandbox()
    events = []
    status = run_loop(
        SimpleNamespace(problem_statement="fix"),
        ExperimentConfig(**config),
        client,
        sandbox,
        events.append,
    )
    return status, client, sandbox, events


def test_length_response_recovers_and_final_reason_is_recorded():
    status, client, _, events = run(
        [({"content": "partial"}, "length", 8), ({"content": "done"}, "stop", 2)],
        features={"recover_output_limit": True},
    )
    assert status == "finished"
    assert len(client.requests) == 2
    assert [e["finish_reason"] for e in events if e["type"] == "model"] == ["length", "stop"]


def test_token_budget_ignores_legacy_turn_limit_and_reserves_final():
    call = {
        "id": "a",
        "type": "function",
        "function": {"name": "bash", "arguments": '{"command":"pwd"}'},
    }
    status, client, sandbox, _ = run(
        [({"tool_calls": [call]}, "tool_calls", 8), ({"content": "unfinished"}, "stop", 2)],
        max_steps=1,
        model={"max_output_tokens": 8},
        features={"token_budget": True},
        budget={"output_tokens": 10, "final_answer_reserve": 2},
    )
    assert status == "finished"
    assert sandbox.commands == ["pwd"]
    assert client.requests[-1]["final"] is True
    assert client.requests[-1]["max_output_tokens"] == 2


def test_refusal_is_never_reprompted():
    assert run([({"content": "", "refusal": "no"}, "stop", 1)])[0] == "refused"


def test_duplicate_call_id_is_not_executed_twice():
    call = {
        "id": "a",
        "type": "function",
        "function": {"name": "bash", "arguments": '{"command":"pwd"}'},
    }
    status, _, sandbox, _ = run(
        [
            ({"tool_calls": [call]}, "tool_calls", 1),
            ({"tool_calls": [call]}, "tool_calls", 1),
            ({"content": "done"}, "stop", 1),
        ]
    )
    assert status == "finished"
    assert sandbox.commands == ["pwd"]


def test_uncertain_transport_retry_spends_separate_reservation():
    class Retrying(Client):
        def complete(self, messages, tools, seed, remaining, **kwargs):
            # First inference may have completed before connection failed.
            retry_limit = kwargs["on_uncertain_retry"]()
            assert retry_limit == 8
            return (
                {
                    "choices": [
                        {
                            "message": {"role": "assistant", "content": "done"},
                            "finish_reason": "stop",
                        }
                    ],
                    "usage": {"completion_tokens": 3},
                },
                0.1,
                2,
            )

    events = []
    status = run_loop(
        SimpleNamespace(problem_statement="fix"),
        ExperimentConfig(
            model={"max_output_tokens": 8},
            features={"token_budget": True},
            budget={"output_tokens": 20, "final_answer_reserve": 2},
        ),
        Retrying([]),
        Sandbox(),
        events.append,
    )
    assert status == "finished"
    assert events[-1]["type"] == "budget_final"
    assert events[-1]["spent"] == 11


def test_repeated_length_gets_final_no_tools_attempt():
    status, client, _, _ = run(
        [
            ({"content": "partial"}, "length", 2),
            ({"content": "partial"}, "length", 2),
            ({"content": "unfinished, no tests run"}, "stop", 2),
        ],
        features={"recover_output_limit": True},
        budget={"recovery_attempts": 1},
    )
    assert status == "finished"
    assert client.requests[-1]["final"] is True


def test_deadline_reserves_final_answer_and_does_not_start_more_commands(monkeypatch):
    from loola_agent.agent import loop

    clock = [0.0]
    monkeypatch.setattr(loop.time, "monotonic", lambda: clock[0])
    call = {
        "id": "late",
        "type": "function",
        "function": {"name": "bash", "arguments": '{"command":"sleep 100"}'},
    }

    class Slow(Client):
        def complete(self, *args, **kwargs):
            response = super().complete(*args, **kwargs)
            clock[0] = 37.0
            return response

    client = Slow(
        [
            ({"tool_calls": [call]}, "tool_calls", 1),
            ({"content": "Incomplete: no commands executed"}, "stop", 1),
        ]
    )
    sandbox = Sandbox()
    events = []
    status = run_loop(
        SimpleNamespace(problem_statement="fix"),
        ExperimentConfig(timeout_seconds=40, features={"recover_output_limit": True}),
        client,
        sandbox,
        events.append,
    )
    assert status == "finished"
    assert sandbox.commands == []
    assert client.requests[-1]["final"]
    final = next(event for event in events if event["type"] == "final_answer")
    assert final["forced_finalization"] and not final["fallback"]


def test_unavailable_model_preserves_honest_deterministic_final():
    import pytest

    class Broken(Client):
        def complete(self, *args, **kwargs):
            raise TimeoutError("no service")

    events = []
    with pytest.raises(TimeoutError):
        run_loop(
            SimpleNamespace(problem_statement="fix"),
            ExperimentConfig(),
            Broken([]),
            Sandbox(),
            events.append,
        )
    final = next(event for event in events if event["type"] == "final_answer")
    assert final["fallback"]
    assert final["status"] == "timeout"
    assert not final["quality_verified"]
    assert "0 tool calls" in final["content"]


def test_dispatch_does_not_drain_recorded_assistant_tool_calls():
    from copy import deepcopy

    calls = [
        {
            "id": "a",
            "type": "function",
            "function": {"name": "bash", "arguments": '{"command":"pwd"}'},
        },
        {
            "id": "b",
            "type": "function",
            "function": {"name": "bash", "arguments": '{"command":"ls"}'},
        },
    ]
    expected = deepcopy(calls)

    class Inspecting(Client):
        def complete(self, messages, *args, **kwargs):
            if self.requests:
                assert messages[2]["tool_calls"] == expected
                assert [m["tool_call_id"] for m in messages[3:]] == ["a", "b"]
            return super().complete(messages, *args, **kwargs)

    client = Inspecting(
        [({"tool_calls": calls}, "tool_calls", 1), ({"content": "done"}, "stop", 1)]
    )
    status = run_loop(
        SimpleNamespace(problem_statement="fix"),
        ExperimentConfig(),
        client,
        Sandbox(),
        lambda event: None,
    )
    assert status == "finished"
    assert calls == expected


def test_dynamic_prompt_defers_available_tools_to_registry():
    class Inspecting(Client):
        def complete(self, messages, tools, *args, **kwargs):
            system = messages[0]["content"]
            assert "Use the bash tool" not in system
            assert "Only call tool names present in the provided schemas" in system
            assert "Do not call bash, read, edit, write" not in system
            return super().complete(messages, tools, *args, **kwargs)

    client = Inspecting([({"content": "done"}, "stop", 1)])
    assert (
        run_loop(
            SimpleNamespace(problem_statement="fix"),
            ExperimentConfig(features={"dynamic_loading": True}),
            client,
            Sandbox(),
            lambda event: None,
        )
        == "finished"
    )


def test_invalid_direct_tool_does_not_trigger_checkpoint():
    from loola_agent.tools.registry import ToolRegistry

    registry = ToolRegistry(ExperimentConfig(features={"dynamic_loading": True}), Sandbox())
    assert not registry.is_mutating("unknown_wire_name", {"command": "pwd"})
    assert registry.is_mutating("invoke_tool", {"name": "bash", "arguments": {"command": "pwd"}})


def test_raw_tool_markup_stop_is_repaired_not_executed_or_finalized():
    raw = "<tool_call>\n<parameter=invoke_tool>\n<parameter=arguments>\n</function>\n</tool_call>"
    status, client, sandbox, events = run(
        [
            ({"content": raw}, "stop", 2),
            ({"content": "Incomplete: tool call could not be made."}, "stop", 2),
        ]
    )
    assert status == "finished" and len(client.requests) == 2
    assert not sandbox.commands
    assert (
        next(e for e in events if e["type"] == "protocol_recovery")["reason"]
        == "unparsed_tool_markup"
    )


def test_markup_in_honest_prose_remains_a_valid_final_answer():
    from loola_agent.agent.loop import unparsed_tool_markup

    assert unparsed_tool_markup("```xml\n<tool_call>bad</tool_call>\n```")
    assert unparsed_tool_markup("<function=bash>unfinished")
    assert not unparsed_tool_markup("The parser rejected `<tool_call>`. No command ran.")
    assert not unparsed_tool_markup(
        "```xml\n<tool_call>bad</tool_call>\n```\nThis is the failing example."
    )

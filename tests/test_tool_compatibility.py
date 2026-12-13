import copy

import pytest

from loola_agent.config import ExperimentConfig
from loola_agent.tools.registry import ToolRegistry


class Sandbox:
    def __init__(self):
        self.calls = []

    def invoke_pi(self, name, args, **kwargs):
        self.calls.append((name, args))
        return {"isError": False}


def registry(enabled=True):
    events = []
    config = ExperimentConfig(
        features={"pi_tools": True, "dynamic_loading": True, "tool_compatibility": enabled}
    )
    result = ToolRegistry(config, Sandbox(), events.append)
    return result, events


def test_case_alias_and_read_arguments_are_lossless_and_logged():
    r, events = registry()
    args = {"file_path": "src/example.py", "offset": "2", "limit": "30"}
    original = copy.deepcopy(args)
    assert not r.dispatch("Read", args)["isError"]
    assert args == original
    assert r.sandbox.calls == [("read", {"path": "src/example.py", "offset": 2, "limit": 30})]
    assert events[-1]["type"] == "tool_normalization"
    assert len(events[-1]["changes"]) == 4


@pytest.mark.parametrize(
    "tool,args",
    [
        ("Bash", {"command": "true"}),
        ("Write", {"file_path": "a", "content": "x"}),
        ("Edit", {"file_path": "a", "edits": [{"oldText": "x", "newText": "y"}]}),
    ],
)
def test_mutating_aliases_are_checkpointed_before_dispatch(tool, args):
    r, _ = registry()
    assert r.is_mutating(tool, args)
    assert r.sandbox.calls == []
    assert not r.dispatch(tool, args)["isError"]
    assert len(r.sandbox.calls) == 1


def test_conflicting_paths_are_rejected_before_mutation():
    r, events = registry()
    args = {"file_path": "a", "path": "b", "content": "x"}
    assert not r.is_mutating("Write", args)
    result = r.dispatch("Write", args)
    assert result["error"]["code"] == "argument_conflict"
    assert not r.sandbox.calls
    assert events[-1]["type"] == "tool_normalization_rejected"


@pytest.mark.parametrize("number", ["01", "0", "-1", " 2", "2.0", "99999999999999999999999"])
def test_non_lossless_or_nonpositive_numeric_strings_are_not_coerced(number):
    r, _ = registry()
    result = r.dispatch("Read", {"path": "a", "limit": number})
    assert result["error"]["code"] == "invalid_arguments"
    assert "$.limit" in result["error"]["message"]
    assert not r.sandbox.calls


def test_validation_reports_required_names_types_and_field_path():
    r, _ = registry()
    result = r.dispatch("Read", {"limit": 10})
    message = result["error"]["message"]
    assert "$.path" in message and "path:string" in message
    assert len(message) <= 1100
    assert not r.sandbox.calls


def test_case_alias_cannot_bypass_dynamic_loading_gate_even_after_load():
    r, _ = registry()
    before = r.schemas
    for tool in ("Grep", "Glob", "grep"):
        result = r.dispatch(tool, {"pattern": "x"})
        assert result["error"]["code"] == "unknown_tool"
        assert "load_tool" in result["error"]["message"]
        assert "invoke_tool" in result["error"]["message"]
    assert not r.sandbox.calls
    r.dispatch("load_tool", {"name": "grep"})
    assert r.dispatch("Grep", {"pattern": "x"})["isError"]
    assert not r.dispatch("invoke_tool", {"name": "grep", "arguments": {"pattern": "x"}})["isError"]
    assert r.schemas == before


def test_invalid_mutating_arguments_do_not_trigger_execution_or_checkpoint():
    r, _ = registry()
    assert not r.is_mutating("Write", {"file_path": "a"})
    assert r.dispatch("Write", {"file_path": "a"})["error"]["code"] == "invalid_arguments"
    assert not r.sandbox.calls


def test_flag_off_preserves_original_unknown_case_behavior():
    r, events = registry(False)
    assert not r.is_mutating("Bash", {"command": "true"})
    assert r.dispatch("Bash", {"command": "true"})["error"]["code"] == "unknown_tool"
    assert r.dispatch("read", {"file_path": "a"})["error"]["code"] == "invalid_arguments"
    assert not r.sandbox.calls and not events

import json

import pytest

from loola_agent.config import ExperimentConfig
from loola_agent.tools.registry import ToolRegistry


class Sandbox:
    def __init__(self):
        self.calls = []

    def invoke_pi(self, name, args, **kwargs):
        self.calls.append((name, args))
        return {"isError": False}


def registry(strict=True):
    return ToolRegistry(
        ExperimentConfig(
            features={"pi_tools": True, "dynamic_loading": True, "strict_tool_calls": strict}
        ),
        Sandbox(),
    )


def test_strict_meta_uses_stable_json_string_and_catalog_name_enum():
    r = registry()
    before = r.schemas
    functions = {t["function"]["name"]: t["function"] for t in before}
    assert (
        functions["invoke_tool"]["parameters"]["properties"]["arguments_json"]["type"] == "string"
    )
    assert functions["invoke_tool"]["parameters"]["properties"]["name"]["enum"] == sorted(r.catalog)
    r.dispatch("load_tool", {"name": "grep"})
    assert not r.dispatch("invoke_tool", {"name": "grep", "arguments_json": '{"pattern":"abc"}'})[
        "isError"
    ]
    assert r.sandbox.calls == [("grep", {"pattern": "abc"})]
    assert r.schemas == before


@pytest.mark.parametrize("encoded", ["{bad", "[]", "null", '"abc"', "3"])
def test_strict_meta_rejects_bad_json_and_nonobjects_before_execution(encoded):
    r = registry()
    args = {"name": "bash", "arguments_json": encoded}
    assert not r.is_mutating("invoke_tool", args)
    assert r.dispatch("invoke_tool", args)["error"]["code"] == "invalid_arguments"
    assert not r.sandbox.calls


def test_strict_meta_validates_underlying_schema_and_checkpoints_mutations():
    r = registry()
    bad = {"name": "write", "arguments_json": json.dumps({"path": "a"})}
    assert not r.is_mutating("invoke_tool", bad)
    assert r.dispatch("invoke_tool", bad)["isError"]
    good = {"name": "write", "arguments_json": json.dumps({"path": "a", "content": "b"})}
    assert r.is_mutating("invoke_tool", good)
    assert not r.dispatch("invoke_tool", good)["isError"]
    assert len(r.sandbox.calls) == 1


def test_strict_meta_cannot_bypass_load_gate_or_guess_mcp_names():
    r = registry()
    assert (
        r.dispatch("invoke_tool", {"name": "grep", "arguments_json": '{"pattern":"x"}'})["error"][
            "code"
        ]
        == "tool_not_loaded"
    )
    assert r.dispatch(
        "invoke_tool", {"name": "mcp__local__bash", "arguments_json": '{"command":"true"}'}
    )["isError"]
    assert not r.sandbox.calls


def test_non_strict_keeps_original_object_contract():
    r = registry(False)
    assert not r.dispatch("invoke_tool", {"name": "bash", "arguments": {"command": "true"}})[
        "isError"
    ]
    assert r.dispatch("invoke_tool", {"name": "bash", "arguments_json": '{"command":"true"}'})[
        "isError"
    ]

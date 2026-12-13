import copy

import pytest

from loola_agent.config import ExperimentConfig
from loola_agent.tools.registry import ToolRegistry


class Sandbox:
    def __init__(self):
        self.calls = []

    def invoke_pi(self, name, args, **kwargs):
        self.calls.append((name, args, kwargs))
        return {"isError": False, "content": [{"type": "text", "text": "ok"}]}

    def execute(self, command, remaining_seconds):
        self.calls.append(command)
        return {"exit_code": 0}


def registry(**flags):
    config = ExperimentConfig.model_validate(
        {"features": {"dynamic_loading": True, "pi_tools": True, "skills": True, **flags}}
    )
    return ToolRegistry(config, Sandbox())


def test_loading_preserves_wire_prefix_and_requires_schema():
    r = registry()
    before = copy.deepcopy(r.schemas)
    assert {"bash", "read", "edit", "write"} <= r.loaded_tools
    assert {"bash", "read", "edit", "write"} <= {t["function"]["name"] for t in r.schemas}
    assert r.dispatch("read", {"path": "a"})["isError"] is False
    r.sandbox.calls.clear()
    assert r.dispatch("invoke_tool", {"name": "grep", "arguments": {"pattern": "a"}})["isError"]
    assert not r.sandbox.calls
    r.dispatch("load_tool", {"name": "grep"})
    assert r.dispatch("invoke_tool", {"name": "grep", "arguments": {}})["isError"]
    assert not r.sandbox.calls
    r.dispatch("invoke_tool", {"name": "grep", "arguments": {"pattern": "a"}})
    assert len(r.sandbox.calls) == 1
    assert before == r.schemas
    assert r.dispatch("grep", {"pattern": "a"})["isError"]


def test_skill_load_and_versioned_resume():
    r = registry()
    before = r.schemas
    result = r.dispatch("load_skill", {"name": "precise_editing"})
    assert result["skill"]["instructions"]
    assert "edit" in r.loaded_tools
    restored = registry()
    restored.restore(r.checkpoint())
    assert restored.loaded_skills == {"precise_editing"}
    assert restored.loaded_tools == r.loaded_tools
    assert before == r.schemas
    restored.skills["precise_editing"]["instructions"] += " changed"
    with pytest.raises(ValueError, match="version mismatch"):
        restored.restore(r.checkpoint())


def test_static_and_dynamic_share_tool_capability_and_mutation_policy():
    lazy, eager = registry(), registry(dynamic_loading=False)
    assert lazy.catalog == eager.catalog
    assert eager.is_mutating("bash", {"command": "true"})
    assert lazy.is_mutating("invoke_tool", {"name": "edit"})
    assert not lazy.is_mutating("invoke_tool", {"name": "read"})
    assert eager.dispatch("read", {"path": "file"})["isError"] is False


def test_skill_with_bash_only_reports_fallback_and_bad_args_are_model_errors():
    r = registry(pi_tools=False)
    result = r.dispatch("load_skill", {"name": "precise_editing"})
    assert result["unavailable_tools"] == ["read", "edit", "write"]
    assert "bash" in r.loaded_tools
    for args in [None, [], {"name": 123}, {"name": "bash", "extra": 1}]:
        assert r.dispatch("load_tool", args)["error"]["code"] == "invalid_arguments"


def test_strict_wire_schemas_closed_and_fixed_with_serialized_meta_arguments():
    r = registry(strict_tool_calls=True)
    before = r.schemas
    functions = {tool["function"]["name"]: tool["function"] for tool in before}
    assert all(f["strict"] is True for f in functions.values())
    assert functions["read"]["parameters"]["additionalProperties"] is False
    assert (
        functions["edit"]["parameters"]["properties"]["edits"]["items"]["additionalProperties"]
        is False
    )
    assert (
        functions["invoke_tool"]["parameters"]["properties"]["arguments_json"]["type"] == "string"
    )
    r.dispatch("load_tool", {"name": "grep"})
    assert r.schemas == before
    assert r.dispatch("read", {"path": "a", "file_path": "b"})["isError"]
    assert not r.sandbox.calls

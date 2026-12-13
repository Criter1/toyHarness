import copy
import json

import pytest

from loola_agent.config import ExperimentConfig
from loola_agent.tools.registry import ToolRegistry


class Sandbox:
    def execute(self, *args):
        return {"exit_code": 0}


def registry(tmp_path, skill=None, **flags):
    if skill is not None:
        (tmp_path / "skill.json").write_text(json.dumps(skill))
    config = ExperimentConfig.model_validate(
        {
            "features": {"dynamic_loading": True, "skills": True, **flags},
            "tools": {"skills_dir": str(tmp_path)},
        }
    )
    return ToolRegistry(config, Sandbox())


def valid_skill():
    return {
        "name": "workflow",
        "description": "Inspect files",
        "instructions": "Use bash",
        "tools": ["bash"],
    }


@pytest.mark.parametrize(
    "change",
    [
        {"name": []},
        {"description": 12},
        {"tools": "bash"},
        {"tools": ["bash", "bash"]},
        {"tools": [{}]},
    ],
)
def test_malformed_skill_rejected_at_startup(tmp_path, change):
    entry = valid_skill() | change
    with pytest.raises(ValueError, match="manifest"):
        registry(tmp_path, entry)


@pytest.mark.parametrize("truncation", [True, False])
def test_metadata_size_checked_without_corrupting_json_schemas(tmp_path, truncation):
    entry = valid_skill() | {"instructions": "界" * 6000}
    with pytest.raises(ValueError, match="byte limit"):
        registry(tmp_path, entry, tool_output_truncation=truncation)


def test_loaded_state_and_prefix_survive_reload_and_restore(tmp_path):
    r = registry(tmp_path, valid_skill())
    prefix = (r.schemas, r.system_instructions)
    first = r.dispatch("load_skill", {"name": "workflow"})
    state = r.checkpoint()
    assert len(json.dumps(first, ensure_ascii=False).encode()) <= 16384
    # Simulate losing all tool bodies from model context, then explicitly rehydrate.
    restored = registry(tmp_path)
    restored.restore(state)
    assert restored.dispatch("load_skill", {"name": "workflow"}) == first
    assert (restored.schemas, restored.system_instructions) == prefix
    copy_schema = restored.schemas
    copy_schema[0]["function"]["description"] = "external mutation"
    assert restored.schemas == prefix[0]


def test_restore_rejects_missing_dependency_atomically(tmp_path):
    r = registry(tmp_path, valid_skill())
    r.dispatch("load_skill", {"name": "workflow"})
    before = r.checkpoint()
    broken = copy.deepcopy(before)
    broken["tools"] = {}
    with pytest.raises(ValueError, match="dependencies"):
        r.restore(broken)
    assert r.checkpoint() == before
    for malformed in [[], {}, {"tools": [], "skills": {}}]:
        with pytest.raises(ValueError):
            r.restore(malformed)
    assert r.checkpoint() == before


def test_subagent_wire_schema_static_and_dispatch_validates_before_manager(tmp_path):
    r = registry(tmp_path, subagents=True)
    prefix = r.schemas
    assert {"spawn_agent", "agent_result"} <= {s["function"]["name"] for s in prefix}
    assert (
        r.dispatch("spawn_agent", {"task": "inspect"})["error"]["code"] == "subagents_unavailable"
    )
    assert not r.is_mutating("spawn_agent", {})
    assert not r.is_mutating("agent_result", {})

    class Manager:
        def __init__(self):
            self.calls = []

        def dispatch(self, name, args, remaining_seconds):
            self.calls.append((name, args, remaining_seconds))
            return {"status": "running"}

    r.subagent_manager = Manager()
    assert r.dispatch("spawn_agent", {"task": ""})["isError"]
    assert not r.subagent_manager.calls
    assert r.dispatch("spawn_agent", {"task": "inspect"}, 20) == {"status": "running"}
    assert r.subagent_manager.calls == [("spawn_agent", {"task": "inspect"}, 20)]
    assert r.schemas == prefix
    assert registry(tmp_path).dispatch("spawn_agent", {"task": "inspect"})["isError"]

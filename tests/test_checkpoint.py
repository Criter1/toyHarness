from loola_agent.sandbox.checkpoint import Checkpoints


class Sandbox:
    def __init__(self):
        self.value = 0
        self.images = {}
        self.initial_commit = "base"
        self.serial = 0

    def snapshot(self):
        self.serial += 1
        name = str(self.serial)
        self.images[name] = self.value
        return name

    def restore_snapshot(self, name):
        self.value = self.images[name]

    def remove_snapshot(self, name):
        self.images.pop(name, None)


def test_failed_side_effect_rolls_back_and_receipt_prevents_repeat(tmp_path):
    sandbox = Sandbox()
    events = []
    manager = Checkpoints(sandbox, tmp_path / "checkpoint.json", events.append)
    calls = []

    def command():
        calls.append(1)
        sandbox.value = 42
        return {"exit_code": 1}

    result = manager.execute("call", command, {"messages": []})
    assert sandbox.value == 0
    assert result["state_restored"]
    assert manager.execute("call", command, {}) == result
    assert len(calls) == 1
    assert len(sandbox.images) == 1


def test_crash_after_intent_restores_saved_filesystem(tmp_path):
    sandbox = Sandbox()
    path = tmp_path / "checkpoint.json"
    manager = Checkpoints(sandbox, path, lambda e: None)
    manager.persist({"messages": ["before"]})
    manager.state["pending"] = "uncertain"
    manager.save()
    sandbox.value = 999
    restored = Checkpoints(sandbox, path, lambda e: None)
    assert restored.recover() == {"messages": ["before"]}
    assert sandbox.value == 0


def test_receipt_never_published_with_pre_operation_image(tmp_path):
    import json

    sandbox = Sandbox()
    path = tmp_path / "checkpoint.json"
    manager = Checkpoints(sandbox, path, lambda event: None)
    original_snapshot = sandbox.snapshot
    snapshots = 0

    def snapshot():
        nonlocal snapshots
        snapshots += 1
        if snapshots == 2:
            # A budget update at the post-command snapshot boundary must not
            # acknowledge a receipt whose corresponding filesystem isn't durable.
            manager.note_budget({"spent": 7})
            saved = json.loads(path.read_text())
            assert "mutation" not in saved["receipts"]
            assert sandbox.images[saved["image"]] == 0
        return original_snapshot()

    sandbox.snapshot = snapshot

    def command():
        sandbox.value = 42
        return {"exit_code": 0}

    manager.execute("mutation", command, {"messages": []})
    saved = json.loads(path.read_text())
    assert "mutation" in saved["receipts"]
    assert sandbox.images[saved["image"]] == 42


def test_delayed_budget_flush_uses_latest_atomic_snapshot(tmp_path):
    sandbox = Sandbox()
    manager = Checkpoints(sandbox, tmp_path / "checkpoint.json", lambda event: None)
    manager.persist({"messages": [], "budget": {"spent": 0}})
    manager.budget_provider = lambda: {"spent": 100, "pending": 5}
    manager.note_budget({"spent": 10, "pending": 0})
    assert manager.state["runtime"]["budget"] == {"spent": 100, "pending": 5}

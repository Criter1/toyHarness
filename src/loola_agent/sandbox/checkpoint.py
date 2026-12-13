"""Whole-container filesystem transactions with durable intent and receipts.

No network, bind mounts or host services are available to task containers. Process
state is deliberately not resumed: restoration recreates the isolated container.
"""

import json
import subprocess
from copy import deepcopy
from functools import wraps
from threading import RLock

from loola_agent.agent.errors import failed, tool_error
from loola_agent.agent.trajectory import save_state


def locked(function):
    @wraps(function)
    def wrapped(self, *args, **kwargs):
        with self.lock:
            return function(self, *args, **kwargs)

    return wrapped


class Checkpoints:
    def __init__(self, sandbox, path, emit):
        self.sandbox, self.path, self.emit = sandbox, path, emit
        self.lock = RLock()
        self.budget_provider = None
        self.state = {"image": None, "pending": None, "receipts": {}, "runtime": None}
        if path.exists():
            self.state = json.loads(path.read_text())

    @locked
    def save(self):
        save_state(self.path, self.state)

    @locked
    def recover(self):
        if self.state["image"]:
            if self.state.get("container"):
                self.sandbox.remove_abandoned(self.state["container"])
            self.sandbox.initial_commit = self.state.get("initial_commit")
            self.sandbox.restore_snapshot(self.state["image"])
            if self.state["pending"]:
                self.emit({"type": "checkpoint_recovered", "call_id": self.state["pending"]})
                self.state["pending"] = None
                self.save()
        return self.state["runtime"]

    @locked
    def persist(self, runtime, *, receipt=None):
        previous = self.state["image"]
        image = self.sandbox.snapshot()
        runtime = deepcopy(runtime)
        if self.budget_provider:
            runtime["budget"] = self.budget_provider()
        if receipt is not None:
            call_id, result = receipt
            self.state["receipts"] = {**self.state["receipts"], call_id: result}
            self.state["pending"] = None
        self.state.update(
            image=image,
            runtime=runtime,
            initial_commit=self.sandbox.initial_commit,
            container=getattr(self.sandbox, "name", None),
        )
        self.save()
        if previous and previous != image:
            self.sandbox.remove_snapshot(previous)

    def execute(self, call_id, operation, runtime):
        if call_id in self.state["receipts"]:
            return self.state["receipts"][call_id]
        self.persist(runtime)
        self.state["pending"] = call_id
        self.save()
        self.emit({"type": "checkpoint_intent", "call_id": call_id, "image": self.state["image"]})
        try:
            result = operation()
        except (TimeoutError, subprocess.TimeoutExpired) as exc:
            self.sandbox.restore_snapshot(self.state["image"])
            result = tool_error("tool_timeout", str(exc), restored=True)
            self.emit({"type": "checkpoint_rollback", "call_id": call_id, "reason": "timeout"})
        except BaseException:
            self.sandbox.restore_snapshot(self.state["image"])
            self.emit(
                {"type": "checkpoint_rollback", "call_id": call_id, "reason": "execution_uncertain"}
            )
            self.state["pending"] = None
            self.save()
            raise
        if failed(result):
            self.sandbox.restore_snapshot(self.state["image"])
            result = {**result, "state_restored": True}
            self.emit({"type": "checkpoint_rollback", "call_id": call_id, "reason": "tool_failure"})
        # The receipt and post-operation filesystem must be published together.
        # Background budget flushes must never pair a new receipt with an old image.
        self.persist(runtime, receipt=(call_id, result))
        self.emit({"type": "checkpoint_receipt", "call_id": call_id, "result": result})
        return result

    @locked
    def note_budget(self, budget):
        if self.state["runtime"] is not None:
            self.state["runtime"]["budget"] = (
                self.budget_provider() if self.budget_provider else budget
            )
            self.save()

    @locked
    def cleanup(self):
        if self.state["image"]:
            self.sandbox.remove_snapshot(self.state["image"])
        self.path.unlink(missing_ok=True)

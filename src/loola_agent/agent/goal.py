"""Bounded goal continuation from observable actions, never an oracle of correctness."""

import hashlib
import re
import shlex
from copy import deepcopy
from pathlib import PurePosixPath

from loola_agent.agent.errors import failed


def patch_fingerprint(patch):
    return hashlib.sha256(patch.encode()).hexdigest()


def future_plan_only(answer):
    text = answer.strip()
    return bool(
        re.match(
            r"(?:I(?:'ll| will| am going to|'m going to)\s+(?:start|begin|inspect|explore|look|read|run|fix|implement)|Let me\s+(?:start|begin|inspect|explore|look|read|run)|First,?\s+I(?:'ll| will))\b",
            text,
            re.IGNORECASE,
        )
    )


def validation_evidence(name, args, result, *, pipefail=False):
    if name != "bash" or failed(result) or not isinstance(args, dict):
        return False
    command = args.get("command")
    if not isinstance(command, str):
        return False
    try:
        lexer = shlex.shlex(command, posix=True, punctuation_chars=True)
        lexer.whitespace_split = True
        tokens = list(lexer)
    except ValueError:
        return False
    segments = []
    separators = []
    segment = []
    for token in tokens:
        if token in {"&&", "||", ";", "|", "&"}:
            if segment:
                segments.append(segment)
                separators.append(token)
            segment = []
        else:
            segment.append(token)
    if segment:
        segments.append(segment)
    launchers = []
    for index, original_parts in enumerate(segments):
        parts = list(original_parts)
        if parts and PurePosixPath(parts[0]).name == "env":
            parts.pop(0)
            if parts and parts[0] in {"-i", "--ignore-environment"}:
                parts.pop(0)
        while parts and re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", parts[0]):
            parts.pop(0)
        if not parts:
            continue
        executable = PurePosixPath(parts[0]).name
        launcher = False
        if executable in {"pytest", "py.test"}:
            launcher = True
        elif re.fullmatch(r"python(?:[0-9.]+)?", executable):
            launcher = (len(parts) > 2 and parts[1:3] == ["-m", "pytest"]) or any(
                PurePosixPath(token).name in {"runtests.py", "test"} for token in parts[1:2]
            )
        elif executable in {"cargo", "go", "npm", "yarn", "make"}:
            launcher = len(parts) > 1 and parts[1] == "test"
        if launcher:
            launchers.append(index)
    if len(launchers) != 1:
        return False
    test_index = launchers[0]
    if test_index != len(segments) - 1:
        # Only a known filtering pipeline under the harness's actual pipefail
        # setting preserves the test process failure. No trailing echo/true.
        if not pipefail or re.search(r"set\s+\+o\s+pipefail", command):
            return False
        if any(separator != "|" for separator in separators[test_index:]):
            return False
        if any(
            PurePosixPath(parts[0]).name not in {"head", "tail", "grep", "sed", "cat"}
            for parts in segments[test_index + 1 :]
        ):
            return False
    details = result.get("structuredContent")
    if isinstance(details, dict) and details.get("exit_code", 0):
        return False
    text = result.get("output") or "\n".join(
        block.get("text", "") for block in result.get("content", []) if isinstance(block, dict)
    )
    if re.search(r"\b[1-9]\d* failed\b|^FAILED[ (]|^FAIL:|^ERROR:", text, re.MULTILINE):
        return False
    return bool(
        re.search(
            r"\b[1-9]\d* passed\b|\bRan [1-9]\d* tests?\b[\s\S]*\bOK\b|test result: ok|^ok\s+\S+",
            text,
            re.MULTILINE,
        )
    )


class GoalGate:
    def __init__(self, objective, config):
        self.config = config
        self.state = {
            "objective": objective,
            "continuations": 0,
            "no_progress": 0,
            "actions": 0,
            "validation_fingerprint": None,
            "last_progress": None,
            "seen_receipts": [],
        }

    def observe(self, call_id, name, args, result, *, validated_patch=None):
        if call_id in self.state["seen_receipts"]:
            return
        self.state["seen_receipts"].append(call_id)
        if name in {"bash", "read", "write", "edit", "grep", "find", "ls"} and not failed(result):
            self.state["actions"] += 1
        if validated_patch is not None:
            self.state["validation_fingerprint"] = patch_fingerprint(validated_patch)

    def assess(self, answer, patch, *, allow_continue=True):
        fingerprint = patch_fingerprint(patch)
        reason = None
        if future_plan_only(answer):
            reason = "future_plan_only"
        elif not self.state["actions"]:
            reason = "no_observed_action"
        elif self.config.mode == "coding" and not patch.strip():
            reason = "no_workspace_change"
        elif self.config.mode == "coding" and self.state["validation_fingerprint"] != fingerprint:
            reason = "no_successful_validation_for_current_patch"
        if reason is None:
            return {"decision": "accept", "reason": "observed_evidence", "quality_verified": False}
        if not allow_continue:
            return {"decision": "stop", "reason": reason, "quality_verified": False}
        progress = (fingerprint, self.state["validation_fingerprint"], self.state["actions"])
        previous = self.state["last_progress"]
        if previous is None:
            progressed = bool(patch.strip() or self.state["actions"])
        else:
            progressed = list(progress) != previous
        self.state["no_progress"] = 0 if progressed else self.state["no_progress"] + 1
        self.state["last_progress"] = list(progress)
        if (
            self.state["continuations"] >= self.config.max_continuations
            or self.state["no_progress"] >= self.config.no_progress_limit
        ):
            return {"decision": "stop", "reason": reason, "quality_verified": False}
        self.state["continuations"] += 1
        return {
            "decision": "continue",
            "reason": reason,
            "quality_verified": False,
            "prompt": "The persistent goal is not yet supported by observed execution evidence. "
            f"Reason: {reason}. Continue using tools to perform the work, not describe a future plan. "
            "For a coding goal, make the actual repository change and run relevant tests against the current patch. "
            "Do not claim success without tool evidence. If blocked, inspect the cause and report the limitation. "
            "The original goal remains the initial user task: " + self.state["objective"][:4000],
        }

    def checkpoint(self):
        return deepcopy(self.state)

    def restore(self, state):
        if state.get("objective") != self.state["objective"]:
            raise ValueError("Cannot resume a different goal")
        self.state = deepcopy(state)

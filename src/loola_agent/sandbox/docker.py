"""Official SWE-bench task images. No host mounts, network, Docker socket or GPUs."""

import json
import re
import selectors
import shlex
import subprocess
import time
from uuid import uuid4

from loola_agent.config import SandboxConfig
from loola_agent.evaluation.dataset import Task


class OutputLimit(RuntimeError):
    pass


def image_name(instance_id):
    if not re.fullmatch(r"[A-Za-z0-9_.-]+", instance_id):
        raise ValueError("Unsafe instance ID")
    # SWE-bench 4.1.0 TestSpec.instance_image_key convention.
    return f"swebench/sweb.eval.x86_64.{instance_id.lower().replace('__', '_1776_')}:latest"


class DockerSandbox:
    def __init__(self, task: Task, config: SandboxConfig):
        self.task, self.config = task, config
        self.name = "loola-task-" + uuid4().hex
        self.image = image_name(task.instance_id)
        self.image_id = None
        self.initial_commit = None
        self.started = False
        self.output_limits = None
        self.pipefail = False
        self.owned_image = None

    def docker(self, *args, timeout=120, check=True):
        return subprocess.run(
            [*self.config.docker_command, *args],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=check,
        )

    def start(self):
        # Images must be prepared first, so pulls don't distort agent time or fill disk unnoticed.
        self.image_id = self.docker(
            "image", "inspect", self.image, "--format", "{{.Id}}"
        ).stdout.strip()
        self._launch(self.image)
        self.started = True
        self._verify_repository()

    def _launch(self, image):
        self.docker(
            "run",
            "-d",
            "--name",
            self.name,
            "--network",
            "none",
            "--cpus",
            str(self.config.cpus),
            "--memory",
            self.config.memory,
            "--memory-swap",
            self.config.memory,
            "--pids-limit",
            "256",
            "--security-opt",
            "no-new-privileges",
            "--cap-drop",
            "ALL",
            "--workdir",
            "/testbed",
            "--entrypoint",
            "/bin/bash",
            image,
            "-lc",
            "sleep infinity",
        )
        self.started = True

    def _verify_repository(self):
        result = self.docker("exec", self.name, "git", "-C", "/testbed", "rev-parse", "HEAD")
        self.initial_commit = result.stdout.strip()
        # Official images add one setup commit including mode/install changes.
        self.docker(
            "exec",
            self.name,
            "git",
            "-C",
            "/testbed",
            "merge-base",
            "--is-ancestor",
            self.task.base_commit,
            self.initial_commit,
        )
        count = self.docker(
            "exec",
            self.name,
            "git",
            "-C",
            "/testbed",
            "rev-list",
            "--count",
            f"{self.task.base_commit}..{self.initial_commit}",
        )
        if int(count.stdout.strip()) > 1:
            raise RuntimeError("Unexpected commits after task base; possible answer leakage")
        self.docker("exec", self.name, "git", "-C", "/testbed", "status", "--porcelain")

    def fork(self):
        image = self.snapshot()
        child = DockerSandbox(self.task, self.config)
        child.owned_image = image
        child.image_id = self.image_id
        child.initial_commit = self.initial_commit
        child.output_limits = self.output_limits
        child.pipefail = self.pipefail
        try:
            child._launch(image)
            # Capture a child-only diff base without committing or changing the parent.
            child.docker("exec", child.name, "git", "-C", "/testbed", "add", "-A", ".")
            child.initial_commit = child.docker(
                "exec", child.name, "git", "-C", "/testbed", "write-tree"
            ).stdout.strip()
        except BaseException:
            child.close()
            raise
        return child

    def save_artifact(self, name, text):
        if not re.fullmatch(r"[A-Za-z0-9_.-]+", name):
            raise ValueError("Unsafe artifact name")
        path = "/tmp/loola-artifacts/" + name
        self.docker("exec", self.name, "mkdir", "-p", "/tmp/loola-artifacts")
        subprocess.run(
            [
                *self.config.docker_command,
                "exec",
                "-i",
                self.name,
                "/bin/bash",
                "-c",
                "cat > " + shlex.quote(path),
            ],
            input=text,
            text=True,
            capture_output=True,
            check=True,
            timeout=30,
        )
        return path

    def remove_abandoned(self, name):
        if not re.fullmatch(r"loola-task-[a-f0-9]{32}", name):
            raise ValueError("Invalid persisted container owner")
        if name != self.name:
            self.docker("rm", "-f", name, check=False)

    def snapshot(self):
        return self.docker("commit", "--pause=true", self.name, timeout=120).stdout.strip()

    def restore_snapshot(self, image):
        self.docker("image", "inspect", image)
        if self.started:
            self.docker("rm", "-f", self.name, check=False)
            self.started = False
        self._launch(image)

    def remove_snapshot(self, image):
        self.docker("image", "rm", image, check=False)

    def install_pi_runtime(self, path):
        from pathlib import Path

        path = Path(path).resolve()
        if not (path / "bridge.mjs").is_file() or not (path / "bin/node").is_file():
            raise RuntimeError(f"Prepared pi Linux runtime is missing: {path}")
        self.docker("exec", self.name, "mkdir", "-p", "/opt/loola-tools")
        self.docker("cp", str(path) + "/.", self.name + ":/opt/loola-tools", timeout=120)

    def invoke_pi(self, name, args, remaining_seconds=None, **limits):
        if self.pipefail and name == "bash":
            args = {**args, "command": "set -o pipefail\n" + args["command"]}
        duration = max(
            1,
            min(
                self.config.command_timeout_seconds,
                int(remaining_seconds or self.config.command_timeout_seconds),
            ),
        )
        request = {
            "action": "invoke",
            "name": name,
            "args": args,
            "cwd": "/testbed",
            "timeout_seconds": duration,
            "max_output_bytes": limits.get("max_output_bytes", 16384),
            "max_output_lines": limits.get("max_output_lines", 400),
        }
        result = subprocess.run(
            [
                *self.config.docker_command,
                "exec",
                "-i",
                self.name,
                "timeout",
                "--signal=TERM",
                "--kill-after=5s",
                str(duration + 5),
                "/opt/loola-tools/bin/node",
                "/opt/loola-tools/bridge.mjs",
            ],
            input=json.dumps(request),
            capture_output=True,
            text=True,
            timeout=duration + 20,
            check=False,
        )
        if result.returncode in (124, 137):
            return {"isError": True, "error": {"code": "tool_timeout", "message": "Tool timed out"}}
        if result.returncode:
            raise RuntimeError("Pi runtime failed: " + result.stderr[:1000])
        return json.loads(result.stdout)

    def execute(self, command, remaining_seconds):
        if self.output_limits:
            return self._execute_bounded(command, remaining_seconds)
        return self._execute_legacy(command, remaining_seconds)

    def _execute_bounded(self, command, remaining_seconds):
        duration = max(1, min(self.config.command_timeout_seconds, int(remaining_seconds)))
        artifact = "/tmp/loola-artifacts/" + uuid4().hex + ".log"
        shell = (
            ("set -o pipefail\n" if self.pipefail else "")
            + "source /opt/miniconda3/etc/profile.d/conda.sh && conda activate testbed && cd /testbed && "
            + command
        )
        # Redirect inside the container: host memory never grows with command output.
        wrapper = (
            "mkdir -p /tmp/loola-artifacts; timeout --signal=TERM --kill-after=5s "
            + str(duration)
            + " /bin/bash -lc "
            + shlex.quote(shell)
            + " > "
            + shlex.quote(artifact)
            + " 2>&1"
        )
        started = time.monotonic()
        result = self.docker(
            "exec", self.name, "/bin/bash", "-lc", wrapper, timeout=duration + 20, check=False
        )
        limit_bytes, limit_lines = self.output_limits
        output = self.docker("exec", self.name, "head", "-c", str(limit_bytes + 1), artifact).stdout
        lines = output.splitlines(keepends=True)
        truncated = len(output.encode()) > limit_bytes or len(lines) > limit_lines
        output = (
            "".join(lines[:limit_lines]).encode()[:limit_bytes].decode("utf-8", errors="ignore")
        )
        return {
            "exit_code": result.returncode,
            "output": output,
            "truncated": truncated,
            "artifact": artifact if truncated else None,
            "seconds": time.monotonic() - started,
            **({"error": "command_timeout"} if result.returncode in (124, 137) else {}),
        }

    def _execute_legacy(self, command, remaining_seconds):
        duration = max(1, min(self.config.command_timeout_seconds, int(remaining_seconds)))
        shell = (
            ("set -o pipefail\n" if self.pipefail else "")
            + "source /opt/miniconda3/etc/profile.d/conda.sh && conda activate testbed && "
            "cd /testbed && " + command
        )
        args = [
            *self.config.docker_command,
            "exec",
            self.name,
            "timeout",
            "--signal=TERM",
            "--kill-after=5s",
            str(duration),
            "/bin/bash",
            "-lc",
            shell,
        ]
        started = time.monotonic()
        process = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        output = bytearray()
        try:
            with selectors.DefaultSelector() as selector:
                selector.register(process.stdout, selectors.EVENT_READ)
                while True:
                    if time.monotonic() - started > duration + 15:
                        self.close()
                        raise TimeoutError(
                            "Docker execution did not terminate after command timeout"
                        )
                    ready = selector.select(timeout=0.5)
                    if not ready:
                        continue
                    chunk = process.stdout.read1(65536)
                    if not chunk:
                        break
                    output.extend(chunk)
                    if len(output) > self.config.max_output_bytes:
                        self.close()
                        raise OutputLimit(
                            "Tool output exceeded fixed resource budget; task stopped"
                        )
            code = process.wait(timeout=10)
        finally:
            if process.poll() is None:
                process.kill()
                process.wait()
            process.stdout.close()
        return {
            "exit_code": code,
            "output": output.decode("utf-8", errors="replace"),
            "seconds": time.monotonic() - started,
        }

    def patch(self):
        # Include newly created files, as well as staged/unstaged changes against the trusted base.
        self.docker("exec", self.name, "git", "-C", "/testbed", "add", "-N", ".")
        return self.docker(
            "exec", self.name, "git", "-C", "/testbed", "diff", "--binary", self.initial_commit
        ).stdout

    def close(self):
        if self.started:
            self.docker("rm", "-f", self.name, check=False)
            self.started = False
        if self.owned_image:
            self.remove_snapshot(self.owned_image)
            self.owned_image = None

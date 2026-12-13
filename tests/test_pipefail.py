import json
import shlex
import subprocess
from types import SimpleNamespace

from loola_agent.config import SandboxConfig
from loola_agent.sandbox.docker import DockerSandbox


def test_bounded_shell_enables_pipefail_only_with_flag():
    sandbox = DockerSandbox(SimpleNamespace(instance_id="task"), SandboxConfig())
    sandbox.output_limits = (1024, 10)
    commands = []

    def docker(*args, **kwargs):
        commands.append(args)
        return SimpleNamespace(returncode=0, stdout="")

    sandbox.docker = docker
    for enabled in (False, True):
        sandbox.pipefail = enabled
        sandbox.execute("false | tail -1", 10)
        wrapper = commands[-2][-1]
        words = shlex.split(wrapper)
        script = words[words.index("/bin/bash") + 2]
        assert script.startswith("set -o pipefail\n") is enabled


def test_pi_receives_pipefail_without_mutating_arguments(monkeypatch):
    captured = []

    def run(*args, **kwargs):
        captured.append(json.loads(kwargs["input"]))
        return SimpleNamespace(returncode=0, stdout='{"isError":false}', stderr="")

    monkeypatch.setattr(subprocess, "run", run)
    sandbox = DockerSandbox(SimpleNamespace(instance_id="task"), SandboxConfig())
    sandbox.pipefail = True
    arguments = {"command": "false | tail -1"}
    sandbox.invoke_pi("bash", arguments, 10)
    assert captured[0]["args"]["command"] == sandbox._shell_command("false | tail -1")
    assert captured[0]["args"]["command"].startswith("set -o pipefail\n")
    assert arguments == {"command": "false | tail -1"}


def test_pipefail_control_changes_pipeline_exit_status():
    # Generic shell semantic control, not a benchmark/task command.
    plain = subprocess.run(["bash", "-c", "false | tail -1"], check=False, capture_output=True)
    strict = subprocess.run(
        ["bash", "-c", "set -o pipefail\nfalse | tail -1"], check=False, capture_output=True
    )
    assert plain.returncode == 0
    assert strict.returncode != 0


def test_pi_bash_activates_same_testbed_environment_as_legacy_without_pipefail(monkeypatch):
    captured = []

    def run(*args, **kwargs):
        captured.append(json.loads(kwargs["input"]))
        return SimpleNamespace(returncode=0, stdout='{"isError":false}', stderr="")

    monkeypatch.setattr(subprocess, "run", run)
    sandbox = DockerSandbox(SimpleNamespace(instance_id="task"), SandboxConfig())
    command = 'python -c "import sys; print(sys.executable)"'
    sandbox.invoke_pi("bash", {"command": command}, 10)
    shell = captured[0]["args"]["command"]
    assert shell == sandbox._shell_command(command)
    assert shell.startswith(
        "source /opt/miniconda3/etc/profile.d/conda.sh && conda activate testbed && cd /testbed && "
    )
    assert shell.endswith(command)
    assert not shell.startswith("set -o pipefail")

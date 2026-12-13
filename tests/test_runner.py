import json
import threading
from types import SimpleNamespace

from loola_agent.agent.loop import run_loop
from loola_agent.config import ExperimentConfig
from loola_agent.evaluation import runner
from loola_agent.sandbox.docker import image_name


def test_multi_tool_message_preserved_and_bad_json_recoverable():
    calls = [
        {"id": "first", "type": "function", "function": {"name": "bash", "arguments": "{bad"}},
        {
            "id": "second",
            "type": "function",
            "function": {"name": "bash", "arguments": '{"command":"pwd"}'},
        },
    ]

    class Client:
        def count_tokens(self, messages, tools, remaining):
            return 100

        def __init__(self):
            self.count = 0

        def complete(self, messages, tools, seed, remaining, **kwargs):
            self.count += 1
            if self.count == 1:
                message = {"role": "assistant", "content": None, "tool_calls": calls}
            else:
                assert [m["role"] for m in messages] == [
                    "system",
                    "user",
                    "assistant",
                    "tool",
                    "tool",
                ]
                assert messages[2]["tool_calls"] == calls
                assert "invalid_tool_call" in messages[3]["content"]
                assert messages[4]["tool_call_id"] == "second"
                message = {"role": "assistant", "content": "done"}
            return {"choices": [{"message": message, "finish_reason": "stop"}]}, 0.1, 1

    class Sandbox:
        def execute(self, command, remaining):
            assert command == "pwd"
            return {"exit_code": 0, "output": "/testbed"}

    assert (
        run_loop(
            SimpleNamespace(problem_statement="fix"),
            ExperimentConfig(),
            Client(),
            Sandbox(),
            lambda event: None,
        )
        == "finished"
    )


def test_parallel_tasks_and_resume(tmp_path, monkeypatch):
    config = ExperimentConfig(concurrency=2)
    tasks = [SimpleNamespace(instance_id=f"task-{i}") for i in range(4)]
    manifest = {"status": "planned"}
    monkeypatch.setattr(runner, "load_plan", lambda p: (dict(manifest), config, tasks))
    monkeypatch.setattr(runner, "save_metrics", lambda *a: None)
    barrier = threading.Barrier(2, timeout=5)
    observed = []

    def worker(task, config, directory):
        observed.append(task.instance_id)
        barrier.wait()  # Fails if tasks run serially.
        dest = directory / "tasks" / task.instance_id
        dest.mkdir(parents=True)
        (dest / "patch.diff").write_text("diff")
        result = {
            "instance_id": task.instance_id,
            "status": "finished",
            "seconds": 0.1,
            "prompt_tokens": 10,
            "completion_tokens": 3,
            "cached_tokens": None,
            "patch_path": str((dest / "patch.diff").relative_to(directory)),
        }
        runner.write_json(dest / "result.json", result)
        return result

    runner.run(tmp_path, worker=worker)
    assert len(observed) == 4
    assert len((tmp_path / "predictions.jsonl").read_text().splitlines()) == 4
    runner.run(tmp_path, worker=worker)
    assert len(observed) == 4  # Completed tasks aren't executed again.
    summary = json.loads((tmp_path / "generation-summary.json").read_text())
    assert summary["cached_tokens"] is None


def test_swebench_image_name():
    assert (
        image_name("astropy__astropy-12907")
        == "swebench/sweb.eval.x86_64.astropy_1776_astropy-12907:latest"
    )

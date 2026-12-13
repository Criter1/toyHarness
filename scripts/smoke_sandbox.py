"""Real Docker integration smoke, no inference and no benchmark source modifications."""

import argparse
import json
import tempfile
from pathlib import Path

from loola_agent.config import SandboxConfig
from loola_agent.evaluation.dataset import load_tasks
from loola_agent.sandbox.checkpoint import Checkpoints
from loola_agent.sandbox.docker import DockerSandbox

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('--dataset', type=Path, required=True)
parser.add_argument('--runtime', type=Path, required=True)
args = parser.parse_args()
task = next(t for t in load_tasks(args.dataset) if t.instance_id == 'sympy__sympy-17655')
sandbox = DockerSandbox(task, SandboxConfig(docker_command=['sudo', '-n', 'docker'],
                                           cpus=1, memory='512m'))
sandbox.output_limits = (2048, 20)
events = []
checks = []
child = None
with tempfile.TemporaryDirectory(prefix='loola-smoke-') as directory:
    checkpoints = Checkpoints(sandbox, Path(directory) / 'checkpoint.json', events.append)
    try:
        sandbox.start()
        sandbox.install_pi_runtime(args.runtime)
        assert sandbox.execute('printf parent > smoke_parent.txt', 30)['exit_code'] == 0
        result = checkpoints.execute('failed-write',
            lambda: sandbox.execute('printf sideeffect > smoke_sideeffect.txt; exit 7', 30),
            {'marker': 'smoke'})
        assert result['state_restored']
        assert sandbox.execute('test -f smoke_parent.txt && test ! -e smoke_sideeffect.txt', 30)['exit_code'] == 0
        checks.append('failed_tool_side_effect_rolled_back_prior_changes_preserved')
        checkpoints.execute('failed-write', lambda: (_ for _ in ()).throw(AssertionError('replay')), {})
        checks.append('durable_receipt_prevents_duplicate_execution')
        child = sandbox.fork()
        assert child.execute('printf child > smoke_child.txt', 30)['exit_code'] == 0
        assert sandbox.execute('test ! -e smoke_child.txt', 30)['exit_code'] == 0
        patch = child.patch()
        assert 'smoke_child.txt' in patch and 'smoke_parent.txt' not in patch
        checks.append('child_snapshot_isolation_and_incremental_patch')
        child.close()
        child = None
        bounded = sandbox.execute("python -c 'print(\"x\" * 100000)'", 30)
        assert len(json.dumps(bounded).encode()) < 4096
        assert bounded.get('truncated')
        checks.append('bounded_bash_output_with_full_artifact')
        written = sandbox.invoke_pi('write', {'path': 'smoke_pi.txt', 'content': 'pi works\n'}, 30)
        assert not written.get('isError')
        read = sandbox.invoke_pi('read', {'path': 'smoke_pi.txt'}, 30)
        assert 'pi works' in json.dumps(read)
        checks.append('vendored_pi_in_task_environment')
        print(json.dumps({'passed': checks, 'events': [e['type'] for e in events]}, indent=2))
    finally:
        if child:
            child.close()
        sandbox.close()
        checkpoints.cleanup()

"""Short real-model integration smoke in a disposable task container; not a quality benchmark."""
import argparse
import json
import time
from dataclasses import replace
from pathlib import Path
from uuid import uuid4

from loola_agent.agent.loop import run_loop
from loola_agent.agent.trajectory import Trajectory
from loola_agent.config import ExperimentConfig
from loola_agent.evaluation.dataset import load_tasks
from loola_agent.models.client import ModelClient
from loola_agent.sandbox.checkpoint import Checkpoints
from loola_agent.sandbox.docker import DockerSandbox

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('--config', type=Path, default=Path('configs/measured/subagents.toml'))
parser.add_argument('--run-dir', type=Path)
args = parser.parse_args()
config = ExperimentConfig.load(args.config)
config = config.model_copy(update={
    'timeout_seconds': 300,
    'budget': config.budget.model_copy(update={'output_tokens': 24000}),
    'compaction': config.compaction.model_copy(update={'trigger_fraction': 0.001, 'recent_turns': 1}),
})
run = args.run_dir or Path('runs') / ('integration-smoke-' + uuid4().hex[:8])
run.mkdir(parents=True, exist_ok=False)
(run / 'config.json').write_text(config.model_dump_json(indent=2))
task = next(t for t in load_tasks(config.dataset_dir) if t.instance_id == 'sympy__sympy-17655')
task = replace(task, problem_statement='''This is a harness integration smoke, not a repository bug.
Follow these steps with tools, then finish concisely:
1. Load the repository_navigation skill and precise_editing skill.
2. Use bash to print 200 lines of filler text (each line roughly 80 characters) to exercise bounded output.
3. Spawn ONE child agent. Its task is to write /testbed/loola_child_smoke.txt containing exactly child-snapshot and finish.
4. Collect the child result. Its file must remain isolated; do not apply the returned patch.
5. Write /testbed/loola_parent_smoke.txt containing exactly parent-ok.
6. Use bash to verify the parent file exists and the child file does not exist in your container.
Report the observed results. Do not run repository tests, install anything, or change other files.''')
sandbox, client = DockerSandbox(task, config.sandbox), ModelClient(config.model)
sandbox.output_limits = (config.tools.max_output_bytes, config.tools.max_output_lines)
trajectory = Trajectory(run / 'trajectory.jsonl')
events = []
started = time.monotonic()

def emit(event):
    trajectory.emit(event)
    events.append(event)

try:
    sandbox.start()
    sandbox.install_pi_runtime(config.tools.runtime_dir)
    status = run_loop(task, config, client, sandbox, emit, checkpoint_path=run / 'checkpoint.json')
    verify = sandbox.execute('test "$(cat loola_parent_smoke.txt)" = parent-ok && test ! -e loola_child_smoke.txt', 20)
    report = {'status': status, 'seconds': time.monotonic()-started,
              'filesystem_check_passed': verify['exit_code'] == 0,
              'compaction_events': [e['type'] for e in events if e['type'].startswith('compaction_')],
              'subagent_events': [e['type'] for e in events if e['type'].startswith('subagent_')],
              'budget': next((e for e in reversed(events) if e['type'] == 'budget_final'), None),
              'quality_benchmark': False}
    (run / 'report.json').write_text(json.dumps(report, indent=2)+'\n')
    print(json.dumps({'run_dir': str(run), **report}, indent=2))
finally:
    sandbox.close()
    if (run / 'checkpoint.json').exists():
        Checkpoints(sandbox, run / 'checkpoint.json', emit).cleanup()
    client.close()
    trajectory.close()

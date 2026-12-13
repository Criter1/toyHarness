"""Write paired profiles only after all frozen baseline output usage is available."""

import argparse
import json
from pathlib import Path

from loola_agent.config import ExperimentConfig

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('run_dir', type=Path)
parser.add_argument('--output-dir', type=Path, default=Path('configs/measured'))
parser.add_argument('--output-token-budget', type=int, default=200000)
args = parser.parse_args()
manifest = json.loads((args.run_dir / 'manifest.json').read_text())
results = {p.parent.name: json.loads(p.read_text())
           for p in (args.run_dir / 'tasks').glob('*/result.json')}
missing = set(manifest['instance_ids']) - results.keys()
if missing:
    raise SystemExit(f'Baseline generation is incomplete: {len(missing)} results missing')
rows = [results[name] for name in manifest['instance_ids']]
if any(not isinstance(row.get('completion_tokens'), int) for row in rows):
    raise SystemExit('Missing measured completion_tokens; refusing guessed budget')
maximum = max(rows, key=lambda row: row['completion_tokens'])
limit = args.output_token_budget
if limit <= 0:
    raise SystemExit('Output-token budget must be positive')
config = ExperimentConfig.model_validate(manifest['config']).model_dump(mode='json')
config['budget']['output_tokens'] = limit
config['model']['max_output_tokens'] = 16384
config['features'].update(pi_tools=True, skills=True, token_budget=True,
    recover_output_limit=True, structured_errors=True, checkpointing=True,
    tool_output_truncation=True, pipefail=True, strict_tool_calls=True, subagents=False)
config['tools']['runtime_dir'] = '/home/benchmark/loola-pi-tools-runtime'
config['concurrency'] = 16
args.output_dir.mkdir(parents=True, exist_ok=True)
for name, dynamic, compaction, children in [
    ('reliable', False, False, False), ('dynamic', True, False, False),
    ('compaction', False, True, False), ('combined', True, True, False),
    ('subagents', True, True, True),
]:
    config['name'] = 'oscar-' + name + '-16'
    config['features'].update(dynamic_loading=dynamic, context_compaction=compaction, subagents=children)
    ExperimentConfig.model_validate(config)
    lines = []
    for key, value in config.items():
        if not isinstance(value, dict):
            lines.append(f'{key} = {json.dumps(value)}')
    for section, entries in config.items():
        if isinstance(entries, dict):
            lines.extend(['', f'[{section}]'])
            for key, value in entries.items():
                if value is not None:
                    lines.append(f'{key} = {json.dumps(value)}')
    (args.output_dir / f'{name}.toml').write_text('\n'.join(lines) + '\n')
    ExperimentConfig.load(args.output_dir / f'{name}.toml')
record = {'baseline_run': manifest['run_id'], 'rule': 'Explicit user override: 200000 output tokens per task',
          'previous_twice_maximum': 2 * maximum['completion_tokens'],
          'maximum_instance': maximum['instance_id'], 'maximum_completion_tokens': maximum['completion_tokens'],
          'output_token_budget': limit, 'task_ids': manifest['instance_ids'],
          'note': 'Includes reasoning in server completion_tokens. Improved reliable profile changes capabilities '
                  'and recovery relative to original bash baseline; compare the four paired improved profiles '
                  'to isolate dynamic loading and compaction. Child profile is a separate ablation.'}
(args.output_dir / 'budget-source.json').write_text(json.dumps(record, indent=2) + '\n')
print(json.dumps(record, indent=2))

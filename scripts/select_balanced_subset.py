"""Freeze a diagnostic subset using completed baseline outcomes, never agent-visible labels."""
import argparse
import json
import random
from pathlib import Path

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('run_dir', type=Path)
parser.add_argument('--seed', type=int, default=42)
parser.add_argument('--output', type=Path, default=Path('configs/subset16.json'))
args = parser.parse_args()
summary = json.loads((args.run_dir / 'summary.json').read_text())
resolved = set(summary['quality']['resolved_ids'])
unknown = set(summary['quality'].get('unexplained_missing_reports', []))
rows = [json.loads(p.read_text()) for p in (args.run_dir / 'tasks').glob('*/result.json')]
if len(rows) != summary['selected']:
    raise SystemExit('Baseline is incomplete')
pools = {
    'resolved_finished': sorted(r['instance_id'] for r in rows if r['status'] == 'finished' and r['instance_id'] in resolved),
    'unresolved_finished': sorted(r['instance_id'] for r in rows if r['status'] == 'finished' and r['instance_id'] not in resolved | unknown),
    'unresolved_output_limit': sorted(r['instance_id'] for r in rows if r['status'] == 'output_limit' and r['instance_id'] not in resolved | unknown),
}
rng = random.Random(args.seed)
counts = {'resolved_finished': 8, 'unresolved_finished': 4, 'unresolved_output_limit': 4}
groups = {}
for label, count in counts.items():
    if len(pools[label]) < count:
        raise SystemExit(f'Insufficient {label}: {len(pools[label])} < {count}')
    groups[label] = sorted(rng.sample(pools[label], count))
identifiers = [identifier for group in groups.values() for identifier in group]
rng.shuffle(identifiers)
selection = {
    'baseline_run': summary['run_id'], 'seed': args.seed, 'instance_ids': identifiers,
    'groups': groups, 'pool_sizes': {k: len(v) for k, v in pools.items()},
    'note': 'User-requested diagnostic selection: eight resolved finals, four unresolved finals, '
            'four output-limit cases. Outcome-balanced and not representative of full SWE-bench. '
            'Outcome labels remain host-only and are never included in model task prompts.',
}
args.output.parent.mkdir(parents=True, exist_ok=True)
args.output.write_text(json.dumps(selection, indent=2) + '\n')
print(json.dumps(selection, indent=2))

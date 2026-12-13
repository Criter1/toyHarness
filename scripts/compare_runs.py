"""Paired diagnostic comparison; never infer feature causality from bundled changes."""
import argparse
import json
import statistics
from pathlib import Path

from loola_agent.agent.loop import unparsed_tool_markup

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('--baseline', type=Path, required=True)
parser.add_argument('--candidate', type=Path, required=True)
parser.add_argument('--subset', type=Path, default=Path('configs/subset16.json'))
parser.add_argument('--output', type=Path, default=Path('docs/comparison.md'))
args = parser.parse_args()
selection = json.loads(args.subset.read_text())
ids = selection['instance_ids']


def read_run(path):
    summary = json.loads((path / 'summary.json').read_text())
    timing = json.loads((path / 'timing.json').read_text())
    if timing['status'] != 'complete':
        raise SystemExit(f'Run is incomplete: {path}')
    rows = {p.parent.name: json.loads(p.read_text()) for p in (path / 'tasks').glob('*/result.json')}
    if set(ids) - rows.keys():
        raise SystemExit(f'Selected results missing: {path}')
    if set(summary['quality'].get('unexplained_missing_reports', [])) & set(ids):
        raise SystemExit(f'Unexplained missing grader reports: {path}')
    resolved = set(summary['quality']['resolved_ids']) & set(ids)
    false_finals = set()
    for identifier in ids:
        row = rows[identifier]
        if row['status'] != 'finished':
            continue
        answer = row.get('final_answer')
        if answer is None:
            trajectory = path / 'tasks' / identifier / row['attempt'] / 'trajectory.jsonl'
            events = [json.loads(line) for line in trajectory.read_text().splitlines()]
            replies = [e.get('message') or {} for e in events if e['type'] == 'model']
            answer = (replies[-1].get('content') or '') if replies else ''
        if unparsed_tool_markup(answer):
            false_finals.add(identifier)
    summary['diagnostic_false_final_ids'] = sorted(false_finals)
    metrics = {
        'resolved': len(resolved), 'selected': len(ids),
        'non_markup_final_answers': sum(rows[i]['status'] == 'finished' and i not in false_finals for i in ids),
        'false_markup_final_answers': len(false_finals),
        'no_action_finishes': sum(rows[i]['status'] == 'finished' and rows[i]['tool_calls'] == 0 for i in ids),
        'empty_patches': sum(rows[i]['patch_bytes'] == 0 for i in ids),
        'completion_tokens': sum(rows[i]['completion_tokens'] for i in ids),
        'prompt_tokens': sum(rows[i]['prompt_tokens'] for i in ids),
        'cached_tokens': (sum(rows[i]['cached_tokens'] for i in ids)
                          if all(rows[i]['cached_tokens'] is not None for i in ids) else None),
        'median_task_seconds': statistics.median(rows[i]['seconds'] for i in ids),
        'tool_errors': sum(rows[i]['tool_errors'] for i in ids),
    }
    return summary, timing, rows, resolved, metrics


old, old_time, old_rows, old_ok, old_metrics = read_run(args.baseline)
new, new_time, new_rows, new_ok, new_metrics = read_run(args.candidate)
performance = json.loads((args.candidate / 'performance.json').read_text())
report = {
    'baseline_run': old['run_id'], 'candidate_run': new['run_id'], 'selection': selection,
    'baseline_selected_metrics': old_metrics, 'candidate_metrics': new_metrics,
    'candidate_false_final_ids': new['diagnostic_false_final_ids'],
    'rescued_ids': sorted(new_ok-old_ok), 'regressed_ids': sorted(old_ok-new_ok),
    'candidate_timing': new_time, 'candidate_performance': performance,
    'limitations': [
        'Outcome-balanced diagnostic selection; baseline8/16 by construction, not an unbiased score.',
        'Whole-harness comparison: output budgets, tools, recovery and serving scheduler differ.',
        'Original selected tasks ran within a32-task run; no isolated16-task baseline wall time exists.',
        'Token usage includes reasoning, child agents and compaction; input/cached tokens separate.',
        'Final run used pi bash without automatic testbed conda activation; the local repair is not measured.',
        'Server prefix cache was warm from earlier diagnostic runs; no cold-cache comparison is claimed.',
        'Goal continuation was implemented after the final run started and is excluded from its results.',
    ],
}
lines = [
    '# Diagnostic16-task comparison', '',
    f'Frozen baseline `{old["run_id"]}` vs full harness `{new["run_id"]}`.', '',
    'The selected set contains8 original successes,4 normal-final failures,4 truncated cases.',
    'It is a deliberately balanced diagnostic sample. This comparison evaluates the complete bundle;',
    'it does not identify the causal contribution of any single feature.', '',
    '| Measurement | Original selected16 | Full harness16 |', '| --- | ---: | ---: |',
]
for key in old_metrics:
    lines.append(f'| {key} | {old_metrics[key]} | {new_metrics[key]} |')
lines += ['', f'Candidate generation: {new_time["generation_seconds"]:.2f}s; grading: {new_time["grading_seconds"]:.2f}s; total: {new_time["total_seconds"]:.2f}s.',
          'The original16 ran inside a32-task batch, so its subset has no separately measured wall time.',
          f'Rescued: `{json.dumps(report["rescued_ids"])}`.',
          f'Regressed: `{json.dumps(report["regressed_ids"])}`.',
          f'Markup-only false finals (excluded from non_markup_final_answers): `{json.dumps(report["candidate_false_final_ids"])}`.', '',
          '| Instance | Old resolved | New resolved | Old status | New status | Old output | New output |',
          '| --- | --- | --- | --- | --- | ---: | ---: |']
for identifier in ids:
    a,b=old_rows[identifier],new_rows[identifier]
    lines.append(f'| {identifier} | {identifier in old_ok} | {identifier in new_ok} | {a["status"]} | {b["status"]} | {a["completion_tokens"]} | {b["completion_tokens"]} |')
lines += ['', 'Actual server performance and complete machine-readable metrics are in the adjacent JSON report.',
          'Final natural-language answers are operational completion; only the official grader defines resolved.',
          'Partial patches from limited tasks remain eligible for grading. Empty patches count as unresolved.',
          '', '## Measurement limits', '',
          *['- ' + limitation for limitation in report['limitations']], '']
args.output.parent.mkdir(parents=True, exist_ok=True)
args.output.write_text('\n'.join(lines))
args.output.with_suffix('.json').write_text(json.dumps(report,indent=2)+'\n')
print(json.dumps({key:report[key] for key in ['baseline_selected_metrics','candidate_metrics','rescued_ids','regressed_ids','candidate_timing']},indent=2))

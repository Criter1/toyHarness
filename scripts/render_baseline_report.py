"""Render measured baseline evidence; refuses an unfinished generation/grading pipeline."""
import argparse
import json
from pathlib import Path

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('run_dir', type=Path)
parser.add_argument('--output', type=Path, default=Path('docs/baseline-results.md'))
args = parser.parse_args()
run = args.run_dir
load = lambda name: json.loads((run / name).read_text())
timing, summary, performance, manifest = map(load, ['timing.json', 'summary.json', 'performance.json', 'manifest.json'])
if timing['status'] != 'complete':
    raise SystemExit('Pipeline is not complete; no final quality report rendered')
rows = sorted((json.loads(p.read_text()) for p in (run / 'tasks').glob('*/result.json')), key=lambda row: row['instance_id'])
quality = summary['quality']
maximum = max(rows, key=lambda row: row['completion_tokens'])
resolved = set(quality['resolved_ids'])
empty = {row['instance_id'] for row in rows if row['patch_bytes'] == 0}
percent = lambda value: 'unknown' if value is None else f'{100*value:.2f}%'
number = lambda value: 'unknown' if value is None else f'{value:.3f}'
text = f'''# Frozen baseline measurement

Run `{manifest['run_id']}`: {len(rows)} SWE-bench Verified tasks, seed {summary['seed']}, concurrency 16.
Model `{manifest['config']['model']['name']}`, pinned revision
`{manifest['config']['model']['revision']}`, TP=4, FP8 weights/KV, MTP=3, context=200,000.
This is an exploratory subset, not a full SWE-bench Verified score.

| Measurement | Result |
| --- | ---: |
| Official grader resolved | {quality['resolved']}/{quality['selected']} ({percent(quality['resolved_fraction_of_selected'])}) |
| Empty patches, unresolved | {len(empty)} |
| Per-instance grading reports found | {quality['reports_found']} |
| Generation wall time | {timing['generation_seconds']:.2f} s |
| Grading wall time | {timing['grading_seconds']:.2f} s |
| Complete pipeline wall time | {timing['total_seconds']:.2f} s |
| Prompt tokens | {summary['prompt_tokens']:,} |
| Completion tokens, including reasoning | {summary['completion_tokens']:,} |
| Cached prompt tokens | {summary['cached_tokens']} |
| Aggregate output tokens / generation wall second | {summary['output_tokens_per_wall_second']:.2f} |
| Mean server TTFT | {number(performance['mean_ttft_seconds'])} s |
| Client request latency p50 / p95 | {number(performance['model_request_latency_p50_seconds'])} / {number(performance['model_request_latency_p95_seconds'])} s |
| Server prefix-cache hit fraction | {percent(performance['prefix_cache_hit_fraction'])} |
| MTP draft-token acceptance | {percent(performance['mtp_acceptance_fraction'])} |
| Server preemptions | {performance['preemptions']} |

Generation statuses: `{json.dumps(summary['statuses'], sort_keys=True)}`.
A natural-language finish is distinct from grader success. All saved patches, including patches
from output-limit/step-limit/timeout tasks, are submitted to grading. Empty patches are skipped by
the grader and remain unresolved. Unexplained missing grading reports:
`{json.dumps(sorted(set(quality['without_report']) - empty))}`.

The maximum measured per-task output is **{maximum['completion_tokens']:,} tokens** on
`{maximum['instance_id']}`. Twice that measurement is {2*maximum['completion_tokens']:,} tokens;
the user subsequently set the shared task output budget to **200,000 tokens**, including
main-agent, compaction and child outputs.
Input and cached tokens do not consume that budget. Uncertain transport retries are conservatively
charged separately by the new harness.

## Per-task results

| Instance | Generation status | Official resolved | Output tokens | Generation seconds |
| --- | --- | --- | ---: | ---: |
'''
for row in rows:
    graded = ('empty patch' if row['instance_id'] in empty else 'missing report' if row['instance_id'] in quality['without_report'] else str(row['instance_id'] in resolved))
    text += f"| {row['instance_id']} | {row['status']} | {graded} | {row['completion_tokens']} | {row['seconds']:.2f} |\n"
text += '''
## Interpretation and comparison

Baseline behavior is frozen: bash only, FIFO on context overflow, at most 100 model turns,
8192 output tokens per response, and a 1800-second task deadline. The new output budget replaces
the turn cap. The original max-turn/MAX_TURNS=1000 reference is preserved separately.
Output-limit stops motivate explicit finish-reason recovery; token budgets avoid uneven work limits
from differing numbers of small tool calls. The new reliable profile also changes coding tool
capabilities and recovery, so use paired reliable/dynamic/compaction/combined profiles to isolate
feature effects. Subagents have a separate profile. No improvement in quality is claimed before
these configurations are evaluated. Prefix caching metrics are actual server counters; stable
schemas do not imply an unchanged cache after compaction.

Serving startup and prior calibration probes are excluded from generation/grading duration.
Client latency includes queueing. Aggregate throughput includes the long tail of partly idle GPUs.
The counter snapshots cover only this run; a later max_num_seqs=256 restart is a separate serving
configuration and must be recorded for subsequent comparisons.
'''
args.output.parent.mkdir(parents=True, exist_ok=True)
args.output.write_text(text)
print(args.output)

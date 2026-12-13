"""Summarize sampled serving headroom by run stage; not a task-quality report."""
import argparse
import itertools
import json
from datetime import UTC, datetime
from pathlib import Path

parser = argparse.ArgumentParser()
parser.add_argument('samples', type=Path)
parser.add_argument('--output', type=Path)
parser.add_argument('--final-end-utc', help='Exclude later standalone probe traffic from the final-run window')
args = parser.parse_args()
rows = [json.loads(line) for line in args.samples.read_text().splitlines() if line.strip()]
windows = {
    'core_before_strict_probes': ('2026-12-13T12:50', '2026-12-13T13:00'),
    'strict_before_v2_probes': ('2026-12-13T13:02:30', '2026-12-13T13:17'),
    'final_v2': ('2026-12-13T13:18', args.final_end_utc or '2026-12-13T14:00'),
}
result = {
    'source': str(args.samples),
    'caveats': ['60-second sampling can miss brief peaks.',
                'Counter deltas cover each sampled interval, not the full run.',
                'Warm prefix cache persists across restarts of the harness.',
                'Use the parent run before/after metrics for exact performance attribution.'],
    'stages': {},
}
def moment(value):
    parsed = datetime.fromisoformat(value)
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)

for stage, (start, end) in windows.items():
    selected = [row for row in rows if moment(start) <= moment(row['at']) < moment(end)]
    good = [row for row in selected if 'monitor_error' not in row]
    if not good:
        continue
    first, last = good[0], good[-1]
    deltas = {}
    for key in ['num_preemptions_total', 'prefix_cache_hits_total', 'prefix_cache_queries_total',
                'spec_decode_num_draft_tokens_total', 'spec_decode_num_accepted_tokens_total']:
        values = [row[key] for row in good if row.get(key) is not None]
        deltas[key] = values[-1] - values[0] if values and all(b >= a for a,b in itertools.pairwise(values)) else None
    memory = {}
    for row in good:
        for csv in row.get('gpus_csv', []):
            index, used, free, utilization = [int(value.strip()) for value in csv.split(',')]
            entry = memory.setdefault(str(index), {'max_used_mib':used, 'min_free_mib':free})
            entry['max_used_mib'] = max(entry['max_used_mib'],used)
            entry['min_free_mib'] = min(entry['min_free_mib'],free)
    def ratio(numerator, denominator, deltas=deltas):
        return deltas[numerator] / deltas[denominator] if deltas.get(denominator) else None
    result['stages'][stage] = {
        'first_sample':first['at'], 'last_sample':last['at'], 'samples':len(good),
        'monitor_errors':[row['monitor_error'] for row in selected if 'monitor_error' in row],
        'peak_kv_cache_usage_fraction':max(row['kv_cache_usage_perc'] for row in good),
        'peak_running_requests':max(row['num_requests_running'] for row in good),
        'peak_waiting_requests':max(row['num_requests_waiting'] for row in good),
        'gpu_memory_per_device':memory, 'counter_deltas':deltas,
        'prefix_hit_ratio_observed_interval':ratio('prefix_cache_hits_total','prefix_cache_queries_total'),
        'mtp_acceptance_observed_interval':ratio('spec_decode_num_accepted_tokens_total','spec_decode_num_draft_tokens_total'),
    }
text = json.dumps(result,indent=2)+'\n'
if args.output:
    args.output.write_text(text)
else:
    print(text,end='')

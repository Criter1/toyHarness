"""Read-only workload sampling: print JSON records; make no inference requests."""
import argparse
import datetime
import json
import re
import subprocess
import time
from urllib.request import urlopen

parser = argparse.ArgumentParser()
parser.add_argument('--samples', type=int, default=40)
parser.add_argument('--until-utc', default=None)
args = parser.parse_args()
deadline = datetime.datetime.fromisoformat(args.until_utc) if args.until_utc else None

names = ('kv_cache_usage_perc', 'num_requests_running', 'num_requests_waiting',
         'num_preemptions_total', 'prefix_cache_hits_total', 'prefix_cache_queries_total',
         'spec_decode_num_draft_tokens_total', 'spec_decode_num_accepted_tokens_total')
for _ in range(args.samples):
    if deadline and datetime.datetime.now(datetime.timezone.utc) >= deadline:
        break
    row = {'at': datetime.datetime.now(datetime.timezone.utc).isoformat()}
    try:
        with urlopen('http://127.0.0.1:18000/metrics', timeout=10) as response:
            text = response.read().decode()
        for name in names:
            values = [float(line.rsplit(' ', 1)[1]) for line in text.splitlines()
                      if re.match(r'^vllm:' + name + r'(?:\{|\s)', line)]
            row[name] = sum(values) if values else None
        row['gpus_csv'] = subprocess.check_output(
            ['nvidia-smi', '--query-gpu=index,memory.used,memory.free,utilization.gpu', '--format=csv,noheader,nounits'],
            text=True, timeout=10).strip().splitlines()
    except Exception as error:
        row['monitor_error'] = str(error)
    print(json.dumps(row), flush=True)
    time.sleep(60)

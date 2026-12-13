"""Capture non-secret deployment metadata; no generation requests."""

import json
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from urllib.request import urlopen

container = json.loads(
    subprocess.check_output(["sudo", "-n", "docker", "inspect", "loola-qwen38"], text=True)
)[0]
with urlopen("http://127.0.0.1:18000/v1/models", timeout=10) as response:
    models = json.load(response)
record = {
    "captured_at": datetime.now(timezone.utc).isoformat(),  # noqa: UP017 (Oscar Python 3.9)
    "model_revision": "c3a462cc3d38cf351f3b26cbd763469eeb74ef81",
    "container_id": container["Id"],
    "image_id": container["Image"],
    "image_reference": container["Config"]["Image"],
    "args": container["Config"]["Cmd"],
    "started_at": container["State"]["StartedAt"],
    "status": container["State"]["Status"],
    "models": models,
    "gpu_snapshot_csv": subprocess.check_output(
        [
            "nvidia-smi",
            "--query-gpu=index,name,memory.total,memory.used,memory.free",
            "--format=csv",
        ],
        text=True,
    ),
}
Path(sys.argv[1]).write_text(json.dumps(record, indent=2))
print(json.dumps({key: record[key] for key in ("status", "started_at", "models")}, indent=2))

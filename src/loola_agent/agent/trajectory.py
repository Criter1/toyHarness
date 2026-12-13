"""Append-only, fsynced operational events and atomic runtime checkpoints."""

import json
import os
import threading
import time
from pathlib import Path


class Trajectory:
    def __init__(self, path):
        self.path = Path(path)
        self.stream = self.path.open("a")
        self.lock = threading.RLock()

    def emit(self, event):
        with self.lock:
            self.stream.write(
                json.dumps({"recorded_at": time.time(), **event}, ensure_ascii=False) + "\n"
            )
            self.stream.flush()
            os.fsync(self.stream.fileno())

    def close(self):
        self.stream.close()


def save_state(path, state):
    path = Path(path)
    temporary = path.with_suffix(".tmp")
    with temporary.open("w") as stream:
        json.dump(state, stream, ensure_ascii=False)
        stream.flush()
        os.fsync(stream.fileno())
    temporary.replace(path)
    descriptor = os.open(path.parent, os.O_RDONLY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)

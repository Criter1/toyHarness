"""Download and verify the official test split, pinning its resolved HF revision."""

import argparse
import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path

import pyarrow.parquet as pq
from huggingface_hub import HfApi, snapshot_download

REPO = "princeton-nlp/SWE-bench_Verified"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path("data/swe_bench_verified"))
    parser.add_argument("--revision", default="main")
    args = parser.parse_args()
    revision = HfApi().dataset_info(REPO, revision=args.revision).sha
    snapshot_download(
        repo_id=REPO,
        repo_type="dataset",
        revision=revision,
        local_dir=args.output,
        allow_patterns=["README.md", ".gitattributes", "data/test-*.parquet"],
    )
    paths = sorted((args.output / "data").glob("test-*.parquet"))
    ids = [
        value
        for path in paths
        for value in pq.read_table(path, columns=["instance_id"])["instance_id"].to_pylist()
    ]
    if len(ids) != 500 or len(set(ids)) != 500:
        raise ValueError(f"Expected 500 unique tasks; got {len(ids)} rows")
    manifest = {
        "repo_id": REPO,
        "revision": revision,
        "split": "test",
        "rows": len(ids),
        "downloaded_at": datetime.now(UTC).isoformat(),
        "sha256": {
            str(path.relative_to(args.output)): hashlib.sha256(path.read_bytes()).hexdigest()
            for path in paths
        },
    }
    (args.output / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    print(json.dumps(manifest, indent=2))


if __name__ == "__main__":
    main()

from huggingface_hub import snapshot_download

print(
    snapshot_download(
        repo_id="Qwen/Qwen3.8-27B-FP8",
        revision="c3a462cc3d38cf351f3b26cbd763469eeb74ef81",
        local_dir="/model",
        max_workers=4,
        allow_patterns=["*.json", "*.safetensors", "*.txt", "*.jinja", "*.md"],
    ),
    flush=True,
)

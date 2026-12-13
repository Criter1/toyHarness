from pathlib import Path

import vllm

root = Path(vllm.__file__).parent
print("vLLM root:", root)
for relative in ["model_executor/models/qwen3_5.py", "config/model.py", "config/cache.py"]:
    path = root / relative
    if path.exists():
        lines = path.read_text().splitlines()
        for i, line in enumerate(lines):
            if any(
                term in line
                for term in [
                    "mamba_cache_mode",
                    "supports_mamba_prefix",
                    "supports_mamba",
                    "enable_prefix_caching",
                ]
            ):
                print(relative, i + 1, "\n".join(lines[max(0, i - 2) : i + 5]))

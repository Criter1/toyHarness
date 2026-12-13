#!/usr/bin/env bash
# Run ON Oscar; only creates this task's container. Never stops other workloads.
set -euo pipefail
ROOT=/home/benchmark/loola-serving
IMAGE=vllm/vllm-openai@sha256:e4f88a835143cd22aee2397a26ec6bb80b3a4a6fe0c882bcbc63822904766089
NAME=${NAME:-loola-qwen38}
# User-selected cap: 200,000 tokens. Baseline runner concurrency remains 16.
# Scheduler cap 256 was deployed after the first baseline fully finished.
MAX_MODEL_LEN=${MAX_MODEL_LEN:-200000}
MAX_NUM_SEQS=${MAX_NUM_SEQS:-256}
GPU_MEMORY_UTILIZATION=${GPU_MEMORY_UTILIZATION:-0.92}
KV_CACHE_DTYPE=${KV_CACHE_DTYPE:-fp8}
# Qwen links to this recipe; recommended MTP draft count is 3:
# https://recipes.vllm.ai/Qwen/Qwen3.8-27B
sudo -n docker run -d --name "$NAME" \
  --gpus all --ipc=host \
  -p 127.0.0.1:18000:8000 \
  --ulimit memlock=-1 --ulimit stack=67108864 \
  -e HF_HOME=/cache/huggingface \
  -e VLLM_CACHE_ROOT=/cache/vllm \
  -e VLLM_NO_USAGE_STATS=1 \
  -v "$ROOT/model-fp8:/model:ro" \
  -v "$ROOT/cache:/cache" \
  "$IMAGE" /model \
  --served-model-name Qwen/Qwen3.8-27B-FP8 \
  --host 0.0.0.0 --port 8000 \
  --tensor-parallel-size 4 \
  --disable-custom-all-reduce \
  --dtype bfloat16 \
  --language-model-only \
  --max-num-seqs "$MAX_NUM_SEQS" \
  --max-model-len "$MAX_MODEL_LEN" \
  --max-num-batched-tokens 8192 \
  --gpu-memory-utilization "$GPU_MEMORY_UTILIZATION" \
  --kv-cache-dtype "$KV_CACHE_DTYPE" \
  --enable-chunked-prefill \
  --enable-prefix-caching \
  --enable-prompt-tokens-details \
  --enable-per-request-metrics \
  --mamba-cache-mode align \
  --speculative-config '{"method":"mtp","num_speculative_tokens":3}' \
  --enable-auto-tool-choice --tool-call-parser qwen3_coder \
  --reasoning-parser qwen3

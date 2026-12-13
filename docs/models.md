# Model shortlist — 2026-12-13

Actual user-selected deployment: **Qwen3.8-27B-FP8, FP8 KV, TP=4, MTP=3,
200000 context,16 concurrent sequences**. It is running on Oscar; see
[measured serving configuration](oscar-serving.md). The shortlist below records the earlier research.

Recommendation for the first quality baseline: **Qwen3.8-27B**, BF16, two GPUs per replica.
Compare with **Qwen3.6-35B-A3B** as the sparse speed candidate. Treat **Qwen4-35B-A3B** as
an additional candidate after checking its newer serving stack on Ada. No local GPU timing
or agent evaluation has been performed; these are deployment hypotheses, not measured winners.

| Model | SWE-bench Verified | SWE-bench Pro | Terminal benchmark | Source |
| --- | ---: | ---: | --- | --- |
| Qwen3.6-35B-A3B | 73.4 | 49.5 | 51.5 (2.0) | [model card](https://huggingface.co/Qwen/Qwen3.6-35B-A3B) |
| Qwen3.6-27B | 77.2 | 53.5 | 59.3 (2.0) | [model card](https://huggingface.co/Qwen/Qwen3.6-27B) |
| Qwen3.8-27B | Not established here | 61.7 | 73.0 (2.1) | [model card](https://huggingface.co/Qwen/Qwen3.8-27B) |
| Qwen4-35B-A3B | Not established here | Not established here | 21.2 (4.1, community/AA result) | [model card](https://huggingface.co/Qwen/Qwen4-35B-A3B) |

Scores are source-reported, not our results. Terminal-Bench 2.0/2.1/4.1 are different tasks and
cannot be ranked by these raw percentages. Qwen3.6 SWE evaluations use an internal scaffold;
Qwen3.8 Pro uses Claude Code and a corrected Pro set. Cross-card improvements mix model and
harness effects; published scores only justify a shortlist, not a prediction of our resolved rate.

## Four L40S

Each card has 48 GB, 864 GB/s bandwidth and PCIe Gen4 x16, without NVLink
([NVIDIA specifications](https://www.nvidia.com/en-us/data-center/l40s/)).
192 GB total is distributed across four cards, not a single memory pool.

27B BF16 weights are roughly 54 GB decimal before vision/MTP/runtime overhead; 35B roughly 70 GB.
Start with **2 replicas × TP=2** at 32K context for parallel independent tasks. Also measure
TP=4 for latency/context capacity; PCIe synchronization means four-way TP need not be fastest.
Compare **4 replicas × TP=1 FP8** only after verifying checkpoint/kernel compatibility, memory
headroom, and quality against BF16. Raw parameter arithmetic does not account for KV cache,
CUDA graphs, batching, attention implementation or MoE kernels. Do not promise tok/s without a run.

Qwen4 is not simply a 35B checkpoint: 35B + 20B n-gram embeddings + 2B MTP. Its
[vLLM recipe](https://recipes.vllm.ai/Qwen/Qwen4-35B-A3B) reports GPU weights of 39.7 GB FP8 /
72.7 GB BF16 and host n-gram storage of 20.5 / 41 GB, respectively. It currently requires a nightly
vLLM build; the shown default targets newer GPUs and uses NVFP4 KV cache. Do not copy that default
onto L40S without verifying Ada support. The host-offloaded embeddings also require RAM headroom.

The [Qwen3.8 recipe](https://recipes.vllm.ai/Qwen/Qwen3.8-27B) documents `qwen3_coder` tool parsing
and `qwen3` reasoning parsing. Pin the exact serving image digest and model revision after a
successful server smoke test. Serving dependencies belong on the GPU host, not this macOS venv.

## Decision experiment

1. Fix 20–50 task IDs, context/output limits, sampling and scaffold; all feature flags off.
2. Check chat/tool protocol, long-input memory, prefix caching and concurrency 1/2/4/8.
3. Measure resolved rate, task wall time, prompt/output/cached tokens, TTFT and tasks/hour.
4. Select the quality/throughput tradeoff; then run the independent feature ablations with that
   model fixed. Do not simultaneously change model, quantization, context size and compaction.
5. Include summarizer tokens and latency in compaction costs. Keep a held-out evaluation set.

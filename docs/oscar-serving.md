# Oscar serving — Qwen3.8-27B-FP8

Status: **running at max-num-seqs=256**, deployed after baseline generation and grading completed.
The original baseline ran at max-num-seqs=16; both profiles and their evidence are recorded below.
These are serving measurements, not SWE-bench accuracy results.

## Reproducibility

- Model: `Qwen/Qwen3.8-27B-FP8`.
- Revision: `c3a462cc3d38cf351f3b26cbd763469eeb74ef81`.
- Weight files: 30,866,866,928 bytes, downloaded from official Hugging Face repository.
- Runtime: vLLM 0.25.1, PyTorch 2.11.0+cu130, Transformers 5.13.1.
- Image: `vllm/vllm-openai@sha256:e4f88a835143cd22aee2397a26ec6bb80b3a4a6fe0c882bcbc63822904766089`.
- Hardware: 4× NVIDIA L40S, reported 46,068 MiB/card; driver 570.211.01.
- Model/config/artifacts live under `/home/benchmark/loola-serving` on Oscar.
- Server container: `loola-qwen38`; endpoint on Oscar: `http://127.0.0.1:18000/v1`.
- Reproduction script: `deploy/oscar/start.sh` (run on Oscar).

MTP uses `method=mtp`, `num_speculative_tokens=3`, following the
[official vLLM recipe linked by Qwen](https://recipes.vllm.ai/Qwen/Qwen3.8-27B).

Weights are official block-scaled FP8. Attention KV-cache is FP8. `--dtype bfloat16` specifies
activation/non-quantized operation dtype; it does not dequantize the checkpoint into BF16 storage.
Hybrid linear-attention SSM state uses the model/runtime default dtype (float32), not FP8.

The checkpoint has no calibrated `k_scale`/`v_scale` weights. This deployment follows the
recipe's default unit KV scales; it is **not calibrated** and no BF16-equivalent quality claim
is made. Quality results must name this FP8 serving configuration.

## Runtime observations

- FP8 weights and MTP load successfully: 7.25 GiB per GPU reported by vLLM.
- FP8 matmul selects TritonFp8BlockScaledMMKernel; attention selects FlashInfer on Ada.
- TP=4 over PCIe uses NCCL; custom all-reduce disabled explicitly (unsupported for >2 PCIe GPUs).
- Prefix caching enabled with `mamba-cache-mode=align`; `all` is rejected by this model in v0.25.1.
- Physical cache blocks are 1,600 tokens because attention pages must accommodate hybrid SSM state.
- Runtime reports default FP8 matmul tuning configs for L40S; these are functional but not
  proven optimal. Initial kernel/graph compilation is substantially slower than warm starts.
- Qwen chat template accepts `xhigh` (default), `medium`, `low`. `high` is rejected.
- Preserve thinking in multi-turn messages (`preserve_thinking=true`, default) for consistent
  model behavior and serialized prefixes.

## Probe interpretation

`protocol_probe.py`: text response and complete tool-call/result roundtrip.
`thinking_probe.py`: xhigh reasoning response and generated Python syntax, without executing code.
`probe.py`: synthetic independent token prompts, cold/warm runs, request usage/latency and sampled
cache/preemption/MTP metrics. It measures serving capacity and prefix reuse, not coding quality.

## Context decision

Startup profiling at 262,144 reported 32.01 GiB KV memory per GPU and 3,612,900 logical token
slots, or 13.78 full-length requests. A 180,224-token cap was initially proposed for ~20% spare
capacity at 16 fully populated sequences. The user explicitly chose **200,000 tokens** instead,
accepting that not all 16 requests reach the cap simultaneously and future compaction will help.
The validated baseline server follows that instruction: `MAX_MODEL_LEN=200000`, `max-num-seqs=16`.
Final profiling at 200,000 reports **3,524,285 logical token slots**, or **17.62** full-length
requests, with **32.01 GiB KV memory per GPU**. 16×200,000 = 3,200,000 slots, about **9.2%** below
that capacity. Cached histories, SSM snapshots, speculative lookahead and scheduler behavior
still affect practical occupancy. Sixteen simultaneous 200K histories were not stress-tested.

## Initial completed cold/warm test

Same FP8/MTP/TP/cache settings; API cap was still262144 during this initial test. Sixteen
independent32,768-token synthetic prompts, then the same prompts with16 tokens appended;
128 completion tokens each. No unrelated inference traffic during measurement.

| Measurement | Cold | Warm |
| --- | ---: | ---: |
| Batch wall time | 103.59s | 11.07s |
| Aggregate output tokens/s, including prefill | 19.77 | 185.02 |
| Mean server TTFT, including queue | 55.99s | 5.61s |
| Prefix tokens hit / queried | 0 / 2,490,368 | 486,400 / 524,544 (92.73%) |
| Draft-token acceptance | 86.56% | 88.04% |
| Peak sampled KV use | 14.15% | 21.53% |
| Peak running requests | 11 | 16 |
| Errors / preemptions | 0 / 0 | 0 / 0 |

Cold prefix query counter includes repeated scheduler lookups, so it exceeds submitted prompt
tokens; do not interpret it as unique input token volume. Warm cache reuse is observed, not assumed.
VRAM after allocation was44,029 MiB/GPU (~1.4GiB free as reported by nvidia-smi); utilization remains0.92.

Chat and complete tool-call/result roundtrip passed. Xhigh thinking returned reasoning and a
syntactically valid requested Python function (152 completion tokens). This is a protocol/syntax
smoke test, not execution-based coding accuracy.


## Final 200K server validation

- Final model limit confirmed through `/tokenize`: **200000**.
- Final container started at11:47:10.097 UTC and API became ready at11:52:26.136 UTC:
  **316.04s startup**, including compile/profile/warmup at the changed context limit.
  This setup time is separate from baseline task runtime.
- TP=4, max-num-seqs=16, max-num-batched-tokens=8192, GPU memory utilization=0.92.
- Official FP8 weights, FP8 KV, MTP with 3 draft tokens, prefix caching in `align` mode.
- Per-request cached-token details and timing metrics enabled.
- Final chat and tool-result roundtrip passed.
- `/tokenize` accepts messages, tools, `add_generation_prompt=true` and
  `chat_template_kwargs={reasoning_effort:xhigh, enable_thinking:true, preserve_thinking:true}`.
  Probe returned consistent `count=321`, 321 token IDs, `max_model_len=200000`.
- Final long-context probe: one independent 180,000-token prompt +128 generated tokens, then
  16 tokens appended and another128 generated tokens. Cold **44.93s**, warm **2.09s**.
  Warm cache usage report: **177,600/180,016 cached input tokens (98.66%)**.
  TTFT **43.56s cold /0.80s warm**. No errors or preemptions.
- Initial 16×32K test above confirms simultaneous16-request execution and prefix reuse with
  these precision/MTP settings; its API cap was262144, before the final user-selected limit.

Response `metrics` fields (all timing values are milliseconds):
`time_to_first_token_ms`, `generation_time_ms`, `queue_time_ms`, `mean_itl_ms`,
`tokens_per_second`. The last field includes TTFT in the observed sample; do not call it
decode-only speed. Cached tokens are `usage.prompt_tokens_details.cached_tokens`.

## Artifacts and access

Local evidence is in `deploy/oscar/results/`: initial16×32K and final180K cold/warm JSON,
Prometheus before/after snapshots and samples, protocol results, API contract, startup log and
non-secret runtime metadata. No generated reasoning or generated code is saved in these probes.
Remote evidence: `/home/benchmark/loola-serving/results/` and `/home/benchmark/loola-serving/logs/`.

The server binds host loopback only. From this Mac, an access tunnel can be opened with:

```sh
tsh ssh --no-relogin -L 18000:127.0.0.1:18000 benchmark@192.0.2.10
```

Use `http://127.0.0.1:18000/v1`, model `Qwen/Qwen3.8-27B-FP8`.
The currently running container has no automatic restart policy; no lifecycle mutations were
made after the baseline began. The parent runner owns all subsequent inference traffic.

## Scheduler cap 256 — deployed after baseline completion

The first baseline finished generation and grading at 2026-12-13 12:31:58 UTC.
The replacement container started at 12:32:42 UTC and reached application startup
at 12:37:15 UTC (about **273 seconds**, including imports/load/compilation/profile).
The old stopped container is retained as `loola-qwen38-baseline16-complete`.
The new running container retains the name `loola-qwen38` and loopback endpoint.

Only the requested scheduler limit changed to **max-num-seqs=256**. Context remains
200000, TP4, official FP8 weights/FP8 KV, MTP3, batch-token budget8192 and memory
utilization0.92. The runner concurrency remains16. `start.sh` now defaults
`MAX_NUM_SEQS=256`; set `MAX_NUM_SEQS=16` to reproduce the previous serving config.

New startup measurements:

- KV memory: **29.82 GiB per GPU**, down from32.01 GiB.
- Logical KV capacity: **3,284,285 tokens**, down6.81% from3,524,285.
- `cache_config_info.num_gpu_blocks`: **2,299**, down from2,467; attention block
  size1,600 and Mamba block size16. These hybrid cache blocks should not be
  converted to logical capacity by multiplying the attention block size alone.
- Reported full-context concurrency: **16.42×200,000 tokens**.
- CUDA graph capture: **1.68 GiB**, 15 seconds; graph capture sizes extend to512.
- GPU snapshot before probes:43,227 MiB used and2,242 MiB free per card.

At16 fully occupied200K contexts,3.2 million logical slots leave only **2.57%**
of this profiled capacity. Cached histories, SSM state and speculative lookahead
still affect occupancy. The larger scheduler cap **does not** provide256 full
200K histories; that would require51.2 million logical slots. No other setting
was raised to recover the reduced KV headroom. Compaction should keep practical
active histories below that limit.

Short validation passed: chat arithmetic and a complete tool-call/result roundtrip.
Two independent4,096-token prompts generated64 tokens each, followed by the same
prompts with16 tokens appended. Cold phase6.45s; warm1.57s. Warm usage reported
1,600 cached tokens per request (38.91% of4,112); the coarse1,600-token hybrid
cache blocks constrain reuse for such short prompts. Prometheus counters confirm
MTP accepted **182/222 draft tokens (81.98%)** across both phases and **zero
preemptions**. These tiny serving probes establish function, not throughput at256
simultaneous requests or coding quality. One-second samples can miss the short
warm phase and are not a reliable warm peak-occupancy measurement.

Evidence: `deploy/oscar/results/seq256/` contains exact runtime args, model revision,
startup log, GPU snapshot, protocol results and before/cold/warm metrics plus JSON
usage. The endpoint was released to the parent harness after these probes; no
further load tests were run.

## Strict tool calling — installed-source inspection

Read-only inspection of the running pinned image confirms vLLM0.25.1 and
xgrammar0.2.3. `qwen3_coder` aliases `Qwen3EngineToolParser`, which declares
`structural_tag_model="qwen_3_coder"`. The API process has no
`VLLM_ENFORCE_STRICT_TOOL_CALLING` environment override; its installed default
is true. With `tool_choice="auto"`, vLLM returns no structural tag unless at
least one advertised function has `strict:true`. When enabled, the Qwen XML
builder creates literal function-name tags only for advertised functions and
uses each function's parameter schema inside that tag. Once the exact trigger is reached, constraints cover
outer function names as well as arguments. An arbitrary string field inside
a dispatcher still needs an enum or harness validation to restrict inner tool
names. Reasoning text remains free before the constrained tool/text suffix.

This matches the [versioned vLLM documentation](https://docs.vllm.ai/en/v0.25.1/features/tool_calling/#constrained-decoding-behavior).
Exact installed-source hashes, relevant line excerpts and the filtered process
environment result are saved in `results/seq256/strict-installed-source.json`.
This inspection made no inference requests; the parent separately owns strict
inference probes and the subsequent experiment restart.

**Auto-mode limitation found during the strict run:** the installed Qwen builder
uses the complete trigger `<tool_call>\n<function=`, while `TriggeredTagsFormat`
allows arbitrary text until that exact trigger. Its free-text excludes contain
only `<think>` and `</think>`. Malformed tool-like text such as
`<tool_call>\n<parameter=invoke_tool>...` never enters the constrained branch
and may therefore arrive as plain content with no parsed tool calls. The parent
observed two such false-final candidates in the strict run. Strict auto protects
properly triggered calls; it does **not** make all malformed XML impossible or
prove that a no-tool response is a legitimate finish. Harness protocol validation
and bounded repair remain necessary. `required` uses mandatory tag sequences,
but permanently forcing tools would also remove the agent's ordinary final-answer
path. No parser/server patch or additional inference was performed here.

## Headroom observed during the final 16-task workload

A read-only sampler polled Prometheus and nvidia-smi approximately every60seconds.
For final run `20261213T131745Z-324900ba`, the clean sampled window is
**13:18:31–13:48:10 UTC, 30 samples** on2026-12-13. The subsequent standalone
memory probe is excluded using an exclusive cutoff of13:48:59.052561UTC; the
probe subprocess actually started at13:49:26.319655UTC, after main generation
and grading completed at13:48:49.705994UTC.

| Observed serving metric | Final workload window |
| --- | --- |
| Peak reported active KV usage | 21.3229% |
| Peak sampled running requests | 14 |
| Peak sampled waiting requests | 0 |
| Preemptions in observed interval | 0 |
| Maximum GPU memory used, each card | 43,631 MiB |
| Minimum GPU memory free, each card | 1,838 MiB |
| Prefix cache hits / queries in interval | 25,843,200 / 27,464,428 (94.10%) |
| MTP accepted / draft tokens in interval | 350,784 / 527,809 (66.46%) |

No monitor errors occurred. The sampled workload had ample active KV capacity;
no serving queue/preemption/OOM evidence appeared. Sixty-second polling can miss
brief peaks and does not establish256-request capacity. GPU memory was already
reserved for the cache, so stable GPU allocation is expected while active block
occupancy varies. Reusable prefix blocks persisted across harness restarts: this
was a **warm-cache** run. Interval counters omit the first seconds before the
first sample; the parent run's exact before/after metrics remain authoritative
for run totals and performance attribution.

Evidence: `deploy/oscar/results/seq256/full16-watch.jsonl`,
`full16-watch-stages.json`, and `full16-watch-summary.json`. The raw stream also
contains earlier aborted experiments and the later probe; only the `final_v2`
summary window above is used for these figures.

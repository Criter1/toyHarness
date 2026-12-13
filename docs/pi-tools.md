# Vendored pi tools

The experimental harness can reuse the **actual JavaScript implementations** of
read, edit, write, bash, grep, find and ls from the user's installed
`@earendil-works/pi-coding-agent@1.7.0`. This directory is a small headless
runtime, not a reimplementation of pi's tools. It does not load the user's
extensions, credentials or session data. Harness feature flags and stable
meta-tool dispatch are implemented separately by the parent harness.

## Bridge contract

Run only inside an isolated task container:

```sh
/opt/loola-tools/bin/node /opt/loola-tools/bridge.mjs
```

The process reads one JSON request from stdin, writes exactly one JSON response
to stdout, then exits. UI renderers and runtime executable downloading are
removed. Use `vendor/pi-tools/catalog.json` to discover schemas without requiring
Node on the harness host. Catalog content is checked against live bridge output.

```json
{"action":"catalog"}
```

Returns `{"tools":[{"name":"read","description":"...","parameters":{},"promptGuidelines":[]}]}`.
`promptGuidelines` is optional. The seven tool names and schemas are upstream's;
`edit` accepts `{path, edits:[{oldText,newText}]}` with unique, disjoint matches
against the original file. Native preparation also accepts pi's legacy edit form.

```json
{"action":"invoke","name":"read","args":{"path":"src/example.py","offset":1,"limit":100},"cwd":"/testbed","timeout_seconds":120,"max_output_bytes":16384,"max_output_lines":400}
```

Invocation response:

```json
{"content":[{"type":"text","text":"..."}],"isError":false,"artifacts":[{"path":"/tmp/loola-artifacts/pi-output-....txt","kind":"requested_output"}]}
```

Optional native `details` and shell `structuredContent` preserve truncation,
exit-code and duration metadata when they fit. Responses that exceed the budget
replace these details with a bounded text preview and artifact links. Artifact
kinds: `requested_output`, `full_output`, `full_source`, `full_result`.

Failures use the same envelope plus:

```json
{"isError":true,"error":{"code":"edit_match_error","message":"...","retryable":false}}
```

Codes include `invalid_request`, `invalid_arguments`, `unknown_tool`,
`path_not_found`, `permission_denied`, `edit_match_error`, `tool_timeout`,
`tool_exit_error`, `unsupported_input`, `tool_unavailable`, `infrastructure_error`
and generic upstream `tool_error`. The harness should treat missing runtime tools
and infrastructure errors as setup/runtime failures, not ask the model to install
software. No tool invocation is automatically retried. Bash uses the smaller of
its native timeout argument and the envelope deadline; subprocess groups are
handled by the native pi shell backend. The harness should also enforce an outer
container-exec deadline for catastrophic runtime hangs.

## Output and artifacts

Defaults and hard upper limits are **16,384 UTF-8 bytes for the entire serialized
invocation response, including its trailing newline**, and **400 model-facing
text lines**. Lower budgets are accepted (minimum 1,024 bytes/one line). The
catalog is a control-plane response and is not subject to invocation truncation.
Native truncation happens before the final envelope check; even large edit diffs
and escaped/multibyte strings are subject to the final byte bound.

Full artifacts use `/tmp/loola-artifacts`, mode 0700 directory/0600 files.
`LOOLA_ARTIFACT_DIR` is a test-only location override supplied by the harness
environment, not an invocation argument. Full search/list output means all
results requested by the tool's **semantic limit**, before display truncation;
raise `limit` to request more matches. Search artifacts retain long lines.
Truncated reads save the entire source and preserve the native pagination advice.
Artifacts are inside the same task container and can be read in later calls;
the harness must retain/copy them if it destroys that container. Image input is
explicitly unsupported in this text-only benchmark runtime.

## Reproducible Linux runtime

```sh
python3 scripts/build_pi_runtime.py
```

Requires local Python >=3.11, npm and curl. The script builds
`vendor/pi-tools/runtime-linux-x64/`, refusing to overwrite an existing directory.
Copy that whole directory into **new** task containers as `/opt/loola-tools`.
The builder does not deploy or change benchmark images. It pins:

| Component | Version |
| --- | --- |
| pi coding-agent sources | 1.7.0 |
| Node Linux x86_64 | 24.22.3 |
| ripgrep static musl | 14.1.1 |
| fd static musl | 10.3.0 |
| typebox | 1.3.27 |
| diff | 8.0.4 |
| minimatch | 11.0.3 |
| cross-spawn | 7.0.6 |

Downloads have pinned SHA-256 checks (Node official SHASUMS256, ripgrep published
checksum, fd GitHub release asset digest). npm transitive dependencies and
integrities are locked; install scripts are disabled. Linux Node requires a
compatible glibc (>=2.28); rg/fd are musl static executables. Built runtime includes
`runtime-manifest.json`, original licenses and dependency licenses. Source hashes
and the precise adaptation list are in `vendor/pi-tools/provenance.json` and
`vendor/pi-tools/MODIFICATIONS.md`. The MIT license was retrieved from the
upstream repository because the installed npm package omitted a LICENSE file.

## Validation

```sh
npm ci --ignore-scripts --prefix vendor/pi-tools
python3 -m unittest tests/test_pi_tools.py -v
```

Local contracts cover unique/non-overlapping edit failures without mutation,
successful exact edits, read pagination, full truncated sources, Unicode byte
bounds, complete bash artifacts, large edit diff artifacts, schema errors,
command exit errors, timeouts and full long grep lines. `find` is skipped locally
when fd is unavailable; `vendor/pi-tools/smoke_runtime.py` exercises all seven
real tools in a disposable Linux task-image container with no network/GPU and
CPU/memory/PID limits. Its runtime/image arguments must be supplied explicitly.

Completed 2026-12-13: **9 local tests passed, 1 skipped** (fd absent locally).
The Linux smoke passed **all seven tools** in the official
`swebench/sweb.eval.x86_64.sympy_1776_sympy-17655:latest` image on Oscar, with
network disabled, no GPU, one CPU, 512 MiB RAM, 64 PIDs and read-only rootfs.
It verified a 2,000-line full bash artifact with a 2,048-byte/20-line response
budget. Its disposable container was removed. Runtime is ready at
`/home/benchmark/loola-pi-tools-runtime` on Oscar; the active baseline was unchanged.

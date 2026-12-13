# Headless pi tools adapter

Source: installed `@earendil-works/pi-coding-agent@1.7.0`, repository
https://github.com/earendil-works/pi, MIT. `provenance.json` records SHA-256
of each original distributed JavaScript file and the vendored file.
`LICENSE.upstream` is the repository MIT license retrieved from its main branch
on 2026-12-13; the npm distribution omits that license file.

Native edit matching/diff generation, mutation queue, BOM/newline handling,
read pagination, shell execution/process cleanup, output accumulator,
search algorithms and path handling are retained. Changes:

- TUI renderers replaced by empty headless adapters; image processing rejected.
- Runtime config points to the adjacent bin directory. Tool lookup only finds
  preinstalled `rg`/`fd`; no runtime network access or package downloading.
- Default display caps become 16 KiB/400 lines, configurable downwards by bridge.
- Output files use `/tmp/loola-artifacts` (0700 directory, 0600 files).
- grep/find/ls stream their requested results into artifacts before display
  truncation. Native semantic result limits still apply; raising `limit` is
  required to request more matches. grep artifacts preserve full long lines.
- Bridge validates schemas, applies deadlines, maps errors, and bounds the whole
  serialized response including diffs/metadata. Full responses that exceed this
  bound are saved. Truncated reads also save the full source file.
- Pi session-environment injection is disabled through the upstream option.
- Shell structured output omits its duplicate output string but retains exit
  code, duration and truncation information; full output stays in artifacts.

Each dependency is installed using the pinned npm lockfile with install scripts
 disabled. Dependency licenses remain in node_modules. Runtime builder copies
Node, rg and fd licenses and emits a manifest with archive and executable hashes.

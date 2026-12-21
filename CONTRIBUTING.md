# Contributing

## Setup

```sh
make setup      # uv sync
make check      # ruff + pytest, no network
```

To try a change on a real build, add your checkout to a brain repository with
`uv add --editable ../obsidian-vault-docsbrain`, then run `make sync PRODUCTS=<slug>` there.

## Layout

- `docsbrain/core/`: source-agnostic. Do not put rules for one docs source here.
- `docsbrain/adapters/snooty/`: Snooty RST (mongodb/docs): `rst.py` converter,
  `toc.py` navigation reader, `rstspec.py` role definitions.
- `docsbrain/adapters/mdx/`: MDX docs repositories (`content/<source>/`, nav data JSON).
- `tests/`: unit tests with small hand-written samples. Never copy upstream
  pages into tests (licence). `tests/fixtures/config` is an example brain config.

## Changing the converter

1. Find an example in `brain/_meta/build-report.md` (warnings by kind, links
   that stayed external, unsupported directives and roles).
2. Write a failing test in `tests/test_rst.py` with a minimal sample.
3. Fix `rst.py`, run `make check`, then `make build PRODUCTS=<slug>` in a brain and read the
   affected notes and the build report.

## Adding a docs source

Write an adapter in `docsbrain/adapters/<name>/` implementing
`docsbrain.adapters.base.Adapter`, register it in `docsbrain/adapters/__init__.py`,
and write a `brain.yaml` for it. The core handles links, hubs, organisation,
the index and Obsidian.

## Commits and issues

Work is tracked in GitHub issues. Use Conventional Commits and reference the
issue (`Refs #4`). Never commit `brain/` content or `.cache/`.

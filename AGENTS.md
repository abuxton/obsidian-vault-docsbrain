# Agent guide: docsbrain toolkit

This repository is the toolkit only. Brains (vault repositories) depend on it.

- Run `make check` before committing (ruff + pytest, no network).
- Keep `docsbrain/core` free of anything specific to one docs source. Put
  source-specific behaviour in an adapter (`docsbrain/adapters/<name>`), or
  make it a generic option driven by the brain's config or taxonomy.
- Never copy upstream docs content into this repository, tests included. Use
  small hand-written samples.
- Never run upstream code (Makefiles, JavaScript, TypeScript). Read it as data.
- Anything that touches the user's apps or settings (Obsidian) must explain
  only by default and act only with an explicit `-y`.
- Commits: Conventional Commits, with a reference to the issue.

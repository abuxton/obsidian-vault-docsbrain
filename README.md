# obsidian-vault-docsbrain

**docsbrain** turns a documentation repository into an
[Obsidian](https://obsidian.md) vault, a "brain" that people browse and agents
read as plain Markdown files. Every page becomes a note, and links between
pages become wikilinks. The site navigation becomes hub notes, and notes are
tagged and coloured by product, type and edition. A machine-readable index
(`_meta/index.jsonl`) and an agent guide come with every vault.

This repository holds only the toolkit. Each brain lives in its own repository,
which holds its config and depends on this package:

| Brain | Docs source | Adapter |
| --- | --- | --- |
| [obsidian-vault-mongodb](https://github.com/abuxton/obsidian-vault-mongodb) | [mongodb/docs](https://github.com/mongodb/docs) (Snooty RST) | `snooty` |
| [obsidian-vault-hashicorp](https://github.com/abuxton/obsidian-vault-hashicorp) | [hashicorp/web-unified-docs](https://github.com/hashicorp/web-unified-docs) (MDX) | `mdx` |

## How it works

```
config/brain.yaml ─► adapter: pick the latest version, sparse checkout, convert pages, read the nav
                          │
                          ▼
core: links → wikilinks · notes · navigation hubs · product, type and edition hubs
      · Home · licence · Obsidian colours · _meta index and build report
```

- **core** (`docsbrain/core`) knows nothing about any docs source.
- **adapters** (`docsbrain/adapters/<name>`) read one kind of docs source.
  They pick versions, convert pages to Markdown and read the navigation.

See [docs/DESIGN.md](docs/DESIGN.md) for the details.

## Use it in a brain repository

A brain repository has `config/brain.yaml` (plus an optional taxonomy) and a
Makefile, and adds docsbrain as a dependency:

```sh
uv add "docsbrain @ git+https://github.com/abuxton/obsidian-vault-docsbrain@v0.1.0"
uv run docsbrain status
uv run docsbrain sync          # fetch upstream and build brain/
uv run docsbrain open          # explains only; add -y to register the vault in Obsidian
```

Commands run from the brain repository (or any folder below it). docsbrain
finds `config/brain.yaml` there, keeps upstream data in `.cache/` and writes
the vault to `brain/`.

## Develop

```sh
make setup
make check     # ruff + pytest, no network
```

To try a change against a brain, point the brain at your checkout:
`uv add --editable ../obsidian-vault-docsbrain` (and don't commit that change).

## Licence

The toolkit is [MIT](LICENSE). Docs content belongs to its owners and keeps
its own licence. Brains build it locally and do not commit it. Each brain's
`brain.yaml` states the content licence, and every generated note carries the
attribution.

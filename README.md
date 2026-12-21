# obsidian-vault-docsbrain

[![CI](https://img.shields.io/github/actions/workflow/status/abuxton/obsidian-vault-docsbrain/ci.yml?branch=main&label=CI)](https://github.com/abuxton/obsidian-vault-docsbrain/actions/workflows/ci.yml)
[![Latest tag](https://img.shields.io/github/v/tag/abuxton/obsidian-vault-docsbrain?sort=semver)](https://github.com/abuxton/obsidian-vault-docsbrain/tags)
[![License](https://img.shields.io/github/license/abuxton/obsidian-vault-docsbrain)](https://github.com/abuxton/obsidian-vault-docsbrain/blob/main/LICENSE)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-3776AB?logo=python&logoColor=white)](https://www.python.org)
[![Obsidian](https://img.shields.io/badge/Obsidian-vault-7C3AED?logo=obsidian&logoColor=white)](https://obsidian.md)

**docsbrain** turns a documentation repository into an
[Obsidian](https://obsidian.md) vault, a "brain" that people browse and agents
read as plain Markdown files. Every page becomes a note, and links between
pages become wikilinks. The site navigation becomes hub notes, and notes are
tagged and coloured by product, type and edition. A machine-readable index
(`_meta/index.jsonl`) and an agent guide come with every vault.

This repository holds only the toolkit. Each brain lives in its own repository,
which holds its config and depends on this package. Adapters read these kinds
of docs source:

| Docs source format | Example upstream | Adapter |
| --- | --- | --- |
| Snooty RST | [mongodb/docs](https://github.com/mongodb/docs) | `snooty` |
| MDX | a repository with `content/<source>/` folders, `*-nav-data.json` and `redirects.jsonc` | `mdx` |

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

A brain whose source is not a docs site (books, data files) brings its own
adapter from its own repository, either a docs-site `Adapter` or a
`VaultAdapter` that writes the notes itself while docsbrain adds the shared
Obsidian side. See [Adapters](docs/ADAPTERS.md#a-brains-own-adapter).

## Use it in a brain repository

A brain repository has `config/brain.yaml` (plus an optional taxonomy) and a
Makefile, and adds docsbrain as a dependency:

```sh
uv add "docsbrain @ git+https://github.com/abuxton/obsidian-vault-docsbrain@v0.8.0"
uv run docsbrain status
uv run docsbrain sync          # fetch upstream and build brain/
uv run docsbrain open          # explains only; add -y to register the vault in Obsidian
```

Commands run from the brain repository (or any folder below it). docsbrain
finds `config/brain.yaml` there, keeps upstream data in `.cache/` and writes
the vault to `brain/`.

### Several vaults from one brain

A large docs source can be split into several vaults. List them under
`vaults:` in `config/brain.yaml`:

```yaml
vaults:
  cloud:
    title: Cloud docs brain
    folder: docs-cloud            # vaults/docs-cloud/, and its name in Obsidian
    products: [cloud, cloud-cli, shell]
    links: [node-driver, charts]  # listed on Home as web links, not imported
  server:
    title: Server docs brain
    folder: docs-server
    products: [manual, ops, shell]
obsidian:
  template: config/vault          # hand-written files copied into every vault
```

`docsbrain sync` then builds every vault into `vaults/<folder>/`, and
`--vault cloud` limits a command to one (`docsbrain open --vault cloud`). All
products are loaded together, so references between them still resolve: a link
to a page that lives in another vault becomes an `obsidian://open` link to that
vault, and a link to a link-only product goes to the site. Each Home links to
the other vaults. A product may be in more than one vault.

With `--vault`, `sync` downloads only that vault's products and the products it
links to. Products of other vaults are loaded as well when an earlier full sync
already downloaded them, so rebuilding one vault keeps every link; otherwise
links into the other vaults' docs stay plain text.

### Graph layout

`obsidian.graph` sets Obsidian graph settings (any `graph.json` key, such as
forces and sizes) in every vault; `hub.graph` replaces them for the hub. They
are applied when they change, so tweaks made in Obsidian stick until the
brain's settings change. Reload the vault (or close the graph) after a build,
because an open graph view writes its own settings back.

```yaml
obsidian:
  graph:
    repelStrength: 20
    linkStrength: 0.25
    centerStrength: 0.35
    linkDistance: 300
hub:
  graph: {repelStrength: 20, linkDistance: 400, nodeSizeMultiplier: 2.5}
```

`obsidian.color_groups` adds graph colour groups ahead of the generated ones
(`color` plus any of `query`, `tag`, `tags`, `path`), and `obsidian.snippets`
lists CSS files to copy into the vault and enable:

```yaml
obsidian:
  color_groups:
    - {tag: kata, color: "#8B5A2B"}
    - {query: "file:Home", color: "#D7263D"}
  snippets: [config/obsidian/theme.css]
```

Hub notes are coloured `obsidian.hub_color` (white by default); a vault in
`vaults:` can set its own `hub_color`. A vault that holds a collection (such as
guides across products) colours each page by the product it covers, using that
product's `color`; set the collection's `lighten: 0` to use the colours as they
are.

### A hub vault over the vaults

With `vaults:`, `hub:` adds one more small vault: a Home note and one note per
vault, each with its first product's image and a link that opens that vault.
With a graph plugin such as Extended Graph its graph is one logo per vault;
`related:` in the taxonomy links the notes, and every vault's Home links back
to the hub.

```yaml
hub:
  title: Docs hub
  folder: docs-hub                # vaults/docs-hub/
```

Every full build rewrites it; `docsbrain open --vault hub` opens it. A plugin
with `hub_only: true` is installed only into the hub.

### Product images and graph plugins

Product hubs can carry a logo that graph plugins such as
[Extended Graph](https://github.com/ElsaTam/obsidian-extended-graph) draw as
the hub's node:

```yaml
obsidian:
  images:
    property: image               # frontmatter key on product hubs (Extended Graph's default)
    folder: _assets/logos         # where the files go in the vault
    archive: https://example.com/logos.zip   # optional; downloaded once into .cache/
  plugins:
    extended-graph:
      repo: ElsaTam/obsidian-extended-graph
      version: 2.7.6              # release tag; omit for the latest
      settings:                   # written to data.json only when the vault has none
        imageProperties: [image]
products:
  alpha:
    image: Logos/Alpha-LogoMark.svg   # a file in the archive, an https URL or a repo path
```

Images are copied unchanged; a missing image is a build warning, not an error.
`docsbrain plugins` explains which plugins the brain suggests and
`docsbrain plugins -y` downloads them from their GitHub release into
`.obsidian/plugins/` and enables them for the vault.

Long lines inside code blocks (for example example output with whole vectors)
are cut at `notes.max_code_line` characters (default 1000; 0 keeps them).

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

# Design

## Goals

- Turn a documentation repository into one vault covering the latest released
  version of each product, useful in Obsidian and to agents reading files.
- Regenerated from upstream by one command; nothing maintained by hand.
- Tooling only in git: notes are built locally, because upstream docs carry
  their own licences.
- A reusable toolkit: the same core builds brains from different docs sources,
  each through its own adapter.

## docsbrain: core and adapters

```
             config/brain.yaml + taxonomy.yaml
                          │
  GitUpstream ── Adapter.resolve ── sparse_patterns ── checkout
                          │
               Adapter.prepare / load / finish        (source-specific)
                          │  pages (Markdown + site links), nav trees, redirects
                          ▼
  Builder: Linker → notes · nav hubs · product hubs · type/edition hubs
           · Home · LICENSE.md · Organiser (.obsidian) · _meta · cleanup
```

The core (`docsbrain/core`) knows nothing about any docs source:

- **config.py**: `brain.yaml` (upstream, licence, adapter, groups, products).
- **upstream.py**: blobless, shallow clone; folder listing from the git tree;
  sparse checkout of the folders the adapter asks for.
- **links.py**: adapters write links to the docs site as site paths or full
  site URLs. A link to an imported page becomes a wikilink (to the heading when
  the anchor is known); others become absolute links. Redirects can be exact or
  prefix rules (`/old/*`).
- **build.py**: writes notes with properties and an attribution footer, one hub
  per navigation tree, product hubs, `<Product> - by type`, cross-product
  `All - <type>` and `All - <edition>` hubs, Home, `LICENSE.md`,
  `_meta/index.jsonl`, `build.json`, `build-report.md`, and removes files the
  last build wrote that this one did not.
- **organise.py**: page types from URL regexes, editions from product lists or
  URLs, product colours (a group's family colour, a shade lighter per product),
  graph colour groups, CSS snippet, graph defaults applied once.
- **obsidian.py**: `open` explains only; `-y` registers the vault and opens it.

An adapter (`docsbrain/adapters/base.py`) implements `resolve` (pick the latest
version of each product from the git tree), `sparse_patterns`, `prepare`,
`load` (convert pages), `finish` (resolve references between pages), `nav`
(navigation trees) and `redirects`.

## The Snooty adapter (mongodb/docs)

### Upstream facts

- Each project lives in `content/<project>/`. Unversioned projects have
  `snooty.toml` and `source/` there; versioned ones have one folder per version
  (`current`, `upcoming`, `v8.0`...). Pages are `source/**/*.txt`; `.rst` files
  are includes. 52 projects are enabled; ~84% of the repository's files belong
  to versions we do not import.
- `snooty.toml` gives the project's `name` (the `contentSite` used by the
  navigation), `title`, `[constants]` (`{+name+}`), `[substitutions]` and the
  shared-include root.
- The site navigation is the **unified table of contents** in
  `content/table-of-contents`, written as TypeScript data (`toc.ts` →
  `L1-data` → `L2-data`/`docset-data`/`manual-data`). Version lists are in
  `version-arrays/` with `namedVersions` (for example the Database Manual's
  `v9.0` is served from the `manual` folder, drivers' latest from `current`).
- Role and object definitions (`:manual:`, `:atlas:`, `:method:`...) are in
  snooty-parser's `rstspec.toml`.
- Content is in RST today; upstream converts RST to MDX in CI and the
  `content-mdx/` folder is empty. If upstream switches authoring to MDX, a new
  adapter (or the `mdx` adapter) can read it.

### What "latest" means

For each versioned project the adapter takes `current` if present, else
`manual`, else the highest numbered folder; `upcoming` (unreleased) is never
taken. This matches the site's `namedVersions`. A product can pin a folder with
`version:`.

### Conversion

`rst.py` is a pragmatic converter (no docutils): sections, paragraphs, lists,
definition and field lists, grid, simple, list and CSV tables, literal blocks,
and the Snooty directives the docs use (admonitions → callouts, tabs → one
`[!example]` callout per tab, procedures → numbered steps, code blocks,
`literalinclude` with `start-after`/`end-before`/`lines`, `io-code-block`,
includes with `replacement`s, shared includes, legacy YAML steps/extracts,
images by raw GitHub URL, cards, collapsibles, glossary, facets and meta).
Unknown directives are unwrapped to their text and counted in the build report.

Object directives (`method`, `dbcommand`, `pipeline`, `query`, `expression`,
`setting`, `option`...) become headings and register targets.

### References

Converting writes placeholders for `:ref:`, `:doc:`, `:term:` and object roles.
After every page is converted, `finish` resolves them against labels, page
paths, glossary terms and object targets collected from all imported projects
(same project first, then the Database Manual, then any), producing site links
that the core turns into wikilinks to the right heading. Link roles become URLs
from `rstspec.toml`; links to mongodb.com that match an imported page become
wikilinks too. Version-less forms (`/docs/drivers/node`) and legacy driver URLs
are handled by redirects.

### URLs and note paths

A project's URL base (for example `/docs/drivers/node/current`) is learned from
the unified TOC: the prefix that turns the most TOC URLs of that `contentSite`
into known page paths. A page's note is `<product>/<page path>`, and a page with
child pages is stored as `<folder>/<folder>.md`.

### Navigation

The TypeScript files are parsed as data, never run: imports, `const`s, object
and array literals, spreads and the `inheritContentSite` helper are understood;
other code becomes opaque (for example version filters computed by
`before()`/`after()` are treated as "shown"). Each L1 section becomes a hub,
and each imported module (a docset such as the Node.js driver, or a Database
Manual area such as CRUD) becomes its own hub, linked from its parent with ↘.
Items with a literal `versions` filter that excludes the latest folder are
dropped. Projects missing from the unified TOC fall back to their `toctree`
directives. A page's `up` is the first hub of its own product that links it.

## Known gaps

- The Database Manual's driver examples are not in the repository; its
  Makefile downloads them before a build. docsbrain reads the `curl` lines of a
  project's Makefile and fetches the same files into
  `.cache/<brain>/examples/` on `sync` (`adapter.options.fetch_examples: false`
  turns this off). A few `literalinclude`s still name files that no longer
  exist anywhere and show "code example not found".
- Links to pages that moved follow the site's own redirect rules when
  `adapter.options.upstream_redirects` names them (in mongodb/docs,
  `platform/docs-site/src/redirects/all-redirects.json`). Pages that moved
  without a rule stay external; the build report lists the most common ones,
  and `adapter.options.redirects` in `brain.yaml` can map them.
- Composable tutorials show every selection, each in a labelled callout.
- Tables whose cells hold code or nested blocks are written as lists of
  records instead of Markdown tables.
- Version filters computed in TypeScript are not evaluated.

## Next steps

- An `mdx` adapter for MDX docs sources (#3).
- Per-product summary notes and an MCP-friendly search index from
  `_meta/index.jsonl`.

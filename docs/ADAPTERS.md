# Adapters

An adapter reads one kind of docs source and hands the core pages, navigation
trees and redirects. Two adapters ship with docsbrain:

| Adapter | Reads | Example upstream |
| --- | --- | --- |
| `snooty` | Snooty reStructuredText, unified TOC in TypeScript | [mongodb/docs](https://github.com/mongodb/docs) |
| `mdx` | MDX with partials, `*-nav-data.json`, `redirects.jsonc` | [hashicorp/web-unified-docs](https://github.com/hashicorp/web-unified-docs) |

## The contract

`docsbrain.adapters.base.Adapter`. The core calls, in order:

1. `resolve(products)`: pick the version of each product's sources from the
   git tree (no checkout yet) and return `Source`s.
2. `sparse_patterns(sources)`: the folders to check out.
3. `prepare(sources)`: read shared data once files are on disk.
4. `load(sources)`: convert pages to `Page`s (Markdown bodies, links as site
   paths or full site URLs).
5. `finish(pages)`: resolve cross-page references once every page is known.
6. `nav(sources, pages)`: navigation trees (`NavTree`), one hub each.
7. `redirects(sources)`: old path to new path (a key ending in `/*` is a
   prefix rule).

Optional hooks while the core writes the brain:

- `link_options()`: extra `Linker` arguments. `normalise(path)` rewrites a
  site path before lookup, or returns `None` to keep the link external (the
  `mdx` adapter strips the imported version segment and keeps links to other
  versions external). `is_internal(path)` decides what counts as a missing
  docs page in the build report.
- `before_notes(builder, linker)`: runs once links resolve and before any page
  note is written. It may add `doc.meta`, `doc.tags` or `doc.related`.
- `on_note(page, body)`: receives each page's linked body and returns it (for
  example to restore protected code or collect links).
- `after_notes(builder, linker)`: may write extra notes
  (`builder.write_note`, `builder.hub_page`). It may also add lines to
  `builder.product_sections[slug]` and `builder.home_sections[heading]`.

## What the core offers adapters

- **Editions.** `Source.editions` applies to every page of a source, and
  `Doc.editions` overrides them for one page. Taxonomy edition rules add more
  editions by product or URL.
- **Tags and related notes.** `Doc.tags` adds tags and `Doc.related` adds
  related notes. `Doc.meta` adds any other note properties.
- **Navigation.**
  - `NavTree.name` fixes a hub's name; on a clash with another hub,
    " - navigation" is added.
  - `NavTree.base` is the URL prefix the tree covers. Pages under it take the
    hub with the longest matching base as their `up` hub.
  - `NavTree.meta` adds hub properties and `NavTree.description` gives the
    hub's intro text.
- **Collections (taxonomy).** A collection is a product whose pages are each
  about another product. The first path segment below the product names that
  product, for example `/validated-designs/vault-...`. Its notes get:
  - an `<id>/<product>` tag;
  - a `related` link to that product's hub;
  - that product's colour a shade lighter (`lighten`).

  Product hubs list a collection's notes, and an `All - <title> by product` hub
  groups them.
- **Migration.** `obsidian.legacy_names` in `brain.yaml` lists CSS snippet and
  state names an earlier tool wrote. The build removes those snippets and
  keeps the graph defaults that were already applied.
- **Paths.** `upstream.clone_dir` keeps the upstream clone somewhere other than
  `.cache/<name>/upstream`.

## `mdx` options

```yaml
adapter:
  name: mdx
  options:
    tutorials: true          # collect <site>/<product>/tutorials links into "Learning guides" hubs
    certifications:          # import certification study guides from the docs site
      enabled: true
      index: /certifications
      include: '(study|review)'
      exclude: '(questions|practice|update)'
      extra: []
```

Products list their upstream folders under `sources`:

```yaml
products:
  vault:
    title: Vault
    sources:
      - {id: vault, versioned: true, content_dir: content, editions: [community, enterprise], label: Vault}
      - {id: vault-hcp, versioned: false, content_dir: docs, editions: [hcp], label: HCP Vault Dedicated}
```

The latest version is the newest stable version folder (`v1.21.x`, `v2.x`,
`1.0.x`), ranked above date versions (`v202410-1`); pre-releases count only
when there is nothing else. Sources that list both `community` and
`enterprise` mark only pages with an Enterprise badge as `enterprise`.

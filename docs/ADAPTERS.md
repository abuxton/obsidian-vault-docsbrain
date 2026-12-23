# Adapters

An adapter reads one kind of docs source and hands the core pages, navigation
trees and redirects. Two adapters ship with docsbrain:

| Adapter | Reads | Example upstream |
| --- | --- | --- |
| `snooty` | Snooty reStructuredText, unified TOC in TypeScript | [mongodb/docs](https://github.com/mongodb/docs) |
| `mdx` | MDX with partials, `*-nav-data.json`, `redirects.jsonc` | a repository with one `content/<source>/` folder per source |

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
7. `redirects(sources)`: old path to new path. A key ending in `/*` is a
   prefix rule; a key with `:name` parts is a path pattern (`/old/:path*` to
   `/new/:path*`, the syntax Next.js uses), tried after exact and prefix rules.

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
  product, for example `/designs/widget-...`. Its notes get:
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

## A brain's own adapter

docsbrain never knows which brains use it. A brain whose source is not one of
the built-in kinds brings its own adapter, in its own repository:

```yaml
adapter:
  module: "book_adapter:BookAdapter"   # package.module:Class
  path: scripts                        # folder (in the brain repository) put on sys.path first
```

An installed package can instead register the class under the
`docsbrain.adapters` entry point group, and the brain selects it by name:

```toml
# pyproject.toml of the package
[project.entry-points."docsbrain.adapters"]
books = "book_adapter:BookAdapter"
```

```yaml
adapter: {name: books}
```

The class subclasses either `Adapter` (the contract above: docs sites with
pages, site URLs and navigation) or `VaultAdapter`.

## Vault adapters

`docsbrain.adapters.base.VaultAdapter` is for sources that are not docs sites,
such as books or data files, where the adapter is best placed to write the
notes itself. `upstream:` may be left out. The core calls:

- `build(out, fetch)`: write the vault into `out` (`fetch` is false for
  `docsbrain build`). Return stats for the log, such as `{"notes": 120}`.
- `status_lines()`: what a build would read, for `docsbrain status`.
- `color_groups(out)`: graph colour groups worked out from the built vault,
  each `{"query": ..., "color": "#RRGGBB"}`.

docsbrain then adds the Obsidian side every brain shares:

- `obsidian.graph` settings, applied when they change;
- colour groups: `obsidian.color_groups` from `brain.yaml` first, then the
  adapter's. They replace the groups the last build wrote. Groups added by
  hand in Obsidian are kept, first, and groups that Obsidian Sync or an open
  Obsidian dropped from `graph.json` are put back;
- `obsidian.snippets`, the template (`obsidian.template`), and the `plugins`
  and `open` commands.

`brain.out` sets the vault folder (default `brain/`). `vaults:` and `hub:`
need a docs-site adapter.

## `snooty` options

```yaml
adapter:
  name: snooty
  options:
    rstspec:
      url: https://example.com/rstspec.toml   # the dialect's role definitions; cached, never committed
      links:                                  # link roles to use when the file is missing or lacks them
        manual: ['https://docs.example.com/manual%s', true]   # [template, trailing slash]
        issue: 'https://issues.example.com/%s'
```

Without `rstspec.url` only the built-in object roles and the `github` and
`wikipedia` link roles are known.

```yaml
adapter:
  options:
    # the site's own redirect rules (JSON lists of {source, destination}), read as data
    upstream_redirects: [platform/docs-site/src/redirects/all-redirects.json]
    redirects:                                # hand-written rules; these win
      /docs/old-page: /docs/new-page
      /docs/old-section/*: /docs/new-section
```

`upstream_redirects` names files in the upstream repository; they are checked
out with the pages. Rules with `has` or `missing` conditions are skipped.

## `mdx` options

```yaml
adapter:
  name: mdx
  options:
    tutorials: true          # collect <site>/<product>/tutorials links into "Learning guides" hubs
    directive_tags:          # <!-- BEGIN: Tag:rule --> blocks kept only in that source
      Widget: widget
      Cloud: widget-cloud
    badges:                  # components that mark a page as needing an edition
      ProAlert: {edition: pro, label: Pro, text: This feature requires a Pro licence., shared_with: free}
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
  widget:
    title: Widget
    sources:
      - {id: widget, versioned: true, content_dir: content, editions: [free, pro], label: Widget}
      - {id: widget-cloud, versioned: false, content_dir: docs, editions: [cloud], label: Widget Cloud}
```

The latest version is the newest stable version folder (`v1.21.x`, `v2.x`,
`1.0.x`), ranked above date versions (`v202410-1`); pre-releases count only
when there is nothing else. A page that uses a badge component gets the
badge's edition. In a source that lists both the badge's edition and its
`shared_with` edition (`free` and `pro` above), only pages with the badge keep
the badge's edition. Without `badges`
and `directive_tags` nothing is marked and every directive block is dropped.

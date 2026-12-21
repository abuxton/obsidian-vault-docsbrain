"""Write the Obsidian brain from the pages and navigation an adapter produced."""

from __future__ import annotations

import json
import logging
import re
from collections import Counter, defaultdict
from datetime import UTC, datetime
from pathlib import Path

import yaml

from .config import BrainConfig, Product
from .links import Linker, Target, obsidian_link
from .model import NavItem, NavTree, Page, Source
from .organise import Organiser

log = logging.getLogger(__name__)

HUBS_DIR = "_hubs"
META_DIR = "_meta"
MANIFEST = f"{META_DIR}/manifest.txt"


def safe_name(text: str) -> str:
    text = text.replace("#", "♯")
    return re.sub(r"\s+", " ", re.sub(r'[\\/:*?"<>|^\[\]]', "-", text)).strip(" .")


def to_yaml(data: dict) -> str:
    return yaml.safe_dump(data, sort_keys=False, allow_unicode=True, width=10_000).strip()


def wikilink(note: str, alias: str | None = None) -> str:
    alias = (alias or "").replace("|", "-").replace("[", "(").replace("]", ")")
    return f"[[{note}|{alias}]]" if alias else f"[[{note}]]"


def group_by(items, key) -> dict:
    out = defaultdict(list)
    for item in items:
        out[key(item)].append(item)
    return out


class Builder:
    def __init__(self, config: BrainConfig, out_dir: Path, organiser: Organiser):
        self.config = config
        self.out = out_dir
        self.org = organiser
        self.pages: list[Page] = []
        self.index: dict[str, Page] = {}  # site path -> page
        self.fields: dict[str, dict] = {}  # site path -> organiser fields
        self.trees: list[NavTree] = []
        self.tree_hub: dict[str, str] = {}  # tree id -> hub note
        self.page_hub: dict[str, str] = {}  # site path -> hub note
        self.written: list[str] = []
        self.warnings: list[str] = []
        # extra lines adapters add to product hubs and to Home (heading -> lines)
        self.product_sections: dict[str, list[str]] = defaultdict(list)
        self.home_sections: dict[str, list[str]] = defaultdict(list)
        # pages imported into other vaults of the same brain (site path -> target with its vault)
        self.foreign: dict[str, Target] = {}
        # product slug -> vault-relative image file (see docsbrain.core.images)
        self.images: dict[str, str] = {}

    # -- input -------------------------------------------------------------
    def add_pages(self, pages: list[Page]) -> None:
        for page in pages:
            if page.url in self.index:
                kept = self.index[page.url]
                self.warnings.append(f"duplicate URL {page.url}: {page.file} ignored (kept {kept.file})")
                continue
            self.index[page.url] = page
            self.pages.append(page)
            editions = page.doc.editions if page.doc.editions is not None else page.source.editions
            self.fields[page.url] = self.org.note_fields(page.product, page.slug, page.url, editions)
            for w in page.doc.warnings:
                self.warnings.append(f"{page.product}/{page.slug or '(index)'}: {w}")

    # -- hubs naming --------------------------------------------------------
    def product_hub(self, slug: str) -> str:
        return f"{HUBS_DIR}/{safe_name(self.config.products[slug].title)}"

    def product_ref(self, slug: str, alias: str | None = None) -> str:
        """A link to a product's hub: a wikilink in this vault, else a link that opens the vault
        of the brain that holds the product, else its title."""
        if slug in self.config.products:
            return wikilink(self.product_hub(slug), alias)
        brain = self.org.brain
        title = brain.products[slug].title if slug in brain.products else slug
        home = next((v for v in brain.vaults.values() if slug in v.products), None)
        if home:
            return f"[{alias or title}]({obsidian_link(home.folder, f'{HUBS_DIR}/{safe_name(title)}')})"
        return alias or title

    @staticmethod
    def all_hub(title: str) -> str:
        return f"{HUBS_DIR}/All - {safe_name(title)}"

    def _name_trees(self, trees: list[NavTree]) -> None:
        taken = {self.product_hub(s) for s in self.config.products}
        for tree in trees:
            product = self.config.products.get(tree.product)
            if tree.name:
                name = base = f"{HUBS_DIR}/{safe_name(tree.name)}"
                if name in taken:  # e.g. the same name as the product hub
                    name = base = f"{base} - navigation"
                n = 2
                while name in taken:
                    name, n = f"{base} {n}", n + 1
                taken.add(name)
                self.tree_hub[tree.id] = name
                continue
            title = tree.title
            if title.isupper():
                title = title.capitalize()
            if product:
                t, pt = title.lower(), product.title.lower()
                if pt.startswith(t) or t.startswith(pt) or t in pt:
                    title = product.title
                else:
                    title = f"{product.title} - {title}"
            name = f"{HUBS_DIR}/{safe_name(title)}"
            if name in taken:
                name = f"{name} - navigation"
            n = 2
            base = name
            while name in taken:
                name, n = f"{base} {n}", n + 1
            taken.add(name)
            self.tree_hub[tree.id] = name
        self.trees = trees
        # a page's hub: the tree with the longest URL base covering it (trees that set one) ...
        based = [t for t in trees if t.base]
        for page in self.pages:
            best = None
            for t in based:
                if (t.source in (None, page.source.id) and t.product == page.product
                        and (page.url == t.base or page.url.startswith(t.base.rstrip("/") + "/"))
                        and (best is None or len(t.base) > len(best.base))):
                    best = t
            if best:
                self.page_hub[page.url] = self.tree_hub[best.id]
        # ... else the first tree of its own product that links it, else any tree
        for prefer_own in (True, False):
            for tree in trees:
                for url in _tree_urls(tree.items):
                    page = self.index.get(url)
                    if page and page.url not in self.page_hub and (not prefer_own or page.product == tree.product):
                        self.page_hub[page.url] = self.tree_hub[tree.id]

    # -- write ---------------------------------------------------------------
    def write(self, sources: list[Source], trees: list[NavTree], redirects: dict[str, str],
              upstream_commit: str, upstream_date: str, adapter=None) -> dict:
        """Write every note and hub. ``adapter`` hooks (see ``Adapter``) may add link rules,
        notes, hubs and sections."""
        self._name_trees(trees)
        self.targets = {url: Target(p.note, p.doc.headings) for url, p in self.index.items()}
        linker = Linker({**self.foreign, **self.targets}, redirects, self.config.site,
                        tuple(self.config.adapter_options.get("internal_prefixes", ["/"])),
                        **(adapter.link_options() if adapter else {}))
        if adapter:
            adapter.before_notes(self, linker)
        for page in self.pages:
            body = linker.rewrite_links(page.doc.body, page.url, self.targets[page.url])
            if adapter:
                body = adapter.on_note(page, body)
            if self.config.max_code_line:
                body = cap_code_lines(body, self.config.max_code_line)
            self._write(page.note + ".md", self._note_text(page, body))
        if adapter:
            adapter.after_notes(self, linker)
            self.warnings += adapter.warnings
        per_product = self._write_nav_hubs(sources)
        self._write_org_hubs(per_product)
        self._write_home(per_product)
        self._write_license()
        self.org.write_obsidian(self.out)
        return self._write_meta(sources, upstream_commit, upstream_date, linker)

    def _write(self, rel: str, text: str) -> None:
        path = self.out / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        if not path.exists() or path.read_text(encoding="utf-8") != text:
            path.write_text(text, encoding="utf-8")
        self.written.append(rel)

    def full_url(self, url: str) -> str:
        slash = "/" if self.config.adapter_options.get("trailing_slash") and not url.endswith("/") else ""
        return self.config.site + url + slash

    def _footer(self, url: str) -> str:
        lic = self.config.license
        line = f"Source: <{url}>"
        if lic.name:
            holder = f"© {lic.holder}, " if lic.holder else ""
            line += f" · {holder}[{lic.name}]({lic.url})" if lic.url else f" · {holder}{lic.name}"
        return f"\n---\n\n{line}\n"

    def _note_text(self, page: Page, body: str) -> str:
        product = self.config.products[page.product]
        extra = self.fields[page.url]
        editions = extra["edition"]
        section = page.slug.split("/", 1)[0] if page.slug else ""
        tags = [f"product/{product.slug}", f"type/{extra['type']}", *(f"edition/{e}" for e in editions)]
        about = extra.get("about")
        if about:
            tags.append(f"{about[0]}/{about[1]}")
        tags += [t for t in page.doc.tags if t not in tags]
        if product.group:
            tags.append(f"group/{product.group}")
        related = ([f"[[{self.product_hub(about[1])}]]"] if about and about[1] in self.config.products else [])
        related += [f"[[{r}]]" for r in page.doc.related]
        hub = self.page_hub.get(page.url, self.product_hub(product.slug))
        data = {
            "title": page.doc.title or page.slug.rsplit("/", 1)[-1] or product.title,
            "description": page.doc.description or None,
            "product": product.slug,
            "source": page.source.id,
            "version": page.source.version or None,
            "section": section or None,
            "type": extra["type"],
            "edition": editions or None,
            **{k: v for k, v in page.doc.meta.items() if v not in (None, "", [])},
            "url": self.full_url(page.url),
            "upstream_path": page.file.as_posix(),
            "license": self.config.license.name or None,
            "up": f"[[{hub}]]",
            "related": related or None,
            "tags": tags,
            "aliases": [page.doc.title] if page.doc.title else None,
        }
        data = {k: v for k, v in data.items() if v is not None}
        return f"---\n{to_yaml(data)}\n---\n\n{body.strip()}\n{self._footer(self.full_url(page.url))}"

    # -- navigation and product hubs ---------------------------------------
    def _render_nav(self, items: list[NavItem], depth: int = 0) -> list[str]:
        lines: list[str] = []
        indent = "  " * depth
        for item in items:
            title = re.sub(r"\s+", " ", item.title).strip() or "Untitled"
            if item.hub and item.hub in self.tree_hub:
                hub = self.tree_hub[item.hub]
                page = self.index.get(item.url.rstrip("/")) if item.url and item.url.startswith("/") else None
                extra = f" (start: {wikilink(page.note, page.doc.title or title)})" if page else ""
                lines.append(f"{indent}- {wikilink(hub, title)} ↘{extra}")
                continue
            if item.heading and not item.url:
                lines.append(f"\n### {title}\n" if depth == 0 else f"{indent}- **{title}**")
            elif item.url:
                page = self.index.get(item.url.rstrip("/")) if item.url.startswith("/") else None
                if page:
                    lines.append(f"{indent}- {wikilink(page.note, title)}")
                else:
                    full = item.url if item.url.startswith("http") else self.full_url(item.url)
                    lines.append(f"{indent}- [{title}]({full}) ↗")
            else:
                lines.append(f"{indent}- {title}")
            if item.children:
                lines.extend(self._render_nav(item.children, depth + 1))
        return lines

    def _write_nav_hubs(self, sources: list[Source]) -> dict[str, dict]:
        per_product: dict[str, dict] = defaultdict(lambda: {"trees": [], "pages": 0, "sources": []})
        for page in self.pages:
            per_product[page.product]["pages"] += 1
        for s in sources:
            if per_product[s.product]["pages"]:
                per_product[s.product]["sources"].append(s)
        for tree in self.trees:
            name = self.tree_hub[tree.id]
            product = self.config.products.get(tree.product)
            fm = {
                "title": name.split("/", 1)[1],
                "type": "hub",
                "product": tree.product if product else None,
                **{k: v for k, v in tree.meta.items() if k != "tags"},
                "url": self.full_url(tree.url) if tree.url and tree.url.startswith("/") else tree.url,
                "up": f"[[{self.product_hub(tree.product)}]]" if product else "[[Home]]",
                "tags": ["hub", *([f"product/{tree.product}"] if product else []), *tree.meta.get("tags", [])],
            }
            intro = [f"# {fm['title']}", ""]
            if tree.description:
                intro += [tree.description, ""]
            landing = self.index.get(tree.url.rstrip("/")) if tree.url and tree.url.startswith("/") else None
            if landing:
                intro.append(f"Start here: {wikilink(landing.note, landing.doc.title or 'Overview')}")
            self._hub_page(name, fm, intro + [""] + self._render_nav(tree.items))
            if product:
                per_product[tree.product]["trees"].append(name)
        for slug, info in per_product.items():
            if not info["pages"]:
                continue
            linked = {u for t in self.trees for u in _tree_urls(t.items)}
            orphans = [p for p in self.pages if p.product == slug and p.url not in linked]
            self._write(self.product_hub(slug) + ".md", self._product_hub_text(self.config.products[slug], info, orphans))
        return {k: v for k, v in per_product.items() if v["pages"]}

    def _product_hub_text(self, product: Product, info: dict, orphans: list[Page]) -> str:
        group = self.config.group_of(product.slug)
        editions = sorted({e for s in info["sources"] for e in s.editions})
        fm = {
            "title": product.title,
            "type": "product-hub",
            "product": product.slug,
            "group": product.group or None,
            "edition": editions or None,
            "url": self.full_url(info["sources"][0].url_base) if info["sources"] else None,
            "up": "[[Home]]",
            "tags": ["hub", f"product/{product.slug}", *([f"group/{product.group}"] if product.group else [])],
        }
        image = self.images.get(product.slug)
        if image and self.config.images:
            fm[self.config.images.property] = f"[[{image}]]"
        out = [f"# {product.title}", ""]
        if product.description:
            out += [product.description, ""]
        if group:
            out.append(f"Group: **{group.title}** · [[Home]]\n")
        counts = Counter(p.source.id for p in self.pages)
        if any(s.editions for s in info["sources"]) or len(info["sources"]) > 1:
            out.append("## Sources and editions\n")
            out.append("| Source | Edition | Version | Pages |")
            out.append("| --- | --- | --- | --- |")
            for s in info["sources"]:
                out.append(f"| {s.label or s.id} | {', '.join(s.editions) or '-'} | "
                           f"{s.version or 'unversioned'} | {counts[s.id]} |")
        else:
            out.append("## Source\n")
            out.append("| Upstream folder | Version | Pages |")
            out.append("| --- | --- | --- |")
            for s in info["sources"]:
                out.append(f"| `{s.id}` | {s.version or 'unversioned'} | {counts[s.id]} |")
        landing = next((p for p in self.pages if p.product == product.slug and not p.slug), None)
        if landing:
            out.append(f"\nStart here: {wikilink(landing.note, landing.doc.title or product.title)}")
        if info["trees"]:
            out.append("\n## Navigation\n")
            out += [f"- {wikilink(h, h.split('/', 1)[1])}" for h in info["trees"]]
        counts_t = Counter(self.fields[p.url]["type"] for p in self.pages if p.product == product.slug)
        out.append("\n## Browse by type\n")
        name = self.product_hub(product.slug)
        for t in self.org.tax.types:
            if counts_t[t.id]:
                out.append(f"- {wikilink(f'{name} - by type#{t.title}', t.title)} ({counts_t[t.id]})")
        for c in self.org.tax.collections:
            pages = self.collection_pages(c.id, product.slug)
            if pages:
                out.append(f"\n## {c.title} ({len(pages)})\n")
                if c.description:
                    out.append(c.description + "\n")
                out += [self._note_line(p) for p in pages]
            if product.slug == c.product:
                out.append("\n## By product\n")
                out.append(f"- {wikilink(self.all_hub(c.title + ' by product'), c.title + ' by product')}")
        out += self.product_sections.get(product.slug, [])
        related = [r for r in self.org.tax.related.get(product.slug, []) if r in self.config.products]
        if related:
            out.append("\n## Related products\n")
            out += [f"- {wikilink(self.product_hub(r), self.config.products[r].title)}" for r in related]
        if orphans:
            out.append(f"\n## Pages not in the navigation ({len(orphans)})\n")
            out.append("Upstream publishes these pages but the table of contents does not link them.\n")
            for p in sorted(orphans, key=lambda p: p.url):
                out.append(f"- {wikilink(p.note, p.doc.title or p.slug)}")
        out.append("\n## Find notes\n")
        out.append(f"- Tag: #product/{product.slug}")
        out += [f"- Tag: #edition/{e}" for e in editions]
        fm = {k: v for k, v in fm.items() if v is not None}
        return f"---\n{to_yaml(fm)}\n---\n\n" + "\n".join(out).rstrip() + "\n"

    def collection_pages(self, collection_id: str, about: str) -> list[Page]:
        return sorted((p for p in self.pages if self.fields[p.url].get("about") == (collection_id, about)),
                      key=lambda p: p.url)

    def hub_page(self, name: str, fm: dict, lines: list[str]) -> None:
        """Write a hub note (for adapters); ``name`` is the vault path without .md."""
        self._hub_page(name, fm, lines)

    def write_note(self, rel: str, text: str) -> None:
        """Write any file into the vault (for adapters); cleaned up when a later build stops writing it."""
        self._write(rel, text)

    def _hub_page(self, name: str, fm: dict, lines: list[str]) -> None:
        fm = {k: v for k, v in fm.items() if v is not None}
        body = "\n".join(lines).strip()
        if not body.startswith("# "):
            body = f"# {fm.get('title', name.split('/', 1)[1])}\n\n{body}"
        self._write(name + ".md", f"---\n{to_yaml(fm)}\n---\n\n{body}\n")

    def _note_line(self, p: Page, with_product: bool = False) -> str:
        prefix = f"**{self.config.products[p.product].title}**: " if with_product else ""
        return f"- {prefix}{wikilink(p.note, p.doc.title or p.slug or p.url)}"

    def _write_org_hubs(self, per_product: dict) -> None:
        types = self.org.tax.types
        for slug in per_product:
            product = self.config.products[slug]
            name = self.product_hub(slug)
            by_type = group_by((p for p in self.pages if p.product == slug), lambda p: self.fields[p.url]["type"])
            lines = [f"Every {product.title} note grouped by type. Back to {wikilink(name, product.title)}.", ""]
            for t in types:
                pages = sorted(by_type.get(t.id, []), key=lambda p: p.url)
                if pages:
                    lines.append(f"\n## {t.title}\n")
                    lines += [self._note_line(p) for p in pages]
            self._hub_page(f"{name} - by type", {
                "title": f"{product.title} - by type", "type": "hub", "product": slug,
                "up": f"[[{name}]]", "tags": ["hub", f"product/{slug}"],
            }, lines)
        for t in types:
            pages = [p for p in self.pages if self.fields[p.url]["type"] == t.id]
            if not pages:
                continue
            lines = [f"{t.title} across all products. Tag: #type/{t.id}. Back to [[Home]].", ""]
            for slug, group in sorted(group_by(pages, lambda p: p.product).items()):
                title = self.config.products[slug].title
                lines.append(f"- {wikilink(f'{self.product_hub(slug)} - by type#{t.title}', title)} ({len(group)})")
            self._hub_page(self.all_hub(t.title), {
                "title": f"All - {t.title}", "type": "hub", "up": "[[Home]]", "tags": ["hub", f"type/{t.id}"],
            }, lines)
        for c in self.org.tax.collections:
            abouts = sorted({f["about"][1] for f in self.fields.values() if f.get("about", ("",))[0] == c.id})
            if not abouts:
                continue
            lines = [f"{c.title} grouped by the product they cover. Back to [[Home]].", ""]
            for slug in abouts:
                pages = self.collection_pages(c.id, slug)
                title = self.org.brain.products[slug].title
                lines.append(f"\n## {title} ({len(pages)})\n")
                lines.append(f"Product hub: {self.product_ref(slug, title)}\n")
                lines += [self._note_line(p) for p in pages]
            self._hub_page(self.all_hub(c.title + " by product"), {
                "title": f"All - {c.title} by product", "type": "hub", "up": "[[Home]]",
                "tags": ["hub", f"product/{c.product}"],
            }, lines)
        for e in self.org.tax.editions:
            pages = [p for p in self.pages if e.id in self.fields[p.url]["edition"]]
            if not pages:
                continue
            lines = [f"{e.description} Tag: #edition/{e.id}. Back to [[Home]].".strip(), ""]
            for slug, group in sorted(group_by(pages, lambda p: p.product).items()):
                lines.append(f"- {wikilink(self.product_hub(slug), self.config.products[slug].title)} ({len(group)})")
            self._hub_page(self.all_hub(e.title), {
                "title": f"All - {e.title}", "type": "hub", "up": "[[Home]]", "tags": ["hub", f"edition/{e.id}"],
            }, lines)

    def _write_home(self, per_product: dict) -> None:
        cfg = self.config
        out = [
            "---",
            to_yaml({"title": cfg.title, "type": "home", "license": cfg.license.name or None, "tags": ["hub"]}
                    if cfg.license.name else {"title": cfg.title, "type": "home", "tags": ["hub"]}),
            "---",
            "",
            f"# {cfg.title}",
            "",
        ]
        if cfg.description:
            out += [cfg.description.strip(), ""]
        out += [
            (f"Generated from [{_repo_name(cfg.repo)}]({_repo_url(cfg.repo)}), latest version of each product. "
             "Do not edit generated notes by hand; rebuild instead. "
             "See [[AGENTS]] for how this vault is laid out and [[LICENSE]] for the licence of the content."),
            "",
        ]
        shown = set()
        for g in cfg.groups:
            built = [s for s in g.products if s in per_product]
            if not built:
                continue
            out.append(f"## {g.title}\n")
            if g.description:
                out.append(g.description + "\n")
            for slug in built:
                p = cfg.products[slug]
                desc = f": {p.description}" if p.description else ""
                out.append(f"- **{wikilink(self.product_hub(slug), p.title)}**{desc} ({per_product[slug]['pages']} notes)")
                shown.add(slug)
            out.append("")
        rest = [s for s in per_product if s not in shown]
        if rest:
            out.append("## Other\n")
            out += [f"- **{wikilink(self.product_hub(s), cfg.products[s].title)}** ({per_product[s]['pages']} notes)"
                    for s in sorted(rest)]
            out.append("")
        out.append("## Across products\n")
        out.append("### By type\n")
        type_counts = Counter(f["type"] for f in self.fields.values())
        for t in self.org.tax.types:
            if type_counts[t.id]:
                out.append(f"- {wikilink(self.all_hub(t.title), t.title)} ({type_counts[t.id]})")
        ed_counts = Counter(e for f in self.fields.values() for e in f["edition"])
        if ed_counts:
            out.append("\n### By edition\n")
            for e in self.org.tax.editions:
                if ed_counts[e.id]:
                    out.append(f"- {wikilink(self.all_hub(e.title), e.title)} ({ed_counts[e.id]}): #edition/{e.id}")
        extra = dict(self.home_sections)
        for c in self.org.tax.collections:
            if any(f.get("about", ("",))[0] == c.id for f in self.fields.values()):
                extra.setdefault(self.org.tax.home_heading, []).append(
                    f"- {wikilink(self.all_hub(c.title + ' by product'), c.title + ' by product')}")
        for heading, lines in extra.items():
            if lines:
                out.append(f"\n### {heading}\n")
                out += lines
        out.append("")
        self._write("Home.md", "\n".join(out))

    def _write_license(self) -> None:
        lic = self.config.license
        if not (lic.name or lic.notice):
            return
        lines = ["---", to_yaml({"title": "Licence of this content", "type": "license", "license": lic.name or None}),
                 "---", "", "# Licence of this content", ""]
        if lic.notice:
            lines += [lic.notice.strip(), ""]
        if lic.url:
            lines += [f"Licence: [{lic.name}]({lic.url})", ""]
        lines += [f"Source repository: [{_repo_name(self.config.repo)}]({_repo_url(self.config.repo)})", ""]
        self._write("LICENSE.md", "\n".join(lines))

    # -- meta ----------------------------------------------------------------
    def _write_meta(self, sources: list[Source], commit: str, commit_date: str, linker: Linker) -> dict:
        rows = []
        for p in sorted(self.pages, key=lambda p: p.note):
            f = self.fields[p.url]
            rows.append(json.dumps({
                "note": p.note + ".md",
                "title": p.doc.title,
                "description": p.doc.description,
                "product": p.product,
                "type": f["type"],
                "edition": f["edition"],
                "version": p.source.version,
                "url": self.full_url(p.url),
            }, ensure_ascii=False))
        self._write(f"{META_DIR}/index.jsonl", "\n".join(rows) + "\n")
        stats = {
            "brain": self.config.name,
            "upstream_repo": self.config.repo,
            "upstream_commit": commit,
            "upstream_commit_date": commit_date,
            "built_at": datetime.now(UTC).replace(microsecond=0).isoformat(),
            "sources": {s.id: s.version or "unversioned" for s in sources},
            "notes": len(self.pages),
            "hubs": len(self.trees),
            "links": linker.stats,
            "warnings": len(self.warnings),
        }
        self._write(f"{META_DIR}/build.json", json.dumps(stats, indent=2) + "\n")
        top_unresolved = sorted(linker.unresolved.items(), key=lambda kv: -kv[1])[:200]
        report = ["# Build report", "", "```json", json.dumps(stats, indent=2), "```", ""]
        if top_unresolved:
            report += ["## Most-linked pages not in the brain", "",
                       "Links to the docs site that stayed external (path: count).", ""]
            report += [f"- `{u}`: {n}" for u, n in top_unresolved]
            report.append("")
        if self.warnings:
            kinds = Counter(re.split(r"[:(]", re.sub(r"^[\w.-]+/[^\s:]*: ", "", w), maxsplit=1)[0].strip()[:80]
                            for w in self.warnings)
            report += ["## Warnings by kind", ""] + [f"- {n} × {k}" for k, n in kinds.most_common(60)] + [""]
            report += ["## Warnings", ""] + [f"- {w}" for w in self.warnings[:3000]] + [""]
        self._write(f"{META_DIR}/build-report.md", "\n".join(report))
        return stats

    # -- cleanup -------------------------------------------------------------
    def cleanup(self, rebuilt_products: set[str] | None) -> int:
        """Delete files written by the last build that this build did not produce.

        In a partial build only files inside the rebuilt products' folders are
        considered, so other products (and hubs) are left alone.
        """
        manifest = self.out / MANIFEST
        old = set(manifest.read_text().split()) if manifest.is_file() else set()
        new = set(self.written) | {MANIFEST}
        removed = 0
        for rel in sorted(old - new):
            top = rel.split("/", 1)[0]
            if rebuilt_products and (top not in rebuilt_products or top == HUBS_DIR):
                new.add(rel)
                continue
            path = self.out / rel
            if path.is_file():
                path.unlink()
                removed += 1
        for d in sorted((p for p in self.out.rglob("*") if p.is_dir()), key=lambda p: -len(p.parts)):
            if any(part.startswith(".") for part in d.relative_to(self.out).parts):
                continue
            if not any(d.iterdir()):
                d.rmdir()
        manifest.parent.mkdir(parents=True, exist_ok=True)
        manifest.write_text("\n".join(sorted(new)) + "\n")
        return removed


def _tree_urls(items: list[NavItem]):
    for item in items:
        if item.url and item.url.startswith("/"):
            yield item.url.rstrip("/")
        yield from _tree_urls(item.children)


def cap_code_lines(body: str, limit: int) -> str:
    """Cut lines longer than ``limit`` characters inside fenced code blocks (for example example
    output that embeds a whole vector), saying how much was left out. Prose is never cut."""
    out, fence = [], None
    for line in body.split("\n"):
        m = _FENCE.match(line)
        if m and fence is None:
            fence = m.group(2)
        elif m and m.group(2)[0] == fence[0] and len(m.group(2)) >= len(fence) and not line[m.end():].strip():
            fence = None
        elif fence is not None and len(line) > limit:
            keep = limit // 2
            line = f"{line[:keep]} … [{len(line) - keep:,} more characters cut; the full example is on the source page]"
        out.append(line)
    return "\n".join(out)


_FENCE = re.compile(r"^([ >]*)(`{3,}|~{3,})")


def _repo_url(repo: str) -> str:
    return repo.removesuffix(".git")


def _repo_name(repo: str) -> str:
    return "/".join(_repo_url(repo).rstrip("/").split("/")[-2:])

"""Adapter for MDX docs kept as one repository with a ``content/<source>/`` folder per source.

Upstream layout (``content/<source>/``):

* versioned sources keep one folder per version (``v1.21.x``); we take the
  latest stable one, as the site does (see :mod:`.versions`);
* pages are ``.mdx`` files under the source's ``content_dir``, shared text is
  in ``partials/`` and ``content/global/partials``;
* navigation is ``data/*-nav-data.json``, redirects are ``redirects.jsonc``.

Products and their sources are listed in ``brain.yaml``::

    products:
      widget:
        title: Widget
        sources:
          - {id: widget, versioned: true, content_dir: content, editions: [free, pro]}
          - {id: widget-cloud, versioned: false, content_dir: docs, editions: [cloud], label: Widget Cloud}

Optional extras (``adapter.options``):

* ``directive_tags``: ``{Tag: source-id}``; ``<!-- BEGIN: Tag:rule -->`` blocks
  are kept only in that source (and only when the version rule holds);
* ``badges``: ``{Component: {edition, label, text, shared_with}}``; a page that uses the
  component is tagged with that edition (see :class:`.mdx.Badge`);

* ``certifications``: import certification study guides from the docs site
  (see :mod:`.certifications`); each guide lists the docs notes it cites and
  those notes list the guides (``study_guides``);
* ``tutorials: true``: collect links to ``<site>/<product>/tutorials/...``
  into "Learning guides" hubs, with the notes that cite each tutorial.
"""

from __future__ import annotations

import json
import logging
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from itertools import product as cartesian
from pathlib import Path, PurePosixPath
from urllib.parse import quote

from ...core.build import wikilink
from ...core.config import Product
from ...core.links import Target, parse_jsonc
from ...core.model import Doc, NavItem, NavTree, Page, Source
from ..base import Adapter
from . import mdx
from .certifications import Guide, load_cert_config, load_guides
from .versions import latest_version

log = logging.getLogger(__name__)

SKIP_FILES = {"README.md", "AGENTS.md", "CLAUDE.md", "SETUP.md", "CONTRIBUTING.md"}
VERSION_SEGMENT_RE = re.compile(r"^(v?\d+\.(?:\d+|x)(?:\.(?:\d+|x))?|v\d{6}-\d+)$", re.IGNORECASE)
IMAGE_RE = re.compile(r"!\[(?P<alt>[^\]\n]*)\]\((?P<url>[^)\s]+)(?:\s+\"[^\"]*\")?\)")
HTML_SRC_RE = re.compile(r"""(?P<attr>\b(?:src|href))=(?P<q>["'])(?P<url>/[^"']*)(?P=q)""")
WIKILINK_TARGET_RE = re.compile(r"\[\[([^|#\]\\]+)")


def edition_list(source: list[str], badged: list[str], badges: list[mdx.Badge]) -> list[str]:
    """A page's editions: its source's, plus every edition whose badge it carries. In a
    source that lists both a badge's edition and its ``shared_with`` edition, the badge's
    edition stays only on pages that carry the badge. Taxonomy URL rules add more."""
    drop = {b.edition for b in badges
            if b.shared_with and b.shared_with in source and b.edition in source and b.edition not in badged}
    out = [e for e in source if e not in drop]
    return out + [e for e in badged if e not in out]


def url_for(rel_path: str, product: str) -> str:
    """Site path for a file below the source's content_dir (``index`` files drop it)."""
    parts = list(PurePosixPath(rel_path).with_suffix("").parts)
    if parts and parts[-1] == "index":
        parts.pop()
    return "/" + "/".join([product, *parts])


def note_path_for(rel_path: str, product: str) -> str:
    """Vault path (no .md): ``docs/secrets/kv/index.mdx`` -> ``vault/docs/secrets/kv/kv`` (folder note)."""
    parts = list(PurePosixPath(rel_path).with_suffix("").parts)
    if parts and parts[-1] == "index":
        parts.pop()
        parts.append(parts[-1] if parts else product)
    return "/".join([product, *parts])


def load_redirects(text: str) -> dict[str, str]:
    """Literal (non-pattern) redirects from a ``redirects.jsonc``."""
    try:
        entries = parse_jsonc(text)
    except json.JSONDecodeError:
        return {}
    out = {}
    for e in entries if isinstance(entries, list) else []:
        src, dst = e.get("source"), e.get("destination")
        if isinstance(src, str) and isinstance(dst, str) and not any(ch in src for ch in ":*(?"):
            out[src.rstrip("/") or "/"] = dst
    return out


@dataclass
class Tutorial:
    url: str
    product: str
    titles: Counter = field(default_factory=Counter)
    cited_by: set[str] = field(default_factory=set)  # note paths

    @property
    def title(self) -> str:
        if self.titles:
            return self.titles.most_common(1)[0][0]
        return self.url.rstrip("/").rsplit("/", 1)[-1].replace("-", " ").capitalize()

    @property
    def collection(self) -> str:
        parts = self.url.split("/tutorials", 1)[1].strip("/").split("/")
        return parts[0] if parts and parts[0] else "(all tutorials)"


class MdxAdapter(Adapter):
    name = "mdx"

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.code: dict[str, list[str]] = {}  # page url -> code blocks protected during linking
        self.latest: dict[str, set[str]] = defaultdict(set)  # product -> imported version folders
        self.guides: list[Guide] = []
        self.guide_bodies: dict[str, str] = {}
        self.guide_cites: dict[str, list[str]] = defaultdict(list)  # docs note -> guide notes
        self.tutorials: dict[str, Tutorial] = {}
        self.tutorial_re = re.compile(
            r"\[(?P<text>[^\]\n]*)\]\((?P<url>" + re.escape(self.config.site)
            + r"/(?P<product>[a-z0-9-]+)/tutorials(?:/[^)\s#?]*)?)[^)]*\)"
        )

    @property
    def _host(self) -> str:
        return self.config.site.split("//", 1)[-1]

    # -- sources -------------------------------------------------------------
    @staticmethod
    def _source_specs(p: Product) -> list[dict]:
        return [s for s in p.options.get("sources", []) if s.get("enabled", True)]

    def resolve(self, products: list[Product]) -> list[Source]:
        out = []
        for p in products:
            for spec in self._source_specs(p):
                sid = spec["id"]
                base = f"content/{sid}"
                dirs = self.up.list_dirs(base)
                if not dirs:
                    log.warning("Source %s not found upstream; skipping", sid)
                    continue
                version = None
                root = self.up.dir / base
                if spec.get("versioned"):
                    version = latest_version(dirs)
                    if version is None:
                        log.warning("No version folders for %s; skipping", sid)
                        continue
                    root = root / version
                out.append(Source(
                    product=p.slug, id=sid, version=version, root=root, url_base=f"/{p.slug}",
                    label=spec.get("label", sid), editions=list(spec.get("editions", [])),
                    extra={"content_dir": spec["content_dir"].strip("/"), "versioned": bool(spec.get("versioned"))},
                ))
        return out

    def sparse_patterns(self, sources: list[Source]) -> list[str]:
        patterns = ["/content/global/"]
        for s in sources:
            patterns.append("/" + s.root.relative_to(self.up.dir).as_posix() + "/")
            if s.extra["versioned"]:
                patterns.append(f"/content/{s.id}/global/")
        return patterns

    def unknown_sources(self) -> list[str]:
        known = {s["id"] for p in self.config.products.values() for s in p.options.get("sources", [])}
        return sorted(set(self.up.list_dirs("content")) - known - {"global"})

    # -- pages ---------------------------------------------------------------
    @staticmethod
    def _files(content_root: Path) -> list[tuple[Path, str]]:
        out = []
        for f in sorted(content_root.rglob("*")) if content_root.is_dir() else []:
            if f.suffix not in (".mdx", ".md") or not f.is_file():
                continue
            rel = f.relative_to(content_root).as_posix()
            parts = rel.split("/")
            if "partials" in parts or parts[0] == "templates" or f.name.startswith(("_", ".")):
                continue
            if f.name in SKIP_FILES or any(part.startswith(".") for part in parts):
                continue
            out.append((f, rel))
        return out

    def load(self, sources: list[Source]) -> list[Page]:
        pages = []
        content = self.up.dir / "content"
        badges = mdx.load_badges(self.config.adapter_options.get("badges"))
        for s in sources:
            product = self.config.products[s.product]
            content_dir = s.extra["content_dir"]
            content_root = s.root / content_dir
            ctx = mdx.PageContext(
                source_id=s.id, product=s.product, version=s.version,
                partials_dir=s.root / content_dir.split("/")[0] / "partials",
                global_partials_dir=content / "global" / "partials",
                content_root=content_root, upstream_content_dir=content,
                directive_tags=dict(self.config.adapter_options.get("directive_tags") or {}),
            )
            if s.version:
                self.latest[s.product].add(re.sub(r"\s*\(.*\)$", "", s.version))
            files = self._files(content_root)
            if not files:
                self.warnings.append(f"{s.id}: content dir {content_root} missing or empty")
            log.info("%-28s %-12s %5d pages", s.id, s.version or "(unversioned)", len(files))
            for f, rel in files:
                try:
                    d = mdx.convert(f.read_text(encoding="utf-8"), ctx, product.title, badges)
                except Exception as exc:  # noqa: BLE001 - keep going; report at the end
                    self.warnings.append(f"{s.id}/{rel}: conversion failed: {exc}")
                    continue
                url = url_for(rel, s.product)
                editions = edition_list(s.editions, d.editions, list(badges.values()))
                fm = d.frontmatter
                meta = {"last_modified": str(fm["last_modified"])} if fm.get("last_modified") else {}
                doc = Doc(
                    title=d.title, body=d.body, description=str(fm.get("description") or "").strip(),
                    headings=d.headings, meta=meta, warnings=list(d.warnings), editions=editions,
                )
                self.code[url] = d.code
                pages.append(Page(source=s, file=f.relative_to(self.up.dir), slug=url[len(s.url_base):].strip("/"),
                                  url=url, note=note_path_for(rel, s.product), doc=doc))
        cert = load_cert_config(self.config.adapter_options.get("certifications"))
        if cert.enabled:
            guides, warns = load_guides(self.config.site, self.cache_dir / "certifications", cert, offline=self.offline)
            built = {s.product for s in sources}
            self.guides = [g for g in guides if g.product in built]
            self.warnings += [f"certifications: {w}" for w in warns]
        return pages

    def redirects(self, sources: list[Source]) -> dict[str, str]:
        out: dict[str, str] = {}
        for s in sources:
            f = s.root / "redirects.jsonc"
            if f.is_file():
                out.update(load_redirects(f.read_text(encoding="utf-8")))
        return out

    # -- links ---------------------------------------------------------------
    def _normalise(self, path: str, follow_old_versions: bool = False) -> str | None:
        """Links pinned to the imported (latest) version point at the note. Links pinned to another
        version stay external (the docs mean that version), unless ``follow_old_versions``."""
        segments = [s for s in path.split("/") if s]
        if not segments:
            return path
        current = self.latest.get(segments[0], set())
        if any(s in current for s in segments[1:]):
            segments = [segments[0], *(s for s in segments[1:] if s not in current)]
            path = "/" + "/".join(segments)
        if any(VERSION_SEGMENT_RE.match(s) for s in segments):
            if not follow_old_versions:
                return None
            return "/" + "/".join(s for s in segments if not VERSION_SEGMENT_RE.match(s))
        return path

    def link_options(self) -> dict:
        products = set(self.config.products)

        def is_internal(path: str) -> bool:
            segments = [s for s in path.split("/") if s]
            return (bool(segments) and segments[0] in products and "tutorials" not in segments
                    and not path.startswith(("/img", "/api/", "/public/")))

        return {"normalise": self._normalise, "is_internal": is_internal}

    # -- write hooks -------------------------------------------------------------
    def _guides_for(self, builder) -> list:
        """Study guides of the products in the vault being built (all of them in a single vault)."""
        if builder.config.vault is None:
            return self.guides
        return [g for g in self.guides if g.product in builder.config.products]

    def before_notes(self, builder, linker) -> None:
        """Link the study guides and tell the docs notes which guides cite them."""
        guides = self._guides_for(builder)
        for g in guides:
            builder.targets[g.url] = Target(g.note, {})
        for g in guides:
            body = linker.rewrite_links(g.markdown, g.url, builder.targets[g.url],
                                        normalise=lambda p: self._normalise(p, follow_old_versions=True))
            self.guide_bodies[g.url] = body
            for note in WIKILINK_TARGET_RE.findall(body):
                if note != g.note and g.note not in self.guide_cites[note]:
                    self.guide_cites[note].append(g.note)
        for page in builder.pages:
            cites = self.guide_cites.get(page.note)
            if cites:
                page.doc.meta["study_guides"] = [f"[[{c}]]" for c in sorted(set(cites))]
                page.doc.tags.append("certification/cited")

    def on_note(self, page: Page, body: str) -> str:
        body = self._rewrite_images(body, page)
        if self.config.adapter_options.get("tutorials"):
            self._collect_tutorials(body, page.note)
        return mdx.restore_code(body, self.code.get(page.url, []))

    def _rewrite_images(self, body: str, page: Page) -> str:
        raw = self.config.raw_base.format(ref=self.config.ref)

        def asset_url(url: str) -> str | None:
            if not url.startswith(("/img/", "/public/")):
                return None
            rel = url.split("?")[0].split("#")[0].lstrip("/")
            for cand in (page.source.root / rel, page.source.root / "public" / rel):
                if cand.is_file() and raw:
                    return raw + quote(cand.relative_to(self.up.dir).as_posix())
            return self.config.site + quote(url, safe="/-_.~%")

        def md(m: re.Match) -> str:
            new = asset_url(m.group("url"))
            return f"![{m.group('alt')}]({new})" if new else m.group(0)

        def html(m: re.Match) -> str:
            new = asset_url(m.group("url"))
            return f"{m.group('attr')}={m.group('q')}{new}{m.group('q')}" if new else m.group(0)

        return HTML_SRC_RE.sub(html, IMAGE_RE.sub(md, body))

    def _collect_tutorials(self, body: str, note: str) -> None:
        for m in self.tutorial_re.finditer(body):
            url = m.group("url").rstrip("/")
            tut = self.tutorials.setdefault(url, Tutorial(url, m.group("product")))
            text = m.group("text").strip().strip("`*_")
            if text and len(text) < 120 and text.lower() not in {"tutorial", "tutorials", "here", "this tutorial"}:
                tut.titles[text] += 1
            tut.cited_by.add(note)

    def after_notes(self, builder, linker) -> None:
        heading = builder.org.tax.home_heading
        built = {p.product for p in builder.pages}
        guides = self._guides_for(builder)
        if guides:
            self._write_guides(builder, guides)
            builder.home_sections[heading].append(
                f"- {wikilink(builder.all_hub('Certifications'), 'Certification study guides')} "
                f"({len(guides)} guides)")
            for slug in built:
                mine = [g for g in guides if g.product == slug]
                if mine:
                    builder.product_sections[slug] += ["\n## Certification study guides\n"] + [
                        f"- {wikilink(g.note, g.title)} ({g.certification_title})" for g in mine]
        if self.config.adapter_options.get("tutorials"):
            self._write_learning_guides(builder, built)
            builder.home_sections[heading].append(
                f"- {wikilink(builder.all_hub('Learning guides'), 'Learning guides (tutorials)')} "
                f"({len(self.tutorials)} tutorials linked from the docs)")

    def _write_guides(self, builder, guides: list) -> None:
        products = builder.config.products
        for g in guides:
            body = self.guide_bodies[g.url]
            cited = sorted({m for m in WIKILINK_TARGET_RE.findall(body) if m != g.note})
            fm = {
                "title": g.title,
                "description": g.description or None,
                "product": g.product,
                "type": "certification",
                "certification": g.certification,
                "certification_title": g.certification_title,
                "url": self.config.site + g.url,
                "up": f"[[{builder.all_hub('Certifications')}]]",
                "related": [f"[[{builder.product_hub(g.product)}]]"] if g.product in products else None,
                "tags": [f"product/{g.product}", "type/certification", f"certification/{g.certification}"],
                "aliases": [g.title] if g.title else None,
            }
            lines = [
                "> [!info] Certification study guide",
                (f"> Imported from [{self._host}]({self.config.site + g.url}) for "
                f"**{g.certification_title}**. Links to docs point at notes in this vault; tutorials stay external."),
                "",
                body.strip(),
            ]
            if cited:
                lines += ["", f"## Docs notes this guide links to ({len(cited)})", ""] + [f"- [[{c}]]" for c in cited]
            lines += ["", "---", "", f"Source: <{self.config.site + g.url}>"]
            builder.hub_page(g.note, fm, [f"# {g.title}", "", *lines])
        lines = [(f"Certification study guides imported from {self._host}, by certification. "
                  "Each guide links its resources to docs notes; those notes list the guides in their "
                  "`study_guides` property. Back to [[Home]]."), ""]
        by_cert = defaultdict(list)
        for g in guides:
            by_cert[(g.certification, g.certification_title)].append(g)
        for (_slug, title), group in by_cert.items():
            lines.append(f"\n## {title}\n")
            lines += [f"- {wikilink(g.note, g.title)}" for g in group]
        builder.hub_page(builder.all_hub("Certifications"), {
            "title": "All - Certifications", "type": "hub", "up": "[[Home]]", "tags": ["hub", "type/certification"],
        }, lines)

    def _write_learning_guides(self, builder, built: set[str]) -> None:
        titles = {p.note: (p.doc.title or "").replace("|", "-") for p in builder.pages}
        products = self.config.products
        for slug in sorted(built):
            tuts = sorted((t for t in self.tutorials.values() if t.product == slug), key=lambda t: t.url)
            if not tuts:
                continue
            product = products[slug]
            name = builder.product_hub(slug)
            lines = [(f"Tutorials on {self._host} that the {product.title} docs link to, "
                      f"with the notes that cite them. Back to {wikilink(name, product.title)}."), ""]
            by_coll = defaultdict(list)
            for t in tuts:
                by_coll[t.collection].append(t)
            for coll in sorted(by_coll):
                lines.append(f"\n## {coll.replace('-', ' ').capitalize()}\n")
                for t in by_coll[coll]:
                    cites = sorted(t.cited_by)
                    shown = ", ".join(wikilink(c, titles.get(c) or c.rsplit("/", 1)[-1]) for c in cites[:6])
                    more = f" and {len(cites) - 6} more" if len(cites) > 6 else ""
                    lines.append(f"- [{t.title}]({t.url}) · cited by {shown}{more}")
            builder.hub_page(f"{name} - Learning guides", {
                "title": f"{product.title} - Learning guides", "type": "hub", "product": slug,
                "up": f"[[{name}]]", "tags": ["hub", "learning-guides", f"product/{slug}"],
            }, lines)
            builder.product_sections[slug] += [
                "\n## Learning guides\n",
                f"- {wikilink(f'{name} - Learning guides', 'Tutorials linked from these docs')} ({len(tuts)})"]
        lines = [(f"Tutorials on {self._host} linked from the docs, by product. "
                  "Tutorial text is not imported; each entry links to the site. Back to [[Home]]."), ""]
        counts = Counter(t.product for t in self.tutorials.values())
        for slug, n in sorted(counts.items()):
            title = products[slug].title if slug in products else slug
            if slug in built and slug in products:
                lines.append(f"- {wikilink(f'{builder.product_hub(slug)} - Learning guides', title)} ({n})")
            else:
                lines.append(f"- {title} ({n})")
        builder.hub_page(builder.all_hub("Learning guides"), {
            "title": "All - Learning guides", "type": "hub", "up": "[[Home]]", "tags": ["hub", "learning-guides"],
        }, lines)

    # -- navigation ------------------------------------------------------------
    def nav(self, sources: list[Source], pages: dict[str, Page]) -> list[NavTree]:
        trees = []
        for s in sources:
            product = self.config.products[s.product]
            data_dir = s.root / "data"
            files = {f.name[: -len("-nav-data.json")]: f for f in sorted(data_dir.glob("*-nav-data.json"))} \
                if data_dir.is_dir() else {}
            for section, nav_file in files.items():
                try:
                    nav = json.loads(nav_file.read_text(encoding="utf-8"))
                except json.JSONDecodeError as exc:
                    self.warnings.append(f"{nav_file}: bad nav JSON: {exc}")
                    continue
                name = s.label if len(files) == 1 else f"{s.label} - {section}"
                if not name.lower().startswith(product.title.lower()):
                    name = f"{product.title} - {name}"
                base = self._nav_base(s.product, section, nav, pages)
                trees.append(NavTree(
                    id=f"{s.id}:{section}", title=name, product=s.product, items=self._items(nav, base),
                    url=base, name=name, source=s.id, base=base,
                    description=(f"Navigation for **{s.label}** ({s.version or 'unversioned'}), "
                                 f"mirrored from [{base}]({self.config.site}{base})."),
                    meta={"source": s.id, "section": base.split("/", 2)[2] if base.count("/") >= 2 else section,
                          "edition": s.editions or None, "version": s.version or None,
                          "tags": [f"edition/{e}" for e in s.editions]},
                ))
        return trees

    def _items(self, items: list, base: str) -> list[NavItem]:
        out = []
        for item in items:
            if not isinstance(item, dict) or item.get("divider"):
                continue
            if "heading" in item:
                out.append(NavItem(title=str(item["heading"]), heading=True))
                continue
            title = str(item.get("title", "")).strip() or "Untitled"
            if "routes" in item:
                out.append(NavItem(title=title, children=self._items(item["routes"], base)))
            elif "path" in item:
                out.append(NavItem(title=title, url=base + ("/" + item["path"] if item["path"] else "")))
            elif "href" in item:
                href = item["href"]
                url = href.split("#")[0].split("?")[0] if href.startswith("/") else href
                out.append(NavItem(title=title, url=url if href.startswith(("/", "http")) else self.config.site + href))
        return out

    @staticmethod
    def _nav_base(product: str, nav_name: str, nav: list, pages: dict[str, Page]) -> str:
        """The URL prefix a nav file's relative paths hang off (``vault/api-docs`` or ``vault/docs``...)."""
        parts = nav_name.split("-")
        paths = list(_iter_nav_paths(nav))[:40]
        best, best_hits = f"/{product}/{nav_name}", -1
        root_hits = sum(1 for p in paths if (f"/{product}" + ("/" + p if p else "")) in pages)
        for seps in cartesian(["-", "/"], repeat=max(len(parts) - 1, 0)):
            name = parts[0] + "".join(sep + part for sep, part in zip(seps, parts[1:], strict=False))
            base = f"/{product}/{name}"
            hits = sum(1 for p in paths if (base + ("/" + p if p else "")) in pages)
            if hits > best_hits:
                best, best_hits = base, hits
        return f"/{product}" if root_hits > best_hits else best


def _iter_nav_paths(items: list):
    for item in items:
        if not isinstance(item, dict):
            continue
        if "path" in item:
            yield item["path"]
        if "routes" in item:
            yield from _iter_nav_paths(item["routes"])


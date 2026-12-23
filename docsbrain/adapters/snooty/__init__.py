"""Adapter for Snooty docs sources (MongoDB's docs monorepo, mongodb/docs).

Upstream layout (``content/``)::

    content/<project>/snooty.toml                 unversioned project
    content/<project>/source/**/*.txt             its pages (.rst files are includes)
    content/<project>/<version>/snooty.toml       versioned project, one folder per version
    content/table-of-contents/                    the site's unified navigation (TypeScript data)

The site's redirect rules (``platform/docs-site/src/redirects/*.json`` in
mongodb/docs) are read as data when ``adapter.options.upstream_redirects``
names them.

"Latest" for a versioned project is the folder the site serves as its
current release: ``current`` (drivers, tools) or ``manual`` (the Database
Manual), else the highest numbered version folder. ``upcoming`` (unreleased)
is never used. A product can pin a folder with ``version:`` in the config.
"""

from __future__ import annotations

import json
import logging
import posixpath
import re
import tomllib
import urllib.request
from collections import Counter, defaultdict
from pathlib import Path, PurePosixPath
from urllib.parse import quote

from ...core.config import Product
from ...core.links import parse_jsonc
from ...core.model import Doc, NavItem, NavTree, Page, Source
from ...core.redirects import is_pattern
from ...core.upstream import git
from ..base import Adapter
from . import rst
from .rstspec import fetch_rstspec, load_rstspec, parse_links
from .toc import TocNode, load_toc, version_allowed

log = logging.getLogger(__name__)

PREFERRED = ("current", "manual")
NEVER = {"upcoming", "master", "main", "draft"}
VERSION_RE = re.compile(r"^v?(\d+)(?:\.(\d+|x))?(?:\.(\d+|x))?$")


def latest_folder(folders: list[str]) -> str | None:
    """Pick the folder the site serves as the current release."""
    for name in PREFERRED:
        if name in folders:
            return name

    def key(name: str):
        m = VERSION_RE.match(name)
        return tuple(-1 if g in (None, "x") else int(g) for g in m.groups()) if m else (-2,)

    numbered = [f for f in folders if f not in NEVER and VERSION_RE.match(f)]
    return max(numbered, key=key) if numbered else None


def vote_base(urls: list[str], slugs: set[str]) -> str | None:
    """The URL prefix that turns most TOC URLs into known page slugs."""
    votes: Counter = Counter()
    for url in urls:
        segs = [s for s in url.strip("/").split("/") if s]
        for k in range(len(segs) + 1):
            if "/".join(segs[k:]) in slugs:
                votes["/" + "/".join(segs[:k])] += 1
                break
    return votes.most_common(1)[0][0] if votes else None


IMAGE_EXTS = ("png", "PNG", "jpg", "JPG", "jpeg", "gif", "svg", "bakedsvg", "webp", "ico", "mp4", "mov", "pdf")


class SnootyAdapter(Adapter):
    name = "snooty"

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.content = "content"
        self.toc_dir = f"{self.content}/table-of-contents"
        self._tree: list[str] | None = None
        self._files: set[str] = set()  # every file under content/ in the upstream tree
        self.projects: dict[str, rst.Project] = {}  # source id -> project
        self.slugs: dict[str, dict[str, Path]] = {}  # source id -> slug -> file
        self.site_of: dict[str, str] = {}  # snooty name (contentSite) -> source id
        self.toc: list[TocNode] = []
        self._shared: dict[str, str | None] = {}
        self.unresolved: Counter = Counter()
        self.unknown: Counter = Counter()

    # -- discovery -----------------------------------------------------------
    def _snooty_files(self) -> list[str]:
        if self._tree is None:
            files = self.up.list_files(self.content, recursive=True)
            self._files = set(files)
            self._tree = [f for f in files if f.endswith("/snooty.toml") and f.count("/") in (2, 3)]
        return self._tree

    def _layout(self) -> dict[str, list[str] | None]:
        """project -> version folders (None when unversioned)."""
        out: dict[str, list[str] | None] = {}
        for f in self._snooty_files():
            parts = f.split("/")
            if len(parts) == 3:
                out[parts[1]] = None
            elif out.get(parts[1], []) is not None:
                out.setdefault(parts[1], []).append(parts[2])
        return out

    def resolve(self, products: list[Product]) -> list[Source]:
        layout = self._layout()
        sources = []
        for p in products:
            project = p.options.get("project", p.slug)
            if project not in layout:
                self.warnings.append(f"{p.slug}: upstream project content/{project} not found")
                log.warning("%s: upstream project content/%s not found; skipping", p.slug, project)
                continue
            folders = layout[project]
            if folders is None:
                root, version = self.up.dir / self.content / project, None
            else:
                version = p.options.get("version") or latest_folder(folders)
                if version is None or version not in folders:
                    self.warnings.append(f"{p.slug}: no released version among {folders}")
                    continue
                root = self.up.dir / self.content / project / version
            sources.append(Source(product=p.slug, id=project if version is None else f"{project}/{version}",
                                  version=version, root=root, url_base=p.options.get("url_base", ""),
                                  label=p.title, extra={"project": project}))
        return sources

    def unknown_sources(self) -> list[str]:
        known = {p.options.get("project", p.slug) for p in self.config.products.values()}
        return sorted(set(self._layout()) - known)

    def sparse_patterns(self, sources: list[Source]) -> list[str]:
        pats = [f"/{self.toc_dir}/"] + [f"/{f}" for f in self._redirect_files()]
        for s in sources:
            rel = s.root.relative_to(self.up.dir).as_posix()
            pats.append(f"/{rel}/")
            # code examples are often symlinks to shared folders elsewhere in the repo
            for target in self._symlink_dirs(rel):
                if f"/{target}/" not in pats:
                    pats.append(f"/{target}/")
        # images are linked by URL, never read, and are most of the download
        return pats + [f"!*.{ext}" for ext in IMAGE_EXTS]

    def in_upstream(self, f: Path) -> bool:
        self._snooty_files()
        try:
            return f.relative_to(self.up.dir).as_posix() in self._files
        except ValueError:
            return False

    def _symlink_dirs(self, rel: str) -> list[str]:
        out = []
        listing = git(["ls-tree", "-r", "HEAD", rel + "/"], cwd=self.up.dir)
        for line in listing.splitlines():
            meta, _, path = line.partition("\t")
            mode, _type, sha = meta.split()
            if mode != "120000":
                continue
            link = git(["cat-file", "-p", sha], cwd=self.up.dir).strip()
            target = posixpath.normpath(posixpath.join(posixpath.dirname(path), link))
            if not target.startswith("..") and target.startswith(self.content + "/"):
                out.append(target)
        return out

    def status_lines(self, sources: list[Source]) -> list[str]:
        layout = self._layout()
        lines = []
        for s in sources:
            folders = layout.get(s.extra["project"])
            other = ", ".join(f for f in (folders or []) if f != s.version)
            lines.append(f"  {s.product:<24} content/{s.id:<34} {s.version or 'unversioned':<12}"
                         + (f" (also upstream: {other})" if other else ""))
        return lines

    # -- prepare ---------------------------------------------------------------
    def prepare(self, sources: list[Source]) -> None:
        opts = self.config.adapter_options.get("rstspec") or {}
        self.spec = load_rstspec(fetch_rstspec(self.cache_dir, self.offline, opts.get("url")),
                                 parse_links(opts.get("links")))
        raw_base = self.config.raw_base.format(ref=self.config.ref)
        for s in sources:
            toml_path = s.root / "snooty.toml"
            try:
                meta = tomllib.loads(toml_path.read_text(encoding="utf-8"))
            except (OSError, tomllib.TOMLDecodeError) as exc:
                self.warnings.append(f"{s.id}: cannot read snooty.toml: {exc}")
                meta = {}
            constants = {k: str(v) for k, v in (meta.get("constants") or {}).items()}
            subs = {k: str(v) for k, v in (meta.get("substitutions") or {}).items()}
            shared_root = meta.get("sharedinclude_root", "")
            project = rst.Project(
                id=s.id, name=meta.get("name", s.extra["project"]), source_dir=s.root / "source",
                constants=constants, substitutions=subs,
                image_url=lambda f, up=self.up.dir: raw_base + quote(f.relative_to(up).as_posix()),
                in_upstream=self.in_upstream,
                sharedinclude=(lambda path, root=shared_root: self._shared_include(root, path)) if shared_root else None,
                extra_roots=self._fetched_examples(s),
            )
            self.projects[s.id] = project
            self.site_of.setdefault(project.name, s.id)
            if not s.label or s.label == s.product:
                s.label = meta.get("title", s.label)
            src = project.source_dir
            slugs: dict[str, Path] = {}
            for f in sorted(src.rglob("*.txt")) if src.is_dir() else []:
                rel = f.relative_to(src).with_suffix("").as_posix()
                if rel.startswith(("includes/", "images/", "code-examples/", "code-snippets/")) or "/_" in "/" + rel:
                    continue
                slug = "" if rel == "index" else rel.removesuffix("/index")
                slugs.setdefault(slug, f)
            self.slugs[s.id] = slugs
        toc_root = self.up.dir / self.toc_dir
        try:
            self.toc = load_toc(toc_root) if (toc_root / "toc.ts").is_file() else []
        except Exception as exc:  # noqa: BLE001 - navigation is best effort
            self.warnings.append(f"table of contents could not be read: {exc}")
            self.toc = []
        urls_by_site: dict[str, list[str]] = defaultdict(list)

        def walk(nodes):
            for n in nodes:
                if n.url and n.site and not n.external:
                    urls_by_site[n.site].append(n.url)
                walk(n.children)

        walk(self.toc)
        by_id = {s.id: s for s in sources}
        for name, sid in self.site_of.items():
            s = by_id[sid]
            if s.url_base:
                continue
            urls = [self._sub_version(u, s) for u in urls_by_site.get(name, [])]
            base = vote_base(urls, set(self.slugs[sid]))
            s.url_base = (base if base not in (None, "/") else None) or f"/docs/{s.extra['project']}"
        for s in sources:
            s.url_base = "/" + s.url_base.strip("/")

    @staticmethod
    def _sub_version(url: str, s: Source) -> str:
        url = url.split("#")[0].split("?")[0]
        if ":version" in url:
            url = url.replace(":version", s.version or "")
        return re.sub(r"/{2,}", "/", url).rstrip("/") or "/"

    def _fetched_examples(self, s: Source) -> list[Path]:
        """Code examples a project's Makefile downloads before building (the Database Manual's
        ``make examples`` fetches driver test files from the driver repositories). The Makefile is
        read as data, never run: only ``curl ... <https URL> -o <path>`` lines on GitHub are used.
        Files go to ``.cache/<brain>/examples/<project>/``, laid out like the project folder."""
        if not self.config.adapter_options.get("fetch_examples", True):
            return []
        makefile = s.root / "Makefile"
        try:
            text = makefile.read_text(encoding="utf-8")
        except OSError:
            return []
        variables = dict(re.findall(r"^([A-Za-z_][A-Za-z0-9_]*)[ \t]*:?=[ \t]*(\S+)[ \t]*$", text, flags=re.MULTILINE))

        def expand(v: str) -> str:
            return re.sub(r"\$[({]([A-Za-z0-9_]+)[)}]", lambda m: variables.get(m.group(1), ""), v)

        root = self.cache_dir / "examples" / s.id
        pairs = []
        for m in re.finditer(r"^\s*curl\s[^\n]*?(https://raw\.githubusercontent\.com/\S+)\s+-o\s+(\S+)", text, flags=re.MULTILINE):
            dest = PurePosixPath(expand(m.group(2)))
            if dest.is_absolute() or ".." in dest.parts:
                continue
            pairs.append((m.group(1), root / dest))
        if not pairs:
            return []
        fetched = 0
        for url, dest in pairs:
            if self.offline:
                continue
            try:
                with urllib.request.urlopen(url, timeout=30) as resp:
                    data = resp.read()
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(data)
                fetched += 1
            except (OSError, ValueError):
                if not dest.is_file():
                    self.warnings.append(f"{s.id}: code example download failed: {url}")
        log.info("%s: %d code examples from the Makefile (%d downloaded)", s.id, len(pairs), fetched)
        return [root / "source"]

    def _shared_include(self, root: str, path: str) -> str | None:
        key = root + path.lstrip("/")
        if key in self._shared:
            return self._shared[key]
        cache = self.cache_dir / "sharedinclude" / path.lstrip("/")
        text = None
        if not self.offline:
            try:
                with urllib.request.urlopen(key, timeout=30) as resp:
                    text = resp.read().decode("utf-8")
                cache.parent.mkdir(parents=True, exist_ok=True)
                cache.write_text(text, encoding="utf-8")
            except (OSError, UnicodeDecodeError, ValueError):
                text = None
        if text is None and cache.is_file():
            text = cache.read_text(encoding="utf-8")
        self._shared[key] = text
        return text

    # -- pages -----------------------------------------------------------------
    def note_for(self, s: Source, slug: str) -> str:
        product = s.product
        if not slug:
            return f"{product}/{product}"
        if self._has_children(s.id, slug):
            return f"{product}/{slug}/{slug.rsplit('/', 1)[-1]}"
        return f"{product}/{slug}"

    def _has_children(self, sid: str, slug: str) -> bool:
        cache = self.__dict__.setdefault("_parents", {})
        if sid not in cache:
            parents = set()
            for o in self.slugs[sid]:
                parts = o.split("/")
                for k in range(1, len(parts)):
                    parents.add("/".join(parts[:k]))
            cache[sid] = parents
        return slug in cache[sid]

    def load(self, sources: list[Source]) -> list[Page]:
        pages: list[Page] = []
        self.labels: dict[str, list[tuple[str, str, str]]] = defaultdict(list)  # label -> [(sid, url#a, title)]
        self.objects: dict[tuple[str, str], list[tuple[str, str, str]]] = defaultdict(list)
        self.terms: dict[str, list[tuple[str, str, str]]] = defaultdict(list)
        self.docs: dict[tuple[str, str], tuple[str, str]] = {}
        self.toctrees: dict[tuple[str, str], list[tuple[str, str]]] = {}
        for s in sources:
            project = self.projects[s.id]
            count = 0
            for slug, f in self.slugs[s.id].items():
                page_doc = "/" + (f.relative_to(project.source_dir).with_suffix("").as_posix())
                try:
                    conv = rst.convert(f.read_text(encoding="utf-8"), project, self.spec, page_doc, f)
                except Exception as exc:  # noqa: BLE001 - keep going; report at the end
                    self.warnings.append(f"{s.id}/{slug or 'index'}: conversion failed: {exc!r}")
                    continue
                url = s.url_base.rstrip("/") + ("/" + slug if slug else "")
                url = url or "/"
                for k, v in conv.meta.pop("_unknown", {}).items():
                    self.unknown[k] += v
                meta = {}
                for fname, values in conv.meta.pop("facets", {}).items():
                    meta[fname.replace("-", "_")] = values
                meta.update(conv.meta)
                doc = Doc(title=conv.title, body=conv.body, description=conv.description,
                          headings=conv.headings, meta=meta, warnings=conv.warnings)
                page = Page(source=s, file=f.relative_to(self.up.dir), slug=slug, url=url,
                            note=self.note_for(s, slug), doc=doc)
                pages.append(page)
                count += 1
                title = conv.title or slug
                self.docs[(s.id, page_doc)] = (url, title)
                if page_doc.endswith("/index"):
                    self.docs[(s.id, page_doc[: -len("/index")] or "/")] = (url, title)
                self.toctrees[(s.id, page_doc)] = conv.toctree
                for label, (anchor, ltitle) in conv.labels.items():
                    self.labels[label].append((s.id, url + (f"#{anchor}" if anchor else ""), ltitle or title))
                for key, (anchor, text) in conv.objects.items():
                    if anchor:
                        self.objects[key].append((s.id, f"{url}#{anchor}", text))
                for term, (anchor, text) in conv.terms.items():
                    self.terms[term].append((s.id, f"{url}#{anchor}", text))
            log.info("%-24s %-36s %5d pages  %s", s.product, s.id, count, s.url_base)
        return pages

    def finish(self, pages: list[Page]) -> None:
        manual = self.site_of.get("docs")

        def pick(cands: list[tuple[str, str, str]], sid: str):
            if not cands:
                return None
            for c in cands:
                if c[0] == sid:
                    return c
            for c in cands:
                if c[0] == manual:
                    return c
            return cands[0]

        for page in pages:
            sid = page.source.id

            def lookup(kind: str, scope: str, target: str, sid=sid):
                if kind == "ref":
                    c = pick(self.labels.get(target, []), sid)
                elif kind == "term":
                    c = pick(self.terms.get(target, []), sid)
                elif kind == "obj":
                    c = pick(self.objects.get((scope, target), []), sid)
                    if c is None and scope == "option" and " " in target:
                        c = pick(self.objects.get((scope, target.split(" ", 1)[1]), []), sid)
                elif kind == "doc":
                    found = self.docs.get((scope, target))
                    return found
                else:
                    c = None
                return (c[1], c[2]) if c else None

            page.doc.body = rst.resolve_refs(
                page.doc.body, lookup, lambda kind, target: self.unresolved.update([f"{kind}: {target}"]))
        if self.unresolved:
            self.warnings.append(f"unresolved references: {sum(self.unresolved.values())} "
                                 f"({len(self.unresolved)} distinct; most are in products not imported)")
            for key, n in self.unresolved.most_common(150):
                self.warnings.append(f"unresolved reference {key} ({n}x)")
        for key, n in self.unknown.most_common(80):
            self.warnings.append(f"unsupported {key} ({n}x), rendered as text")

    def _redirect_files(self) -> list[str]:
        files = self.config.adapter_options.get("upstream_redirects") or []
        return [files] if isinstance(files, str) else list(files)

    def _upstream_redirects(self) -> dict[str, str]:
        """The site's own redirect rules, from JSON files in the upstream repository."""
        out: dict[str, str] = {}
        for rel in self._redirect_files():
            f = self.up.dir / rel
            if not f.is_file():
                self.warnings.append(f"upstream redirects file {rel} not found")
                continue
            try:
                text = f.read_text(encoding="utf-8")
                try:
                    rules = json.loads(text)
                except ValueError:
                    rules = parse_jsonc(text)
            except ValueError as e:
                self.warnings.append(f"upstream redirects file {rel} could not be read: {e}")
                continue
            for r in rules if isinstance(rules, list) else []:
                src, dest = r.get("source"), r.get("destination")
                if not isinstance(src, str) or not isinstance(dest, str) or r.get("has") or r.get("missing"):
                    continue
                key = src if is_pattern(src) else (src.rstrip("/") or "/")
                out.setdefault(key, dest)
        return out

    def redirects(self, sources: list[Source]) -> dict[str, str]:
        """Version-less and legacy URL forms the docs link to, then the site's own rules."""
        out: dict[str, str] = {}
        for s in sources:
            base = s.url_base.rstrip("/")
            if s.version and base.endswith("/" + s.version):
                bare = base[: -len(s.version) - 1]
                out.setdefault(bare, base)
                for alias in ("current", "stable", "master", "upcoming"):
                    if alias != s.version:
                        out.setdefault(f"{bare}/{alias}/*", base)
            elif not s.version:
                for alias in ("current", "stable", "master"):
                    out.setdefault(f"{base}/{alias}/*", base)
        for k, v in self._upstream_redirects().items():
            out.setdefault(k, v)
        # hand-written rules win, and come first so their patterns are tried first
        hand = dict(self.config.adapter_options.get("redirects") or {})
        return {**hand, **{k: v for k, v in out.items() if k not in hand}}

    # -- navigation --------------------------------------------------------------
    def nav(self, sources: list[Source], pages: dict[str, Page]) -> list[NavTree]:
        by_id = {s.id: s for s in sources}
        trees: list[NavTree] = []
        ids: Counter = Counter()

        def source_for(site: str | None) -> Source | None:
            sid = self.site_of.get(site or "")
            return by_id.get(sid) if sid else None

        def url_of(node: TocNode) -> str | None:
            if not node.url:
                return None
            if node.external or node.url.startswith("http"):
                return node.url
            s = source_for(node.site)
            return self._sub_version(node.url, s) if s else node.url.split("#")[0].rstrip("/") or "/"

        def make_tree(title: str, nodes: list[TocNode], url: str | None, key: str) -> str:
            ids[key] += 1
            tid = key if ids[key] == 1 else f"{key}-{ids[key]}"
            tree = NavTree(id=tid, title=title, product="", items=[], url=url)
            trees.append(tree)
            tree.items = items_of(nodes)
            products = Counter(pages[u].product for u in _urls(tree.items) if u in pages)
            tree.product = products.most_common(1)[0][0] if products else ""
            return tid

        def items_of(nodes: list[TocNode]) -> list[NavItem]:
            out = []
            for n in nodes:
                s = source_for(n.site)
                names = {s.version} if s and s.version else set()
                if not version_allowed(n.versions, names):
                    continue
                url = url_of(n)
                if n.module is not None and n.children:
                    key = n.module.stem
                    tid = make_tree(n.label, n.children, url, key)
                    out.append(NavItem(title=n.label, url=url, hub=tid))
                    continue
                item = NavItem(title=n.label, url=url, heading=n.heading or (not url and bool(n.children)))
                item.children = items_of(n.children)
                if item.url or item.children:
                    out.append(item)
            return out

        for l1 in self.toc:
            make_tree(l1.label, l1.children, url_of(l1), "l1-" + re.sub(r"\W+", "-", l1.label.lower()).strip("-"))
        # keep only trees that reach an imported page (directly or through a kept sub-tree)
        keep: set[str] = set()
        changed = True
        while changed:
            changed = False
            for t in trees:
                if t.id in keep:
                    continue
                if any(u in pages for u in _urls(t.items)) or any(h in keep for h in _hubs(t.items)):
                    keep.add(t.id)
                    changed = True
        trees = [t for t in trees if t.id in keep]
        for t in trees:
            _prune_hubs(t.items, keep)
        # products the unified TOC does not cover: fall back to toctree directives
        covered = {t.product for t in trees}
        for s in sources:
            if s.product in covered:
                continue
            items = self._toctree_items(s, "/index", set())
            if items:
                trees.append(NavTree(id=f"toctree-{s.product}", title=f"{s.label} contents", product=s.product,
                                     items=items, url=s.url_base))
        return trees

    def _toctree_items(self, s: Source, doc: str, seen: set) -> list[NavItem]:
        if doc in seen or len(seen) > 5000:
            return []
        seen.add(doc)
        out = []
        for title, target in self.toctrees.get((s.id, doc), []):
            if target.startswith("http"):
                out.append(NavItem(title=title or target, url=target))
                continue
            found = self.docs.get((s.id, target))
            if not found:
                continue
            url, ptitle = found
            item = NavItem(title=title or ptitle, url=url)
            item.children = self._toctree_items(s, target, seen)
            out.append(item)
        return out


def _urls(items: list[NavItem]):
    for it in items:
        if it.url and it.url.startswith("/"):
            yield it.url.rstrip("/") or "/"
        yield from _urls(it.children)


def _hubs(items: list[NavItem]):
    for it in items:
        if it.hub:
            yield it.hub
        yield from _hubs(it.children)


def _prune_hubs(items: list[NavItem], keep: set[str]) -> None:
    for it in items:
        if it.hub and it.hub not in keep:
            it.hub = None
        _prune_hubs(it.children, keep)

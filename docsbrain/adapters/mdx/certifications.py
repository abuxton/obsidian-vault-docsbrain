"""Import HashiCorp certification study guides from developer.hashicorp.com.

The guides are tutorials, not part of web-unified-docs, so they are read from
the public site. Only certification study/review pages are imported (see
the ``certifications`` adapter option); other tutorials stay external links.

Pages are cached in the adapter cache (``certifications/``) so ``--offline`` builds work
and a failed fetch falls back to the last good copy.
"""

from __future__ import annotations

import logging
import re
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from html.parser import HTMLParser
from pathlib import Path

log = logging.getLogger(__name__)

USER_AGENT = "docsbrain-docs-importer (+https://github.com/abuxton/obsidian-vault-docsbrain)"


@dataclass
class CertConfig:
    enabled: bool
    index: str
    include: re.Pattern
    exclude: re.Pattern | None
    extra: list[str]


def load_cert_config(raw: dict | None) -> CertConfig:
    """Settings from the adapter's ``certifications`` option (see the brain's brain.yaml)."""
    raw = raw or {}
    return CertConfig(
        enabled=bool(raw.get("enabled", False)),
        index=raw.get("index", "/certifications"),
        include=re.compile(raw.get("include", "(study|review)")),
        exclude=re.compile(raw["exclude"]) if raw.get("exclude") else None,
        extra=list(raw.get("extra", [])),
    )


@dataclass
class Guide:
    url: str  # site path, e.g. /terraform/tutorials/certification-004/associate-study-004
    certification: str  # e.g. terraform-associate
    certification_title: str
    title: str
    description: str
    markdown: str  # body with site-relative links

    @property
    def product(self) -> str:
        return self.url.strip("/").split("/")[0]

    @property
    def note(self) -> str:
        return self.url.strip("/")


# --------------------------------------------------------------------------
# Fetching
# --------------------------------------------------------------------------
class Fetcher:
    def __init__(self, site: str, cache: Path, offline: bool = False):
        self.site = site.rstrip("/")
        self.cache = cache
        self.offline = offline
        self.warnings: list[str] = []

    def get(self, path: str) -> str | None:
        name = re.sub(r"[^A-Za-z0-9._-]+", "_", path.strip("/")) or "index"
        cached = self.cache / f"{name}.html"
        if not self.offline:
            req = urllib.request.Request(self.site + path, headers={"User-Agent": USER_AGENT})
            try:
                with urllib.request.urlopen(req, timeout=30) as resp:
                    html = resp.read().decode("utf-8", "replace")
                self.cache.mkdir(parents=True, exist_ok=True)
                cached.write_text(html, encoding="utf-8")
                return html
            except (urllib.error.URLError, TimeoutError, OSError) as exc:
                self.warnings.append(f"fetch {path} failed ({exc}); using cache if present")
        if cached.is_file():
            return cached.read_text(encoding="utf-8")
        self.warnings.append(f"no copy of {path}")
        return None


def _links(html: str, pattern: str) -> list[str]:
    seen: list[str] = []
    for m in re.finditer(r'href="(' + pattern + r')"', html):
        href = m.group(1).split("#")[0].split("?")[0].rstrip("/")
        if href and href not in seen:
            seen.append(href)
    return seen


def _title(html: str) -> str:
    m = re.search(r"<h1[^>]*>(.*?)</h1>", html, re.DOTALL)
    if m:
        return _text(m.group(1))
    m = re.search(r"<title>(.*?)</title>", html, re.DOTALL)
    return _text(m.group(1)).split("|")[0].strip() if m else ""


def _meta_description(html: str) -> str:
    m = re.search(r'<meta name="description" content="([^"]*)"', html)
    return _unescape(m.group(1)) if m else ""


def _text(fragment: str) -> str:
    return _unescape(re.sub(r"<[^>]+>", "", fragment)).strip()


def _unescape(s: str) -> str:
    import html as _html

    return _html.unescape(s)


def discover(fetcher: Fetcher, cfg: CertConfig) -> list[tuple[str, str, str]]:
    """Return (guide path, certification slug, certification title) tuples."""
    out: list[tuple[str, str, str]] = []
    index = fetcher.get(cfg.index)
    if index is None:
        return out
    certs = [c for c in _links(index, r"/certifications/[a-z0-9-]+") if not c.endswith("/signin")]
    for cert in certs:
        page = fetcher.get(cert)
        if page is None:
            continue
        cert_slug = cert.rsplit("/", 1)[-1]
        cert_title = _title(page) or cert_slug.replace("-", " ").title()
        for coll in _links(page, r"/[a-z0-9-]+/tutorials/[A-Za-z0-9_-]+"):
            coll_html = fetcher.get(coll)
            if coll_html is None:
                continue
            for guide in _links(coll_html, re.escape(coll) + r"/[A-Za-z0-9_-]+"):
                last = guide.rsplit("/", 1)[-1]
                wanted = cfg.include.search(last) and not (cfg.exclude and cfg.exclude.search(last))
                if wanted and all(g[0] != guide for g in out):
                    out.append((guide, cert_slug, cert_title))
    for extra in cfg.extra:
        if all(g[0] != extra for g in out):
            out.append((extra.rstrip("/"), "other", "Other study guides"))
    return out


def load_guides(site: str, cache: Path, cfg: CertConfig, offline: bool = False) -> tuple[list[Guide], list[str]]:
    if not cfg.enabled:
        return [], []
    fetcher = Fetcher(site, cache, offline)
    guides = []
    for path, cert, cert_title in discover(fetcher, cfg):
        html = fetcher.get(path)
        if html is None:
            continue
        body = html_to_markdown(html)
        if not body.strip():
            fetcher.warnings.append(f"{path}: no article content found")
            continue
        guides.append(Guide(path, cert, cert_title, _title(html), _meta_description(html), body))
    log.info("Certification guides: %d imported", len(guides))
    return guides, fetcher.warnings


# --------------------------------------------------------------------------
# HTML -> Markdown (only what tutorial articles use)
# --------------------------------------------------------------------------
BLOCKS = {"h2", "h3", "h4", "h5", "p", "ul", "ol", "pre", "blockquote", "table"}
SKIP = {"svg", "script", "style", "button"}


class _Article(HTMLParser):
    """Collects the MDX-rendered article body (elements with ``mdx-`` classes, and tables)."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.out: list[str] = []
        self.depth = 0  # depth inside a captured top-level block
        self.skip = 0
        self.list_stack: list[str] = []
        self.li_depth = 0
        self.href: list[str | None] = []
        self.in_pre = False
        self.buf: list[str] = []
        self.rows: list[list[str]] | None = None  # inside a table
        self.cell: list[str] | None = None  # inside a table cell

    def _put(self, s: str) -> None:
        (self.cell if self.cell is not None else self.buf).append(s)

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        cls = a.get("class") or ""
        if self.skip or tag in SKIP or "permalink" in cls:
            self.skip += 1
            return
        if not self.depth:
            if (tag in BLOCKS and "mdx" in cls) or tag == "table":
                self.depth = 1
                self.buf = []
                self._open(tag, a)
            return
        self.depth += 1
        self._open(tag, a)

    def _open(self, tag, a):
        in_cell = self.cell is not None
        if tag in ("h2", "h3", "h4", "h5"):
            self._put("\n\n" + "#" * int(tag[1]) + " ")
        elif tag == "p":
            self._put(" " if (self.li_depth or in_cell) else "\n\n")
        elif tag in ("ul", "ol"):
            self.list_stack.append(tag)
            if not in_cell:
                self._put("\n")
        elif tag == "li":
            self.li_depth += 1
            if in_cell:
                self._put("; " if "".join(self.cell).strip() else "")
            else:
                indent = "  " * (len(self.list_stack) - 1)
                marker = "1." if self.list_stack and self.list_stack[-1] == "ol" else "-"
                self._put(f"\n{indent}{marker} ")
        elif tag == "a":
            self.href.append(a.get("href"))
            self._put("[")
        elif tag in ("strong", "b"):
            self._put("**")
        elif tag in ("em", "i"):
            self._put("_")
        elif tag == "code" and not self.in_pre:
            self._put("`")
        elif tag == "pre":
            self.in_pre = True
            self._put("\n\n```\n")
        elif tag == "br":
            self._put(" " if in_cell else "\n")
        elif tag == "blockquote":
            self._put("\n\n> ")
        elif tag == "table":
            self.rows = []
        elif tag == "tr" and self.rows is not None:
            self.rows.append([])
        elif tag in ("td", "th") and self.rows is not None:
            self.cell = []

    def handle_endtag(self, tag):
        if self.skip:
            self.skip -= 1
            return
        if not self.depth:
            return
        self._close(tag)
        self.depth -= 1
        if self.depth == 0:
            self.out.append("".join(self.buf))
            self.buf = []

    def _close(self, tag):
        if tag == "li":
            self.li_depth = max(0, self.li_depth - 1)
        elif tag in ("ul", "ol") and self.list_stack:
            self.list_stack.pop()
            if not self.list_stack and self.cell is None:
                self._put("\n")
        elif tag == "a":
            href = self.href.pop() if self.href else None
            self._put(f"]({href})" if href else "]")
        elif tag in ("strong", "b"):
            self._put("**")
        elif tag in ("em", "i"):
            self._put("_")
        elif tag == "code" and not self.in_pre:
            self._put("`")
        elif tag == "pre":
            self.in_pre = False
            self._put("\n```\n")
        elif tag in ("td", "th") and self.cell is not None:
            text = re.sub(r"\s+", " ", "".join(self.cell)).strip()
            text = re.sub(r"\s+;", ";", text).strip("; ").replace("|", "\\|")
            if self.rows:
                self.rows[-1].append(text)
            self.cell = None
        elif tag == "table" and self.rows is not None:
            rows = [r for r in self.rows if r]
            self.rows = None
            if rows:
                width = max(len(r) for r in rows)
                rows = [r + [""] * (width - len(r)) for r in rows]
                md = ["| " + " | ".join(rows[0]) + " |", "|" + " --- |" * width]
                md += ["| " + " | ".join(r) + " |" for r in rows[1:]]
                self.buf.append("\n\n" + "\n".join(md) + "\n\n")

    def handle_startendtag(self, tag, attrs):
        if tag == "br" and self.depth and not self.skip:
            self._put(" " if self.cell is not None else "\n")

    def handle_data(self, data):
        if self.skip or not self.depth:
            return
        if not self.in_pre:
            data = re.sub(r"\s+", " ", data)
        self._put(data)


def html_to_markdown(html: str) -> str:
    parser = _Article()
    parser.feed(html)
    text = "".join(parser.out)
    text = re.sub(r"[ \t]+\n", "\n", text)
    text = re.sub(r"\n[ \t]+\n", "\n\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    text = re.sub(r"\[\s+", "[", text)
    text = re.sub(r"\s+\]\(", "](", text)
    text = re.sub(r"^(\s*(?:-|1\.)) +", r"\1 ", text, flags=re.MULTILINE)
    return text.strip() + "\n"


@dataclass
class GuideIndex:
    """Which docs notes each guide links to (filled while writing)."""

    cites: dict[str, set[str]] = field(default_factory=dict)  # docs note -> guide notes

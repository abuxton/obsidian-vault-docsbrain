"""Rewrite Markdown links: pages in the brain become wikilinks.

Adapters write links to the docs site as site paths (``/docs/manual/x``) or
full site URLs. A link whose path is a page we imported becomes an Obsidian
wikilink (to the heading when the anchor is known); every other link to the
site becomes an absolute link, so nothing is left dangling. When a brain is
split into several vaults, a link to a page that lives in another vault opens
that vault in Obsidian (an ``obsidian://open`` link).
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from dataclasses import dataclass
from urllib.parse import quote, urljoin, urlsplit

from .redirects import PatternRedirects, is_pattern

LINK_RE = re.compile(
    r"(?<![!\\])\[(?P<text>(?:[^\[\]\n]|\[[^\[\]\n]*\])*)\]"
    r"\((?P<url><[^>\n]*>|[^()\s]*(?:\([^()\s]*\)[^()\s]*)*)(?:\s+\"(?P<title>[^\"]*)\")?\)"
)
IMAGE_RE = re.compile(r"!\[(?P<alt>[^\]\n]*)\]\((?P<url>[^)\s]+)(?:\s+\"[^\"]*\")?\)")
FENCE_RE = re.compile(r"^\s*(```|~~~)")


def site_hosts(site: str) -> tuple[str, ...]:
    host = urlsplit(site).netloc
    bare = host.removeprefix("www.")
    return tuple(f"{scheme}://{h}" for scheme in ("https", "http") for h in (f"www.{bare}", bare))


def parse_jsonc(text: str):
    """Parse JSON with // and /* */ comments and trailing commas."""
    out = []
    i, n = 0, len(text)
    in_str = False
    while i < n:
        c = text[i]
        if in_str:
            out.append(c)
            if c == "\\" and i + 1 < n:
                out.append(text[i + 1])
                i += 2
                continue
            if c == '"':
                in_str = False
            i += 1
            continue
        if c == '"':
            in_str = True
            out.append(c)
            i += 1
        elif text.startswith("//", i):
            j = text.find("\n", i)
            i = n if j == -1 else j
        elif text.startswith("/*", i):
            j = text.find("*/", i + 2)
            i = n if j == -1 else j + 2
        else:
            out.append(c)
            i += 1
    cleaned = re.sub(r",(\s*[\]}])", r"\1", "".join(out))
    return json.loads(cleaned) if cleaned.strip() else []


def wiki_heading(heading: str) -> str:
    """Heading text as it may appear after ``#`` in a wikilink."""
    return re.sub(r"\s+", " ", re.sub(r"[#|\[\]^]", " ", heading)).strip()


@dataclass
class Target:
    note: str  # vault path without .md
    headings: dict[str, str]  # anchor -> heading text
    vault: str | None = None  # another vault's name, when the page lives there


def obsidian_link(vault: str, note: str) -> str:
    return f"obsidian://open?vault={quote(vault, safe='')}&file={quote(note, safe='/')}"


class Linker:
    def __init__(self, index: dict[str, Target], redirects: dict[str, str], site: str,
                 internal_prefixes: tuple[str, ...] = ("/",),
                 normalise: Callable[[str], str | None] | None = None,
                 is_internal: Callable[[str], bool] | None = None):
        """``normalise`` (from the adapter) rewrites a site path before lookup, or returns None to
        keep the link external (for example a link pinned to an older version). ``is_internal``
        says whether an unresolved path counts as a missing docs page in the build report."""
        self.index = index
        # keys ending in "/*" are prefix rules: "/old/*" -> "/new" maps /old/x to /new/x;
        # keys with ":name" parts are path patterns (see core.redirects), tried last
        self.redirects = {k: v for k, v in redirects.items() if not k.endswith("/*") and not is_pattern(k)}
        self.prefixes = sorted(((k[:-2], v.rstrip("/")) for k, v in redirects.items()
                                if k.endswith("/*") and not is_pattern(k)),
                               key=lambda kv: -len(kv[0]))
        self.patterns = PatternRedirects({k: v for k, v in redirects.items() if is_pattern(k)})
        self.site = site.rstrip("/")
        self.hosts = site_hosts(site)
        # site paths that count as docs pages for the "unresolved" report
        self.internal_prefixes = internal_prefixes
        self.normalise = normalise
        self.is_internal = is_internal or (lambda path: path.startswith(self.internal_prefixes))
        self.stats = {"wikilinks": 0, "external": 0, "unresolved_internal": 0}
        if any(tg.vault for tg in index.values()):
            self.stats["other_vault"] = 0
        self.unresolved: dict[str, int] = {}

    # -- resolution ------------------------------------------------------
    def resolve_path(self, path: str) -> Target | None:
        path = path.rstrip("/") or "/"
        for _ in range(6):
            if path in self.index:
                return self.index[path]
            nxt = self.redirects.get(path)
            if not nxt:
                nxt = next((new + path[len(old):] for old, new in self.prefixes
                            if path == old or path.startswith(old + "/")), None)
            if not nxt:
                nxt = self.patterns.apply(path)
            if not nxt:
                return None
            for host in self.hosts:
                if nxt.startswith(host):
                    nxt = nxt[len(host):] or "/"
            if nxt.startswith("http"):
                return None
            path = nxt.split("#")[0].split("?")[0].rstrip("/") or "/"
        return None

    def site_path(self, url: str, page_url: str) -> str | None:
        """Site-absolute path for a link to the docs site, else None."""
        for host in self.hosts:
            if url == host or url.startswith(host + "/"):
                return url[len(host):] or "/"
        if re.match(r"^[a-z][a-z0-9+.-]*:", url, re.IGNORECASE) or url.startswith("//"):
            return None
        if url.startswith("/"):
            return url
        if url.startswith("#"):
            return page_url + url
        return urljoin(page_url.rstrip("/") + "/", url)

    def site_url(self, path: str) -> str:
        return self.site + quote(path, safe="/-_.~%#?=&")

    # -- rewriting -------------------------------------------------------
    def rewrite_links(self, body: str, page_url: str, self_target: Target | None,
                      normalise: Callable[[str], str | None] | None = None) -> str:
        """Rewrite every link outside fenced code. ``normalise`` overrides the linker's own."""
        out, fenced = [], False
        norm = normalise or self.normalise
        for line in body.split("\n"):
            if FENCE_RE.match(line):
                fenced = not fenced
                out.append(line)
                continue
            out.append(line if fenced else self._rewrite_line(line, page_url, self_target, norm))
        return "\n".join(out)

    def _rewrite_line(self, line: str, page_url: str, self_target: Target | None,
                      normalise: Callable[[str], str | None] | None = None) -> str:
        in_table = line.lstrip().startswith("|")

        def repl(m: re.Match) -> str:
            text = m.group("text")
            url = m.group("url").strip("<>")
            if not url:
                return m.group(0)
            spath = self.site_path(url, page_url)
            if spath is None:
                return m.group(0)
            path, _, anchor = spath.partition("#")
            path = path.split("?")[0]
            lookup = normalise(path) if normalise else path
            if lookup is not None and lookup != path:
                path = lookup
                spath = path + (f"#{anchor}" if anchor else "")
            target = self.resolve_path(lookup) if lookup is not None else None
            if target is None:
                self.stats["external"] += 1
                if self.is_internal(path):
                    self.stats["unresolved_internal"] += 1
                    key = path.rstrip("/") or "/"
                    self.unresolved[key] = self.unresolved.get(key, 0) + 1
                title = f' "{m.group("title")}"' if m.group("title") else ""
                return f"[{text}]({self.site_url(spath)}{title})"
            if target.vault:
                self.stats["other_vault"] += 1
                title = f' "{m.group("title")}"' if m.group("title") else ""
                return f"[{text}]({obsidian_link(target.vault, target.note)}{title})"
            self.stats["wikilinks"] += 1
            heading = target.headings.get(anchor, "") if anchor else ""
            dest = "" if target is self_target else target.note
            if heading:
                dest += "#" + wiki_heading(heading)
            elif not dest:
                dest = target.note
            alias = re.sub(r"\\([^\w\s])", r"\1", text).replace("|", "-").replace("]]", "] ]") if text else ""
            sep = "\\|" if in_table else "|"
            return f"[[{dest}{sep}{alias}]]" if alias else f"[[{dest}]]"

        return LINK_RE.sub(repl, line)

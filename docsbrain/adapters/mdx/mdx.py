"""Turn one upstream .mdx page into Obsidian-flavoured Markdown.

The conversion is split in two so links can be resolved once every page is
known:

* :func:`convert` does everything that only needs the page itself (partials,
  content-exclusion directives, JSX components, comments). Code is swapped for
  placeholder tokens so nothing inside code blocks is ever rewritten.
* :meth:`Doc.render` restores code after the core linker has rewritten
  links.
"""

from __future__ import annotations

import logging
import os
import re
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from .versions import version_key

log = logging.getLogger(__name__)

TOKEN = "\u0000{kind}{n}\u0000"
TOKEN_RE = re.compile("\u0000(CB|IC)(\\d+)\u0000")

FRONTMATTER_RE = re.compile(r"\A---[ \t]*\r?\n(.*?)\r?\n---[ \t]*(?:\r?\n|\Z)", re.DOTALL)
INCLUDE_RE = re.compile(r"""^[ \t]*@include\s+['"]([^'"]+)['"][ \t]*$""", re.MULTILINE)
DIRECTIVE_RE = re.compile(
    r"<!--\s*BEGIN:\s*(?P<tag>\w+):(?P<rule>[^>]*?)\s*-->"
    r"(?P<body>.*?)"
    r"<!--\s*END:\s*(?P=tag):[^>]*?-->[ \t]*\n?",
    re.DOTALL,
)
FENCE_OPEN_RE = re.compile(r"^(?P<indent>[ \t]*)(?P<fence>`{3,}|~{3,})(?P<info>[^`]*)$")
INLINE_CODE_RE = re.compile(r"(?<!`)(`+)(?!`)(.+?)(?<!`)\1(?!`)")
HTML_COMMENT_RE = re.compile(r"<!--.*?-->[ \t]*\n?", re.DOTALL)
MDX_COMMENT_RE = re.compile(r"\{/\*.*?\*/\}[ \t]*\n?", re.DOTALL)
IMPORT_RE = re.compile(r"""^(?:import|export)\s[^\n]*?(?:from\s+)?['"][^'"]+['"];?[ \t]*$\n?""", re.MULTILINE)
SELF_CLOSING_RE = re.compile(r"<(?P<name>[A-Z][A-Za-z0-9]*(?:\.[A-Za-z0-9]+)?)(?P<attrs>(?:\s[^<>]*?)?)\s*/>")
PAIR_RE = re.compile(
    r"<(?P<name>[A-Z][A-Za-z0-9]*(?:\.[A-Za-z0-9]+)?)(?P<attrs>(?:\s[^<>]*?)?)\s*>"
    r"(?P<body>(?:(?!<[A-Z][A-Za-z0-9]*(?:\.[A-Za-z0-9]+)?[\s>]).)*?)"
    r"</(?P=name)\s*>",
    re.DOTALL,
)
ATTR_RE = re.compile(r"""(?P<key>[A-Za-z_][\w-]*)(?:\s*=\s*(?:"(?P<dq>[^"]*)"|'(?P<sq>[^']*)'|\{(?P<expr>[^}]*)\}))?""")
HEADING_RE = re.compile(r"^(?P<hashes>#{1,6})[ \t]+(?P<text>.+?)[ \t]*#*[ \t]*$", re.MULTILINE)
CUSTOM_ANCHOR_RE = re.compile(r"\s*\(\(#(?P<ids>[^)]+)\)\)\s*$")
PLACEHOLDER_RE = re.compile(r"<([A-Z][A-Z0-9_\-]*)>")
STRAY_TAG_RE = re.compile(r"<(?P<close>/?)(?P<name>[A-Za-z][\w.:-]*)(?P<rest>[^<>]*)>")

CALLOUTS = {
    "Note": "note",
    "Tip": "tip",
    "Warning": "warning",
    "Caution": "caution",
    "Important": "important",
    "Highlight": "info",
}
# Wrapper components whose children we keep as-is.
UNWRAP = {"Tabs", "CodeTabs", "CodeBlockConfig", "ImageConfig", "Selector", "Expression"}
# HTML tags Obsidian renders; anything else that looks like a tag is escaped.
HTML_TAGS = {
    "a", "abbr", "b", "blockquote", "br", "caption", "code", "col", "colgroup", "dd", "del",
    "details", "div", "dl", "dt", "em", "figcaption", "figure", "h1", "h2", "h3", "h4", "h5",
    "h6", "hr", "i", "iframe", "img", "ins", "kbd", "li", "mark", "ol", "p", "picture", "pre",
    "q", "s", "small", "source", "span", "strong", "sub", "summary", "sup", "table", "tbody",
    "td", "tfoot", "th", "thead", "tr", "u", "ul", "video", "svg", "path", "g", "center",
}


@dataclass
class PageContext:
    """Everything the converter needs to know about where a page came from."""

    source_id: str
    product: str
    version: str | None
    partials_dir: Path
    global_partials_dir: Path
    content_root: Path  # upstream content/<id>/<version>/<content_dir>
    upstream_content_dir: Path  # upstream content/
    # content-exclusion directive tag -> the source id it belongs to (adapter option ``directive_tags``)
    directive_tags: dict[str, str] = field(default_factory=dict)


@dataclass
class Doc:
    frontmatter: dict
    body: str
    code: list[str] = field(default_factory=list)
    headings: dict[str, str] = field(default_factory=dict)  # slug -> heading text
    title: str = ""
    editions: list[str] = field(default_factory=list)  # editions whose badge the page carries
    warnings: list[str] = field(default_factory=list)

    def render(self, body: str | None = None) -> str:
        return restore_code(self.body if body is None else body, self.code)


# --------------------------------------------------------------------------
# Frontmatter
# --------------------------------------------------------------------------
def split_frontmatter(text: str) -> tuple[dict, str]:
    m = FRONTMATTER_RE.match(text)
    if not m:
        return {}, text
    raw = m.group(1)
    try:
        data = yaml.safe_load(raw) or {}
        if not isinstance(data, dict):
            data = {}
    except yaml.YAMLError:
        data = {}
        for line in raw.splitlines():
            if ":" in line and not line.startswith((" ", "#")):
                k, v = line.split(":", 1)
                data[k.strip()] = v.strip().strip("'\"")
    return data, text[m.end():]


# --------------------------------------------------------------------------
# Partials and directives
# --------------------------------------------------------------------------
def include_partials(text: str, ctx: PageContext, depth: int = 0, warnings: list[str] | None = None) -> str:
    warnings = warnings if warnings is not None else []
    if depth > 10:
        warnings.append("partial nesting too deep")
        return text

    def repl(m: re.Match) -> str:
        raw = m.group(1).strip()
        path = _resolve_partial(raw, ctx)
        if path is None or not path.is_file():
            warnings.append(f"missing partial {raw}")
            return f"> [!missing] Upstream partial not found: `{raw}`"
        _, body = split_frontmatter(path.read_text(encoding="utf-8"))
        return include_partials(body.strip("\n"), ctx, depth + 1, warnings)

    return INCLUDE_RE.sub(repl, text)


def _resolve_partial(raw: str, ctx: PageContext) -> Path | None:
    for prefix in ("{{global}}/", "@global/"):
        if raw.startswith(prefix):
            return ctx.global_partials_dir / raw[len(prefix):]
    if raw.startswith("@"):
        # Alias of another content folder, e.g. "@other-source/partials/x.mdx"
        alias, _, rest = raw[1:].partition("/")
        candidate = ctx.upstream_content_dir / alias / rest
        return candidate if candidate.exists() else None
    return Path(os.path.normpath(ctx.partials_dir / raw.lstrip("/")))


_VERSION_RULE_RE = re.compile(r"^(>=|<=|>|<|=)\s*(v?[\w.]+)")


def apply_directives(text: str, ctx: PageContext) -> str:
    """Keep or drop ``<!-- BEGIN: Tag:rule -->`` blocks for this source.

    A block is kept only when ``ctx.directive_tags`` maps its tag to this source
    and its rule (``only`` or a version comparison) holds.
    """

    def keep(tag: str, rule: str) -> bool:
        target = ctx.directive_tags.get(tag)
        if target != ctx.source_id:
            return False
        rule = rule.strip()
        if rule.startswith("only"):
            return True
        m = _VERSION_RULE_RE.match(rule)
        if not m or not ctx.version:
            return False
        op, ver = m.groups()
        a, b = version_key(ctx.version), version_key(ver)
        return {
            ">=": a >= b, "<=": a <= b, ">": a > b, "<": a < b, "=": a == b,
        }[op]

    prev = None
    while prev != text:
        prev = text
        text = DIRECTIVE_RE.sub(
            lambda m: m.group("body") if keep(m.group("tag"), m.group("rule")) else "",
            text,
        )
    return text


# --------------------------------------------------------------------------
# Code protection
# --------------------------------------------------------------------------
def protect_code(text: str, store: list[str]) -> str:
    out: list[str] = []
    lines = text.split("\n")
    i = 0
    while i < len(lines):
        line = lines[i]
        m = FENCE_OPEN_RE.match(line)
        if m:
            fence = m.group("fence")
            indent = m.group("indent")
            block = [line.removeprefix(indent)]
            j = i + 1
            closed = False
            while j < len(lines):
                cand = lines[j]
                stripped = cand.strip()
                block.append(cand[len(indent):] if cand.startswith(indent) else cand.lstrip())
                if stripped.startswith(fence[0] * len(fence)) and set(stripped) == {fence[0]}:
                    closed = True
                    break
                j += 1
            if not closed:
                block.append(fence)
            store.append("\n".join(block))
            out.append(indent + TOKEN.format(kind="CB", n=len(store) - 1))
            i = j + 1
            continue
        out.append(line)
        i += 1
    text = "\n".join(out)

    def inline(m: re.Match) -> str:
        store.append(m.group(0))
        return TOKEN.format(kind="IC", n=len(store) - 1)

    return INLINE_CODE_RE.sub(inline, text)


def restore_code(text: str, store: list[str]) -> str:
    def block_line(line: str) -> str:
        m = re.match("^(.*?)\u0000CB(\\d+)\u0000[ \t]*$", line)
        if not m:
            return line
        lead = m.group(1)  # indentation and/or "> " callout markers
        code = store[int(m.group(2))].split("\n")
        return "\n".join((lead + c) if c else lead.rstrip() for c in code)

    text = "\n".join(block_line(line) for line in text.split("\n"))
    for _ in range(3):
        if "\u0000" not in text:
            break
        text = TOKEN_RE.sub(lambda m: store[int(m.group(2))], text)
    return text


# --------------------------------------------------------------------------
# Components
# --------------------------------------------------------------------------
def parse_attrs(attrs: str) -> dict[str, str]:
    out = {}
    for m in ATTR_RE.finditer(attrs or ""):
        val = m.group("dq") or m.group("sq") or m.group("expr")
        out[m.group("key")] = val if val is not None else "true"
    return out


def _dedent_block(body: str) -> list[str]:
    lines = body.strip("\n").split("\n")
    # drop leading/trailing blank lines
    while lines and not lines[0].strip():
        lines.pop(0)
    while lines and not lines[-1].strip():
        lines.pop()
    indents = [len(line) - len(line.lstrip()) for line in lines if line.strip()]
    cut = min(indents) if indents else 0
    return [line[cut:] if len(line) >= cut else line.lstrip() for line in lines]


def callout(kind: str, title: str, body: str, fold: str = "") -> str:
    head = f"> [!{kind}]{fold}" + (f" {title.strip()}" if title and title.strip() else "")
    lines = [head]
    body = re.sub(r"\n[ \t]*(?:\n[ \t]*)+\n", "\n\n", body)
    for line in _dedent_block(body):
        lines.append("> " + line if line.strip() else ">")
    return "\n\n" + "\n".join(lines) + "\n\n"


@dataclass
class Badge:
    """A component that marks a page as needing one edition (adapter option ``badges``).

    Inline (``<X inline />``) it becomes `` (<label>)`` after the text; otherwise an
    info callout titled ``label`` with the component's body, or ``text`` if it has none.
    In a source that lists both ``edition`` and ``shared_with``, only pages that use
    the badge keep ``edition``.
    """

    edition: str
    label: str
    text: str = ""
    shared_with: str = ""


def load_badges(raw: dict | None) -> dict[str, Badge]:
    """``badges: {Component: {edition, label, text, shared_with}}`` from the adapter options."""
    out = {}
    for name, b in (raw or {}).items():
        edition = str(b["edition"])
        out[name] = Badge(edition=edition, label=str(b.get("label") or edition), text=str(b.get("text") or ""),
                          shared_with=str(b.get("shared_with") or ""))
    return out


class ComponentConverter:
    def __init__(self, product_title: str, badges: dict[str, Badge] | None = None):
        self.product_title = product_title
        self.badges = badges or {}
        self.editions: set[str] = set()  # editions whose badge the page carries

    def _badge(self, badge: Badge, attrs: dict, body: str = "") -> str:
        self.editions.add(badge.edition)
        if "inline" in attrs:
            return f" ({badge.label})"
        return callout("info", badge.label, body or badge.text)

    def self_closing(self, m: re.Match) -> str:
        name, attrs = m.group("name"), parse_attrs(m.group("attrs"))
        if name in self.badges:
            return self._badge(self.badges[name], attrs)
        return ""

    def pair(self, m: re.Match) -> str:
        name, attrs, body = m.group("name"), parse_attrs(m.group("attrs")), m.group("body")
        if name in CALLOUTS:
            return callout(CALLOUTS[name], attrs.get("title", ""), body)
        if name in self.badges:
            return self._badge(self.badges[name], attrs, body)
        if name == "Tab":
            title = attrs.get("heading") or attrs.get("title") or attrs.get("label") or "Tab"
            return callout("example", title, body)
        if name in UNWRAP:
            return "\n" + body + "\n"
        # Unknown component: keep the content, drop the wrapper.
        return "\n" + body + "\n"

    def run(self, text: str) -> str:
        # ALL-CAPS placeholders in prose (<NAME>, <EOF>) are not components.
        text = PLACEHOLDER_RE.sub(lambda m: "&lt;" + m.group(1) + "&gt;", text)
        text = SELF_CLOSING_RE.sub(self.self_closing, text)
        for _ in range(50):
            new = PAIR_RE.sub(self.pair, text)
            if new == text:
                break
            text = new
        # Unpaired leftovers (malformed upstream MDX): drop the tags only.
        text = re.sub(r"</?[A-Z][A-Za-z0-9]*(?:\.[A-Za-z0-9]+)?(?:\s[^<>]*)?>", "", text)
        for badge in self.badges.values():
            label = re.escape(f"({badge.label})")
            text = re.sub(r"[ \t]+" + label, lambda _m, b=badge: f" ({b.label})", text)
        return text


def escape_stray_tags(text: str) -> str:
    def repl(m: re.Match) -> str:
        whole = m.group(0)
        if m.group("name").lower() in HTML_TAGS or "://" in whole or "@" in whole:
            return whole
        return "&lt;" + m.group(0)[1:-1] + "&gt;"

    return STRAY_TAG_RE.sub(repl, text)


def collapse_blank_lines(text: str) -> str:
    text = re.sub(r"[ \t]+\n", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    # blank lines between consecutive blockquote lines break callouts apart
    return text.strip("\n") + "\n"


# --------------------------------------------------------------------------
# Headings
# --------------------------------------------------------------------------
def slugify(text: str) -> str:
    """GitHub-style heading slug (the anchors most docs sites use)."""
    text = text.strip().lower()
    text = re.sub(r"[^\w\- ]", "", text, flags=re.UNICODE)
    return text.replace(" ", "-")


def clean_heading_text(text: str) -> str:
    text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text)  # links -> text
    text = text.replace("`", "")
    text = re.sub(r"[*_]{1,3}([^*_]+)[*_]{1,3}", r"\1", text)
    return text.strip()


def extract_headings(body: str, code: list[str]) -> tuple[str, dict[str, str]]:
    """Strip ``((#custom-anchor))`` markers and map anchors to heading text."""
    headings: dict[str, str] = {}
    counts: dict[str, int] = {}

    def repl(m: re.Match) -> str:
        text = m.group("text")
        custom = CUSTOM_ANCHOR_RE.search(text)
        ids = []
        if custom:
            ids = [i.strip().lstrip("#") for i in custom.group("ids").split(",") if i.strip()]
            text = text[: custom.start()]
        plain = clean_heading_text(restore_code(text, code))
        slug = slugify(plain)
        n = counts.get(slug, 0)
        counts[slug] = n + 1
        if n:
            slug = f"{slug}-{n}"
        for anchor in [slug, *ids]:
            headings.setdefault(anchor, plain)
        return f"{m.group('hashes')} {text.rstrip()}"

    return HEADING_RE.sub(repl, body), headings


# --------------------------------------------------------------------------
# Entry point
# --------------------------------------------------------------------------
def convert(text: str, ctx: PageContext, product_title: str = "", badges: dict[str, Badge] | None = None) -> Doc:
    fm, body = split_frontmatter(text)
    warnings: list[str] = []
    body = include_partials(body, ctx, warnings=warnings)
    body = apply_directives(body, ctx)
    code: list[str] = []
    body = protect_code(body, code)
    body = HTML_COMMENT_RE.sub("", body)
    body = MDX_COMMENT_RE.sub("", body)
    body = IMPORT_RE.sub("", body)
    comps = ComponentConverter(product_title, badges)
    body = comps.run(body)
    body = escape_stray_tags(body)
    body = collapse_blank_lines(body)
    body, headings = extract_headings(body, code)

    title = str(fm.get("page_title") or "").strip()
    if not title:
        h1 = re.search(r"^#[ \t]+(.+)$", body, re.MULTILINE)
        title = clean_heading_text(restore_code(h1.group(1), code)) if h1 else ""
    return Doc(
        frontmatter=fm,
        body=body,
        code=code,
        headings=headings,
        title=title,
        editions=sorted(comps.editions),
        warnings=warnings,
    )

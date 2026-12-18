"""Convert Snooty-dialect reStructuredText to Obsidian Markdown.

A pragmatic converter, not a full RST parser: it reads indentation-based
blocks (sections, directives, lists, tables, literal blocks) and inline
markup (roles, literals, hyperlinks, substitutions), which covers what the
MongoDB docs use. Anything it does not know is unwrapped to its text and
counted in the build report, never fatal.

Cross-references (``:ref:``, ``:doc:``, ``:term:`` and object roles such as
``:method:``) cannot be resolved until every page is converted, so they are
written as placeholders and resolved by :func:`resolve_refs`.
"""

from __future__ import annotations

import os
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

import yaml

from .rstspec import RstSpec

# ---------------------------------------------------------------------------
# patterns
# ---------------------------------------------------------------------------
ADORN_CHARS = "=-`:'\"~^_*+#<>."
ADORN_RE = re.compile(r"^([=\-`:'\"~^_*+#<>.])\1{2,}\s*$")
DIRECTIVE_RE = re.compile(r"^\.\.\s+([A-Za-z][\w:.+-]*)::(?:\s+(.*?))?\s*$")
TARGET_RE = re.compile(r"^\.\.\s+_(`[^`]+`|[^:]+):(?:\s+(.*))?$")
ANON_TARGET_RE = re.compile(r"^__\s+(\S+)\s*$")
SUBST_DEF_RE = re.compile(r"^\.\.\s+\|([^|]+)\|\s+([\w-]+)::\s*(.*)$")
BULLET_RE = re.compile(r"^([-*+•])(\s+)(\S.*)?$")
ENUM_RE = re.compile(r"^(\(?(?:\d+|#)[.)])(\s+)(\S.*)?$")
FIELD_RE = re.compile(r"^:([^:`][^:]*?):(?:\s+(.*))?$")
OPTION_RE = re.compile(r"^:([\w-]+):(?:\s+(.*))?$")
GRID_SEP_RE = re.compile(r"^\+(?:[-=]+\+)+\s*$")
SIMPLE_SEP_RE = re.compile(r"^=+(?:\s+=+)+\s*$")
CONSTANT_RE = re.compile(r"\{\+([\w.-]+)\+\}")
PLACEHOLDER_RE = re.compile("\x02(ref|doc|term|obj)\x1f([^\x1f]*)\x1f([^\x1f]*)\x1f([^\x03]*)\x03")
INLINE_RE = re.compile(
    r"(?P<lit>``(?P<littext>.+?)``(?!`))"
    r"|(?P<role>:(?P<rname>[A-Za-z][\w:+.-]*):`(?P<rtext>(?:[^`\\]|\\.)+?)`)"
    r"|(?P<ref>`(?P<reftext>(?:[^`\\]|\\.)+?)`(?P<us>__?))"
    r"|(?P<interp>`(?P<itext>(?:[^`\\]|\\.)+?)`)"
    r"|(?P<subst>\|(?P<sname>[^|\s](?:[^|]*[^|\s])?)\|(?P<sus>__?)?)"
)
EXPLICIT_RE = re.compile(r"^(?P<text>.*?)\s*<(?P<target>[^<>]*)>$", re.DOTALL)

CALLOUTS = {
    "note": ("note", ""), "tip": ("tip", ""), "important": ("important", ""), "warning": ("warning", ""),
    "caution": ("warning", "Caution"), "danger": ("danger", ""), "error": ("danger", ""),
    "seealso": ("info", "See also"), "see": ("info", "See also"), "example": ("example", "Example"),
    "hint": ("tip", ""), "attention": ("warning", "Attention"), "optional": ("note", "Optional"),
    "info": ("info", ""), "admonition": ("note", ""), "topic": ("abstract", ""), "sidebar": ("abstract", ""),
    "banner": ("info", ""), "deprecated": ("warning", "Deprecated"), "versionadded": ("info", "New in version"),
    "versionchanged": ("info", "Changed in version"), "versionremoved": ("warning", "Removed in version"),
    "warning-box": ("warning", ""), "important-box": ("important", ""), "alert": ("warning", ""),
}
TRANSPARENT = {
    "only", "container", "cssclass", "class", "hlist", "centered", "cta", "blockquote", "introduction",
    "composable-tutorial", "wayfinding", "wayfinding-description", "card-group", "chapters", "chapter",
    "landing:introduction", "procedure-intro", "content-block", "standalone-header", "time", "instruqt",
    "entry", "carousel", "introduction-row", "list-content", "collapsible-content", "openapi-changelog",
    "tabs-pillstrip-content", "release_specification", "default-text", "dismissible-skills-card-content",
    "cta-banner", "multi-column", "column", "community-driver",
}
DROP = {
    "contents", "default-domain", "toctree", "raw", "tabs-selector", "tabs-pillstrip", "kicker", "index",
    "dismissible-skills-card", "atf-image", "youtube-video-embed", "highlight", "role", "sectionauthor",
    "ia", "cond", "landing:card", "hero", "experience", "progress-bar", "sharedinclude-ignore", "openapi",
    "versionadded-inline", "audience", "include-prefix", "deprecated-inline", "deprecated-version-selector",
}


@dataclass
class Project:
    """What the converter needs to know about the project a page belongs to."""

    id: str  # upstream folder name, e.g. "node"
    name: str  # snooty.toml name, e.g. "node"
    source_dir: Path
    constants: dict[str, str] = field(default_factory=dict)
    substitutions: dict[str, str] = field(default_factory=dict)  # raw RST
    image_url: Callable[[Path], str] | None = None  # file on disk -> URL
    # whether an upstream file exists even when it is not checked out (images are not downloaded)
    in_upstream: Callable[[Path], bool] | None = None
    sharedinclude: Callable[[str], str | None] | None = None  # path -> RST text
    extra_roots: list[Path] = field(default_factory=list)  # folders laid out like source_dir (fetched examples)


@dataclass
class Converted:
    title: str
    body: str
    description: str = ""
    headings: dict[str, str] = field(default_factory=dict)  # anchor -> heading text
    labels: dict[str, tuple[str, str]] = field(default_factory=dict)  # label -> (anchor, title)
    objects: dict[tuple[str, str], tuple[str, str]] = field(default_factory=dict)  # (type, name) -> (anchor, text)
    terms: dict[str, tuple[str, str]] = field(default_factory=dict)  # term -> (anchor, text)
    toctree: list[tuple[str, str]] = field(default_factory=list)  # (title, doc path)
    meta: dict = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)


class Ctx:
    def __init__(self, project: Project, spec: RstSpec, page_doc: str, file: Path):
        self.project = project
        self.spec = spec
        self.page_doc = page_doc  # "/connect/mongoclient" (no extension)
        self.files = [file]
        self.out = Converted(title="", body="")
        self.styles: list[tuple[str, bool]] = []
        self.level = 0  # current section level (1 = title)
        self.current_anchor = ""  # anchor of the current section ('' = page)
        self.substitutions: dict[str, str] = {}
        self.targets: dict[str, str] = {}  # named hyperlink targets
        self.anon_targets: list[str] = []
        self.steps: list[int] = []
        self.program = ""
        self.replacements: list[dict[str, str]] = []
        self.include_depth = 0
        self.unknown: dict[str, int] = {}

    @property
    def file(self) -> Path:
        return self.files[-1]

    def warn(self, msg: str) -> None:
        self.out.warnings.append(msg)


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------
def indent_of(line: str) -> int:
    return len(line) - len(line.lstrip(" "))


def dedent(lines: list[str]) -> list[str]:
    widths = [indent_of(line) for line in lines if line.strip()]
    if not widths:
        return []
    cut = min(widths)
    return [line[cut:] if line.strip() else "" for line in lines]


def trim(lines: list[str]) -> list[str]:
    start, end = 0, len(lines)
    while start < end and not lines[start].strip():
        start += 1
    while end > start and not lines[end - 1].strip():
        end -= 1
    return lines[start:end]


def take_indented(lines: list[str], start: int, min_indent: int = 1) -> tuple[list[str], int]:
    """Lines from ``start`` that are blank or indented at least ``min_indent``."""
    i = start
    while i < len(lines) and (not lines[i].strip() or indent_of(lines[i]) >= min_indent):
        i += 1
    return trim(lines[start:i]), i


def slugify(text: str) -> str:
    text = re.sub(r"[^\w\s.$-]", "", text.lower())
    return re.sub(r"[\s.]+", "-", text).strip("-")


def anchor_id(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.$-]+", "-", text).strip("-").lower()


def substitute_constants(text: str, constants: dict[str, str]) -> str:
    for _ in range(5):
        new = CONSTANT_RE.sub(lambda m: constants.get(m.group(1), m.group(0)), text)
        if new == text:
            break
        text = new
    return text


def placeholder(kind: str, scope: str, target: str, text: str = "") -> str:
    clean = lambda s: s.replace("\x1f", " ").replace("\x03", " ")
    return f"\x02{kind}\x1f{clean(scope)}\x1f{clean(target)}\x1f{clean(text)}\x03"


def escape_text(text: str) -> str:
    """Escape characters Markdown or Obsidian would treat as markup."""
    text = re.sub(r"\\(.)", lambda m: "\x00" + m.group(1), text)  # RST escapes
    text = text.replace("<", "\\<").replace("[[", "\\[\\[").replace("==", "\\==")
    text = re.sub(r"(?<![\w\\])\$(?=\S)", r"\\$", text)  # Obsidian maths
    return text.replace("\x00", "\\")


def code_span(text: str) -> str:
    if "`" not in text:
        return f"`{text}`"
    return f"`` {text} ``"


def norm_object(name: str, ot) -> str:
    name = name.strip()
    if ot is not None and ot.callable:
        name = re.sub(r"\(.*$", "", name, flags=re.DOTALL).strip() + "()"
    if ot is not None and ot.prefix and not name.startswith(ot.prefix + "."):
        name = f"{ot.prefix}.{name}"
    return name


def object_display(name: str, ot) -> str:
    if ot is not None and ot.prefix and name.startswith(ot.prefix + "."):
        return name[len(ot.prefix) + 1:]
    return name


# ---------------------------------------------------------------------------
# inline markup
# ---------------------------------------------------------------------------
def inline(text: str, ctx: Ctx, plain: bool = False) -> str:
    """Render RST inline markup as Markdown (or plain text for headings)."""
    out: list[str] = []
    pos = 0
    for m in INLINE_RE.finditer(text):
        out.append(_plain_text(text[pos:m.start()], plain))
        pos = m.end()
        if m.group("lit") is not None:
            lit = m.group("littext")
            out.append(lit if plain else code_span(lit))
        elif m.group("role") is not None:
            out.append(_role(m.group("rname"), m.group("rtext"), ctx, plain))
        elif m.group("ref") is not None:
            out.append(_hyperlink(m.group("reftext"), m.group("us"), ctx, plain))
        elif m.group("interp") is not None:
            t = m.group("itext")
            out.append(t if plain else f"*{t}*")
        else:
            out.append(_substitution(m, ctx, plain))
    out.append(_plain_text(text[pos:], plain))
    return "".join(out)


def _plain_text(text: str, plain: bool) -> str:
    if plain:
        text = re.sub(r"\\(.)", r"\1", text)
        return re.sub(r"\*\*?([^*]+)\*\*?", r"\1", text)
    return escape_text(text)


def _split_explicit(content: str) -> tuple[str, str]:
    content = re.sub(r"\s+", " ", content.replace("\\<", "<")).strip()
    m = EXPLICIT_RE.match(content)
    if m and m.group("text"):
        return m.group("text").strip(), m.group("target").strip()
    if m:
        return "", m.group("target").strip()
    return "", content


def _link(text: str, url: str, plain: bool) -> str:
    if plain:
        return text
    text = text.replace("[", "(").replace("]", ")")
    return f"[{text}]({url.replace(' ', '%20').replace(')', '%29')})"


def _role(name: str, content: str, ctx: Ctx, plain: bool) -> str:
    text, target = _split_explicit(content)
    no_link = target.startswith("!")
    short = target.startswith("~")
    target = target.lstrip("!~")
    base = name.split(":")[-1]
    if base in ("ref",):
        if plain or no_link:
            return text or target
        return placeholder("ref", "", target.lower(), text)
    if base == "doc":
        doc = resolve_doc_path(target, ctx.page_doc)
        if plain or no_link:
            return text or doc.rsplit("/", 1)[-1]
        return placeholder("doc", ctx.project.id, doc, text)
    if base == "term":
        if plain or no_link:
            return text or target
        return placeholder("term", "", re.sub(r"\s+", " ", target).lower(), text)
    ot = ctx.spec.object_type(name)
    if ot is not None and base not in ctx.spec.links:
        key = norm_object(target, ot)
        if base == "option" and " " in target.strip():
            prog, opt = target.strip().split(" ", 1)
            key = f"{prog} {opt}"
        display = text or object_display(key, ot)
        if short:
            display = display.rsplit(".", 1)[-1] if not display.endswith("()") else \
                display[:-2].rsplit(".", 1)[-1] + "()"
        if plain or no_link:
            return display
        return placeholder("obj", ot.name, key, display)
    if base in ctx.spec.links or name in ctx.spec.links:
        tmpl, slash = ctx.spec.links.get(name) or ctx.spec.links[base]
        url_target = target or ("/" if slash else "")
        if slash and url_target.startswith("/") and "#" not in url_target and not url_target.endswith("/") \
                and "." not in url_target.rsplit("/", 1)[-1]:
            url_target += "/"
        url = tmpl.replace("%s", url_target) if "%s" in tmpl else tmpl + url_target
        return _link(text or target, url, plain)
    if base in ("guilabel", "menuselection"):
        label = (text or target).replace("-->", "→")
        return label if plain else f"**{label}**"
    if base == "kbd":
        return target if plain else f"<kbd>{target}</kbd>"
    if base in ("file", "command", "samp", "program", "envvar", "abbr", "dfn", "rfc", "pep"):
        shown = re.sub(r"\s*\(.*\)$", "", text or target) if base == "abbr" else (text or target)
        return shown if plain or base in ("abbr", "dfn") else code_span(shown)
    if base in ("sub", "subscript"):
        return target if plain else f"<sub>{target}</sub>"
    if base in ("sup", "superscript"):
        return target if plain else f"<sup>{target}</sup>"
    if base in ("emphasis", "title-reference", "red", "gold", "highlight", "highlight-red", "highlight-blue",
                "highlight-green", "highlight-yellow"):
        return target if plain else f"*{target}*"
    if base in ("strong", "bold"):
        return target if plain else f"**{target}**"
    if base in ("literal", "code", "monospace"):
        return target if plain else code_span(target)
    if base.startswith("icon") or base in ("raw-html", "math"):
        return ""
    ctx.unknown[f"role:{name}"] = ctx.unknown.get(f"role:{name}", 0) + 1
    return text or target


def _hyperlink(content: str, underscores: str, ctx: Ctx, plain: bool) -> str:
    text, target = _split_explicit(content)
    if target and (text or re.match(r"^[a-z]+:|^/|^#|\.", target)) and "<" in content:
        if target.endswith("_") and not re.match(r"^[a-z]+:", target):
            url = ctx.targets.get(target[:-1].lower(), "")
            return _link(text or target, url, plain) if url else (text or target)
        if underscores == "_" and text:
            ctx.targets.setdefault(text.lower(), target)
        if target.startswith("/") and not target.startswith("//"):
            return _link(text or target, target, plain)
        return _link(text or target, target, plain)
    name = content.strip()
    url = ctx.targets.get(name.lower())
    if url is None and underscores == "__" and ctx.anon_targets:
        url = ctx.anon_targets.pop(0)
    return _link(name, url, plain) if url else (name if plain else escape_text(name))


def _substitution(m: re.Match, ctx: Ctx, plain: bool) -> str:
    name = m.group("sname")
    for scope in (*reversed(ctx.replacements), ctx.substitutions, ctx.project.substitutions):
        if name in scope:
            val = scope[name]
            rendered = inline(val, ctx, plain) if "|" + name + "|" not in val else val
            if m.group("sus") and not plain:
                url = ctx.targets.get(name.lower())
                if url:
                    return _link(rendered, url, plain)
            return rendered
    return m.group(0) if plain else escape_text(m.group(0))


def resolve_doc_path(target: str, page_doc: str) -> str:
    target = target.split("#")[0].strip()
    for ext in (".txt", ".rst"):
        target = target.removesuffix(ext)
    if target.startswith("/"):
        path = PurePosixPath(target)
    else:
        path = PurePosixPath(page_doc).parent / target
    parts: list[str] = []
    for part in path.parts:
        if part in ("/", "."):
            continue
        if part == "..":
            if parts:
                parts.pop()
            continue
        parts.append(part)
    return "/" + "/".join(parts)


# ---------------------------------------------------------------------------
# blocks
# ---------------------------------------------------------------------------
def render(lines: list[str], ctx: Ctx) -> list[str]:
    """Render a block of RST lines (already dedented) to Markdown lines."""
    out: list[str] = []
    i, n = 0, len(lines)

    def blank():
        if out and out[-1] != "":
            out.append("")

    while i < n:
        line = lines[i]
        if not line.strip():
            i += 1
            continue
        if indent_of(line) > 0:  # block quote: render as plain content
            block, i = take_indented(lines, i, 1)
            blank()
            out += render(dedent(block), ctx)
            blank()
            continue
        stripped = line.rstrip()

        # explicit markup: directives, targets, substitution definitions, comments
        if stripped == ".." or stripped.startswith(".. "):
            i = _explicit(lines, i, ctx, out, blank)
            continue
        if ANON_TARGET_RE.match(stripped):
            ctx.anon_targets.append(ANON_TARGET_RE.match(stripped).group(1))
            i += 1
            continue

        # sections
        if i + 2 < n and ADORN_RE.match(stripped) and lines[i + 1].strip() and ADORN_RE.match(lines[i + 2]) \
                and lines[i + 2].strip()[0] == stripped[0]:
            blank()
            out += _heading(lines[i + 1].strip(), (stripped[0], True), ctx)
            blank()
            i += 3
            continue
        if i + 1 < n and ADORN_RE.match(lines[i + 1].rstrip()) and not ADORN_RE.match(stripped) \
                and len(lines[i + 1].strip()) >= min(len(stripped.strip()), 3) and indent_of(lines[i + 1]) == 0:
            blank()
            out += _heading(stripped.strip(), (lines[i + 1].strip()[0], False), ctx)
            blank()
            i += 2
            continue
        if ADORN_RE.match(stripped) and len(stripped) >= 4:  # transition
            blank()
            out.append("---")
            blank()
            i += 1
            continue

        # tables
        if GRID_SEP_RE.match(stripped):
            j = i
            while j < n and lines[j].strip() and lines[j].lstrip()[:1] in "+|":
                j += 1
            blank()
            out += _grid_table(lines[i:j], ctx)
            blank()
            i = j
            continue
        if SIMPLE_SEP_RE.match(stripped):
            j = i + 1
            seps = 1
            while j < n:
                if SIMPLE_SEP_RE.match(lines[j].rstrip()):
                    seps += 1
                    j += 1
                    if seps >= 3 or (j < n and not lines[j].strip()):
                        break
                    continue
                if not lines[j].strip() and seps >= 2 and (j + 1 >= n or not lines[j + 1].strip()):
                    break
                j += 1
            blank()
            out += _simple_table(lines[i:j], ctx)
            blank()
            i = j
            continue

        # lists
        m = BULLET_RE.match(stripped) or ENUM_RE.match(stripped)
        if m:
            blank()
            i = _list(lines, i, ctx, out)
            blank()
            continue
        if FIELD_RE.match(stripped):
            blank()
            while i < n and FIELD_RE.match(lines[i].rstrip()):
                fm = FIELD_RE.match(lines[i].rstrip())
                body, j = take_indented(lines, i + 1, 1)
                text = " ".join([fm.group(2) or "", *(b.strip() for b in body)]).strip()
                name = fm.group(1)
                if name not in ("orphan", "noprevnext", "nofollow", "template", "tocdepth", "nosearch"):
                    out.append(f"- **{inline(name, ctx)}**: {inline(text, ctx)}".rstrip(": "))
                i = j
            blank()
            continue
        if stripped.startswith("| ") or stripped == "|":
            blank()
            while i < n and (lines[i].startswith("| ") or lines[i].rstrip() == "|"):
                out.append(inline(lines[i][2:], ctx) + "  ")
                i += 1
            blank()
            continue
        if stripped.startswith(">>>"):
            j = i
            while j < n and lines[j].strip():
                j += 1
            blank()
            out += ["```python", *lines[i:j], "```"]
            blank()
            i = j
            continue

        # definition list item: a line followed by an indented block
        if i + 1 < n and lines[i + 1].strip() and indent_of(lines[i + 1]) > 0:
            body, j = take_indented(lines, i + 1, 1)
            term, _, classifier = stripped.partition(" : ")
            blank()
            out.append(f"**{inline(term, ctx)}**" + (f" *({inline(classifier, ctx)})*" if classifier else ""))
            out += render(dedent(body), ctx)
            blank()
            i = j
            continue

        # paragraph
        j = i
        para: list[str] = []
        while j < n and lines[j].strip() and indent_of(lines[j]) == 0:
            if j > i and (lines[j].startswith(".. ") or (j + 1 < n and ADORN_RE.match(lines[j + 1].rstrip()))):
                break
            para.append(lines[j].strip())
            j += 1
        if not para:  # should not happen; avoid an endless loop
            para, j = [stripped.strip()], i + 1
        text = " ".join(para)
        literal = text.endswith("::")
        if literal:
            text = text[:-2] + ("" if text[:-2].endswith(" ") or not text[:-2] else ":")
        if text.strip():
            blank()
            out.append(inline(text.strip(), ctx))
        i = j
        if literal:
            k = i
            while k < n and not lines[k].strip():
                k += 1
            if k < n and indent_of(lines[k]) > 0:
                block, i = take_indented(lines, k, 1)
                blank()
                out += ["```", *dedent(block), "```"]
        blank()
    while out and out[-1] == "":
        out.pop()
    return out


def _heading(text: str, style: tuple[str, bool], ctx: Ctx) -> list[str]:
    if style not in ctx.styles:
        ctx.styles.append(style)
    level = ctx.styles.index(style) + 1
    ctx.level = level
    plain = re.sub(r"\s+", " ", inline(text, ctx, plain=True)).strip()
    if not ctx.out.title:
        ctx.out.title = plain
        ctx.current_anchor = ""
        for label in ctx.__dict__.pop("pending_labels", []):
            ctx.out.labels[label] = ("", plain)
        return [f"# {plain}"]
    anchor = slugify(plain) or anchor_id(plain)
    ctx.out.headings.setdefault(anchor, plain)
    ctx.current_anchor = anchor
    for label in ctx.__dict__.pop("pending_labels", []):
        ctx.out.headings.setdefault(label, plain)
        ctx.out.labels[label] = (label, plain)
    return [f"{'#' * min(level, 6)} {plain}"]


def _section_title(ctx: Ctx) -> str:
    return ctx.out.headings.get(ctx.current_anchor, ctx.out.title) if ctx.current_anchor else ctx.out.title


def _next_is_heading(lines: list[str], i: int) -> bool:
    n = len(lines)
    while i < n and (not lines[i].strip() or TARGET_RE.match(lines[i].rstrip())):
        i += 1
    if i >= n:
        return False
    s = lines[i].rstrip()
    if indent_of(s) > 0:
        return False
    if i + 2 < n and ADORN_RE.match(s) and lines[i + 1].strip() and ADORN_RE.match(lines[i + 2].rstrip()):
        return True
    return i + 1 < n and bool(ADORN_RE.match(lines[i + 1].rstrip())) and not ADORN_RE.match(s)


def _explicit(lines: list[str], i: int, ctx: Ctx, out: list[str], blank) -> int:
    line = lines[i].rstrip()
    m = TARGET_RE.match(line)
    if m:
        name = m.group(1).strip("`")
        url = (m.group(2) or "").strip()
        body, j = take_indented(lines, i + 1, 1)
        if url or body:
            url = (url + "".join(b.strip() for b in body)).strip()
            ctx.targets[name.lower()] = url
            return j
        label = name.lower()
        if _next_is_heading(lines, i + 1):
            ctx.__dict__.setdefault("pending_labels", []).append(label)
        else:
            ctx.out.labels.setdefault(label, (ctx.current_anchor, _section_title(ctx)))
        return i + 1
    m = SUBST_DEF_RE.match(line)
    if m:
        name, kind, arg = m.groups()
        body, j = take_indented(lines, i + 1, 1)
        if kind == "replace":
            ctx.substitutions[name] = " ".join([arg, *(b.strip() for b in body)]).strip()
        elif kind == "image":
            ctx.substitutions[name] = ""
        elif kind == "unicode":
            ctx.substitutions[name] = _unicode(arg)
        return j
    m = DIRECTIVE_RE.match(line)
    if not m:  # comment
        _body, j = take_indented(lines, i + 1, 1)
        return j
    name, arg = m.group(1), (m.group(2) or "")
    block, j = take_indented(lines, i + 1, 1)
    block = dedent(block)
    options: dict[str, str] = {}
    k = 0
    # options (and, for object directives, argument lines) must follow the
    # directive line directly; after a blank line everything is content
    immediate = i + 1 < len(lines) and bool(lines[i + 1].strip())
    may_continue = bool(arg) and ctx.spec.object_type(name) is not None
    while immediate and k < len(block) and block[k].strip():
        om = OPTION_RE.match(block[k])
        if om:
            val = om.group(2) or ""
            k += 1
            while k < len(block) and block[k].strip() and indent_of(block[k]) > 0 and not OPTION_RE.match(block[k]):
                val += " " + block[k].strip()
                k += 1
            options[om.group(1)] = val.strip()
        elif not options and may_continue and not block[k].startswith(".."):
            arg += " " + block[k].strip()
            k += 1
        else:
            break
    content = trim(block[k:])
    blank()
    out += directive(name, arg.strip(), options, content, ctx)
    blank()
    return j


def _unicode(arg: str) -> str:
    chars = []
    for part in arg.split():
        try:
            chars.append(chr(int(part.lstrip("Uu+x0").removeprefix("x") or "0", 16)) if re.match(
                r"^(0x|U\+|u|\\u)?[0-9A-Fa-f]+$", part) else part)
        except ValueError:
            chars.append(part)
    return "".join(chars)


def _list(lines: list[str], i: int, ctx: Ctx, out: list[str]) -> int:
    n = len(lines)
    first = BULLET_RE.match(lines[i].rstrip()) or ENUM_RE.match(lines[i].rstrip())
    ordered = first.re is ENUM_RE
    while i < n:
        line = lines[i].rstrip()
        if not line.strip():
            k = i
            while k < n and not lines[k].strip():
                k += 1
            if k < n and indent_of(lines[k]) == 0 and ((BULLET_RE.match(lines[k].rstrip()) and not ordered)
                                                        or (ENUM_RE.match(lines[k].rstrip()) and ordered)):
                i = k
                continue
            break
        m = (ENUM_RE if ordered else BULLET_RE).match(line)
        if not m or indent_of(line) != 0:
            break
        width = len(m.group(1)) + len(m.group(2))
        _body, j = take_indented(lines, i + 1, width if m.group(3) else 1)
        body = lines[i + 1:j]
        while body and not body[-1].strip():
            body.pop()
        item = ([" " * width + (m.group(3) or "")] if m.group(3) else []) + body
        rendered = render(dedent(item), ctx) or [""]
        marker = "1." if ordered else "-"
        pad = " " * (len(marker) + 1)
        out.append(f"{marker} {rendered[0]}".rstrip())
        out += [(pad + x) if x else "" for x in rendered[1:]]
        i = j
    return i


# ---------------------------------------------------------------------------
# tables
# ---------------------------------------------------------------------------
def _cell(text_lines: list[str], ctx: Ctx) -> list[str]:
    return render(dedent(trim(text_lines)), ctx)


def _md_table(header: list[list[str]] | None, rows: list[list[list[str]]], ctx: Ctx) -> list[str]:
    """Markdown table when every cell is simple enough, else one block per row."""
    def flat(cell: list[str]) -> str | None:
        if any(x.lstrip().startswith(("```", "> ", "|", "#")) for x in cell):
            return None
        parts, buf = [], []
        for x in cell + [""]:
            if not x.strip():
                if buf:
                    parts.append(" ".join(buf))
                buf = []
                continue
            s = x.strip()
            if re.match(r"^(-|1\.)\s", s):
                if buf:
                    parts.append(" ".join(buf))
                buf = ["• " + re.sub(r"^(-|1\.)\s+", "", s)]
                parts.append(buf.pop())
                continue
            buf.append(s)
        return "<br>".join(parts).replace("|", "\\|")

    ncols = max([len(r) for r in rows] + [len(header or [])] or [1])
    flat_rows = [[flat(c) for c in r] for r in rows]
    flat_head = [flat(c) for c in header] if header else None
    if all(c is not None for r in flat_rows for c in r) and (flat_head is None or all(c is not None for c in flat_head)):
        head = [*(flat_head or [""] * ncols), *[""] * (ncols - len(flat_head or [""] * ncols))]
        out = ["| " + " | ".join(h or " " for h in head) + " |", "|" + " --- |" * ncols]
        for r in flat_rows:
            r = r + [""] * (ncols - len(r))
            out.append("| " + " | ".join(c or " " for c in r) + " |")
        return out
    # record layout
    names = [(flat(c) or "").replace("<br>", " ") for c in header] if header else []
    out: list[str] = []
    for r in rows:
        first = (flat(r[0]) if r else "") or ""
        out.append(f"- **{first.replace('<br>', ' ')}**" if first and len(first) < 200 else "-")
        start = 1 if first and len(first) < 200 else 0
        for idx, cell in enumerate(r[start:], start=start):
            label = names[idx] if idx < len(names) and names[idx] else ""
            if not cell:
                continue
            prefix = f"**{label}**: " if label else ""
            out.append(f"  - {prefix}{cell[0]}".rstrip())
            out += [("    " + x) if x else "" for x in cell[1:]]
    return out


def list_table(content: list[str], options: dict, ctx: Ctx) -> list[str]:
    rows: list[list[list[str]]] = []
    for row in _list_items(content):
        rows.append([_cell(c, ctx) for c in _list_items(row)])
    try:
        header_rows = int(options.get("header-rows", "0") or 0)
    except ValueError:
        header_rows = 0
    header = rows[0] if header_rows and rows else None
    body = rows[header_rows:] if header_rows else rows
    return _md_table(header, body, ctx)


def _list_items(lines: list[str]) -> list[list[str]]:
    """Split a bullet list into item bodies (dedented)."""
    items: list[list[str]] = []
    lines = dedent(lines)
    i, n = 0, len(lines)
    while i < n:
        m = BULLET_RE.match(lines[i].rstrip())
        if not m or indent_of(lines[i]) != 0:
            i += 1
            continue
        width = len(m.group(1)) + len(m.group(2))
        body, j = take_indented(lines, i + 1, 1)
        first = [" " * width + m.group(3)] if m.group(3) else []
        items.append(dedent(first + body))
        i = j
    return items


def _grid_table(lines: list[str], ctx: Ctx) -> list[str]:
    try:
        cols = [k for k, ch in enumerate(lines[0].rstrip()) if ch == "+"]
        header_end = next((k for k, line in enumerate(lines) if line.lstrip().startswith("+=")), None)
        rows, cur = [], None
        header = None
        for k, line in enumerate(lines):
            if GRID_SEP_RE.match(line.rstrip()):
                if cur is not None:
                    rows.append(cur)
                    if header_end is not None and k == header_end:
                        header = rows.pop()
                cur = [[] for _ in cols[:-1]]
                continue
            if [p for p, ch in enumerate(line.rstrip()) if ch == "|" and p in cols] != cols[:len(cols)]:
                raise ValueError("spanning cells")
            for c in range(len(cols) - 1):
                cur[c].append(line[cols[c] + 1:cols[c + 1]])
        body = [[_cell(c, ctx) for c in r] for r in rows]
        return _md_table([_cell(c, ctx) for c in header] if header else None, body, ctx)
    except (ValueError, IndexError, TypeError):
        return ["```", *lines, "```"]


def _simple_table(lines: list[str], ctx: Ctx) -> list[str]:
    sep = lines[0].rstrip()
    spans = [(m.start(), m.end()) for m in re.finditer(r"=+", sep)]
    seps = [k for k, line in enumerate(lines) if SIMPLE_SEP_RE.match(line.rstrip())]
    try:
        def cells(line: str) -> list[str]:
            out = []
            for c, (a, _b) in enumerate(spans):
                end = spans[c + 1][0] if c + 1 < len(spans) else len(line)
                out.append(line[a:end].strip())
            return out
        header = None
        if len(seps) >= 3:
            header = [[x] for x in cells(" ".join(lines[seps[0] + 1:seps[1]]))]
            data = lines[seps[1] + 1:seps[2]]
        else:
            data = lines[seps[0] + 1:seps[1] if len(seps) > 1 else len(lines)]
        rows: list[list[str]] = []
        for line in data:
            if not line.strip():
                continue
            row = cells(line)
            if rows and not row[0]:  # continuation line
                rows[-1] = [(a + " " + b).strip() for a, b in zip(rows[-1], row)]
            else:
                rows.append(row)
        body = [[[inline(c, ctx)] if c else [] for c in r] for r in rows]
        head = [[inline(h[0], ctx)] for h in header] if header else None
        return _md_table(head, body, ctx)
    except (IndexError, ValueError):
        return ["```", *lines, "```"]


# ---------------------------------------------------------------------------
# directives
# ---------------------------------------------------------------------------
def callout(kind: str, title: str, body: list[str], fold: str = "") -> list[str]:
    head = f"> [!{kind}]{fold}" + (f" {title}" if title else "")
    return [head, *[("> " + x) if x else ">" for x in body]]


def directive(name: str, arg: str, options: dict, content: list[str], ctx: Ctx) -> list[str]:
    base = name.split(":")[-1] if name.startswith(("mongodb:", "std:")) else name
    if base in ("include", "sharedinclude"):
        return _include(base, arg, content, ctx)
    if base == "replacement":
        return []
    if base in ("code-block", "code", "sourcecode"):
        lang = (arg or options.get("language", "")).split()[0] if (arg or options.get("language")) else ""
        cap = options.get("caption")
        return ([f"*{inline(cap, ctx)}*", ""] if cap else []) + [f"```{_lang(lang)}", *dedent(content), "```"]
    if base == "literalinclude":
        return _literalinclude(arg, options, ctx)
    if base == "io-code-block":
        out = []
        for sub in _children(content):
            sname, sarg, sopts, sbody = sub
            if sname in ("input", "output"):
                if sname == "output":
                    out += ["", "Output:", ""]
                lang = sopts.get("language", "")
                if sarg and not sbody:
                    out += _literalinclude(sarg, sopts, ctx)
                else:
                    out += [f"```{_lang(lang)}", *dedent(sbody), "```"]
            else:
                out += render(sbody, ctx)
        return out
    if base in ("input", "output"):
        return [f"```{_lang(options.get('language', ''))}", *dedent(content), "```"]
    if base in CALLOUTS:
        kind, title = CALLOUTS[base]
        body = render(content, ctx)
        if base in ("versionadded", "versionchanged", "versionremoved", "deprecated") and arg:
            version, _, rest = arg.partition(" ")
            title = f"{title} {version}" if base != "deprecated" else f"Deprecated in version {version}"
            if rest.strip():
                body = [inline(rest, ctx), *([""] + body if body else [])]
        elif arg:
            title = inline(arg, ctx, plain=True) if not title or base in ("admonition", "topic", "sidebar") \
                else f"{title}: {inline(arg, ctx, plain=True)}"
        return callout(kind, title, body)
    if base in ("tabs", "tabs-drivers", "tabs-platforms", "tabs-cloud", "tabs-deployments") or \
            (base.startswith("tabs-") and base not in ("tabs-selector", "tabs-pillstrip")):
        out = []
        for sname, sarg, sopts, sbody in _children(content):
            if sname == "tab":
                title = sarg or ctx.spec.tabs.get(sopts.get("tabid", ""), "") or \
                    sopts.get("tabid", "").replace("-", " ").replace("_", " ").title()
                out += callout("example", inline(title, ctx, plain=True) or "Tab", render(sbody, ctx))
                out.append("")
            else:
                out += directive(sname, sarg, sopts, sbody, ctx) if sname else render(sbody, ctx)
        return out[:-1] if out and out[-1] == "" else out
    if base == "tab":
        title = arg or ctx.spec.tabs.get(options.get("tabid", ""), options.get("tabid", "Tab"))
        return callout("example", inline(title, ctx, plain=True), render(content, ctx))
    if base == "procedure":
        ctx.steps.append(0)
        try:
            return render(content, ctx)
        finally:
            ctx.steps.pop()
    if base == "step":
        if ctx.steps:
            ctx.steps[-1] += 1
            num = f"Step {ctx.steps[-1]}: "
        else:
            num = ""
        title = inline(arg, ctx) if arg else ""
        return [f"**{num}{title}**".replace("****", "") if (num or title) else "", "", *render(content, ctx)]
    if base == "selected-content":
        sel = options.get("selections", arg)
        return callout("example", f"Selected: {sel}" if sel else "Selected content", render(content, ctx))
    if base in ("list-table", "csv-table"):
        title = f"*{inline(arg, ctx)}*" if arg else ""
        if base == "csv-table":
            rows = [[[inline(c.strip().strip('"'), ctx)] for c in r.split(",")] for r in content if r.strip()]
            hdr = [[inline(c.strip().strip('"'), ctx)] for c in options.get("header", "").split(",")] \
                if options.get("header") else None
            return ([title, ""] if title else []) + _md_table(hdr, rows, ctx)
        return ([title, ""] if title else []) + list_table(content, options, ctx)
    if base in ("image", "figure"):
        alt = options.get("alt", "") or arg.rsplit("/", 1)[-1]
        url = _image_url(arg, ctx)
        out = [f"![{escape_text(alt).replace(']', ')').replace('[', '(')}]({url})"] if url else []
        if content:
            out += ["", *render(content, ctx)]
        return out
    if base == "toctree":
        _toctree(content, ctx)
        return []
    if base == "meta":
        if options.get("description"):
            ctx.out.description = re.sub(r"\s+", " ", options["description"]).strip()
        if options.get("keywords"):
            ctx.out.meta["keywords"] = [k.strip() for k in options["keywords"].split(",") if k.strip()]
        return []
    if base == "facet":
        fname, values = options.get("name", ""), options.get("values", "")
        if fname and values:
            facets = ctx.out.meta.setdefault("facets", {})
            for v in values.split(","):
                if v.strip() and v.strip() not in facets.setdefault(fname, []):
                    facets[fname].append(v.strip())
        return render(content, ctx) if content else []
    if base == "program":
        ctx.program = arg.strip()
        return _object("program", arg, options, content, ctx)
    if base == "glossary":
        return _glossary(content, ctx)
    if base == "rubric":
        return [f"**{inline(arg, ctx)}**"]
    if base in ("collapsible", "expand"):
        title = options.get("heading") or arg or "Details"
        body = ([inline(options["sub_heading"], ctx), ""] if options.get("sub_heading") else []) + render(content, ctx)
        return callout("info", inline(title, ctx, plain=True), body, fold="-")
    if base == "card":
        headline = options.get("headline") or arg or ""
        url = options.get("url", "")
        title = _link(inline(headline, ctx, plain=True), url, False) if url else inline(headline, ctx)
        body = render(content, ctx)
        return [f"- **{title}**" + (f": {body[0]}" if body else ""), *[("  " + x) if x else "" for x in body[1:]]]
    if base == "button":
        url = options.get("uri") or options.get("url") or ""
        return [_link(inline(arg or "Link", ctx, plain=True), url, False)] if url else []
    if base == "wayfinding-option":
        label = options.get("language") or options.get("id") or arg
        return [f"- {_link(label, arg, False)}"] if arg else []
    if base in ("youtube", "video", "vimeo"):
        url = arg if arg.startswith("http") else f"https://www.youtube.com/watch?v={arg}"
        return [f"Video: <{url}>"]
    if base == "quote" or base in ("epigraph", "pull-quote"):
        return callout("quote", "", render(content, ctx))
    if base == "describe":
        return [f"**{inline(arg, ctx)}**", "", *render(content, ctx)]
    ot = ctx.spec.object_type(name)
    if ot is not None:
        return _object(ot.name, arg, options, content, ctx)
    if base in DROP:
        return []
    if base in TRANSPARENT:
        return render(content, ctx)
    ctx.unknown[f"directive:{name}"] = ctx.unknown.get(f"directive:{name}", 0) + 1
    head = [f"**{inline(arg, ctx)}**", ""] if arg else []
    return head + render(content, ctx)


def _lang(lang: str) -> str:
    lang = (lang or "").strip().lower()
    return {"sh": "sh", "none": "", "text": "text", "javascript": "javascript", "js": "javascript",
            "shell": "shell", "console": "console", "json": "json"}.get(lang, lang)


def _children(content: list[str]) -> list[tuple[str, str, dict, list[str]]]:
    """Split a block into its child directives (name, arg, options, content)."""
    out = []
    i, n = 0, len(content)
    loose: list[str] = []
    while i < n:
        m = DIRECTIVE_RE.match(content[i].rstrip()) if indent_of(content[i]) == 0 else None
        if not m:
            loose.append(content[i])
            i += 1
            continue
        if trim(loose):
            out.append(("", "", {}, trim(loose)))
        loose = []
        block, j = take_indented(content, i + 1, 1)
        block = dedent(block)
        opts: dict[str, str] = {}
        k = 0
        while k < len(block) and block[k].strip() and OPTION_RE.match(block[k]):
            om = OPTION_RE.match(block[k])
            opts[om.group(1)] = (om.group(2) or "").strip()
            k += 1
        out.append((m.group(1), (m.group(2) or "").strip(), opts, trim(block[k:])))
        i = j
    if trim(loose):
        out.append(("", "", {}, trim(loose)))
    return out


def _object(type_name: str, arg: str, options: dict, content: list[str], ctx: Ctx) -> list[str]:
    ot = ctx.spec.object_type(type_name)
    raw = arg.strip()
    key = norm_object(raw, ot)
    display = object_display(key, ot) if ot is not None and not ot.callable else key
    if type_name == "option" and ctx.program:
        for name in [x.strip().split(" ")[0] for x in raw.split(",")]:
            ctx.out.objects.setdefault(("option", f"{ctx.program} {name}"), ("", ""))
        display = raw
    plain = inline(display, ctx, plain=True)
    anchor = anchor_id(f"{type_name}-{key}")
    ctx.out.headings.setdefault(anchor, plain)
    for name in ([key] if type_name != "option" else [x.strip().split(" ")[0] for x in raw.split(",")]):
        ctx.out.objects.setdefault((type_name, name), (anchor, plain))
        if type_name == "option" and ctx.program:
            ctx.out.objects[("option", f"{ctx.program} {name}")] = (anchor, plain)
    level = min(max(ctx.level + 1, 2), 6)
    body = render(content, ctx)
    if options.get("hidden") is not None and not body:
        return []
    return [f"{'#' * level} {plain}", "", *body]


def _glossary(content: list[str], ctx: Ctx) -> list[str]:
    out: list[str] = []
    lines = dedent(content)
    i, n = 0, len(lines)
    level = min(max(ctx.level + 1, 2), 6)
    while i < n:
        if not lines[i].strip() or indent_of(lines[i]) > 0:
            i += 1
            continue
        terms = []
        while i < n and lines[i].strip() and indent_of(lines[i]) == 0:
            terms.append(lines[i].strip())
            i += 1
        body, i = take_indented(lines, i, 1)
        plain = inline(terms[0], ctx, plain=True)
        anchor = "term-" + anchor_id(plain)
        ctx.out.headings.setdefault(anchor, plain)
        for t in terms:
            ctx.out.terms.setdefault(re.sub(r"\s+", " ", inline(t, ctx, plain=True)).lower(), (anchor, plain))
        out += [f"{'#' * level} {plain}", "", *render(dedent(body), ctx), ""]
    return out


def _toctree(content: list[str], ctx: Ctx) -> None:
    for line in content:
        s = line.strip()
        if not s or s.startswith(":"):
            continue
        text, target = _split_explicit(s)
        if re.match(r"^https?://", target):
            ctx.out.toctree.append((text or target, target))
        else:
            ctx.out.toctree.append((text, resolve_doc_path(target, ctx.page_doc)))


def _image_url(path: str, ctx: Ctx) -> str:
    path = path.strip()
    if re.match(r"^https?://", path):
        return path
    f = (ctx.project.source_dir / path.lstrip("/")) if path.startswith("/") else (ctx.file.parent / path)
    f = Path(os.path.normpath(f))
    if ctx.project.image_url and (f.exists() or (ctx.project.in_upstream and ctx.project.in_upstream(f))):
        return ctx.project.image_url(f)
    ctx.warn(f"image not found: {path}")
    return ""


def _read(path: Path, ctx: Ctx) -> str | None:
    try:
        return substitute_constants(path.read_text(encoding="utf-8").replace("\t", "    "), ctx.project.constants)
    except (OSError, UnicodeDecodeError):
        return None


def _include(kind: str, arg: str, content: list[str], ctx: Ctx) -> list[str]:
    reps: dict[str, str] = {}
    for sname, sarg, _o, sbody in _children(content):
        if sname == "replacement":
            reps[sarg] = " ".join(x.strip() for x in sbody) if len(sbody) <= 1 else "\n".join(sbody)
    if ctx.include_depth > 12:
        ctx.warn(f"include nesting too deep: {arg}")
        return []
    text = None
    path = None
    if kind == "sharedinclude":
        text = ctx.project.sharedinclude(arg) if ctx.project.sharedinclude else None
        if text is not None:
            text = substitute_constants(text.replace("\t", "    "), ctx.project.constants)
        else:
            ctx.warn(f"shared include not available: {arg}")
            return []
    else:
        found = _find_include(arg, ctx)
        if found is not None:
            path = found
            text = _read(path, ctx)
        elif arg.strip("/"):
            text = _giza(arg, ctx)
        if text is None:
            ctx.warn(f"include not found: {arg}")
            return []
    if reps:
        # block replacements must keep their own lines
        for k, v in reps.items():
            if "\n" in v:
                text = re.sub(rf"^(\s*)\|{re.escape(k)}\|\s*$",
                              lambda m, v=v: "\n".join(m.group(1) + x for x in v.split("\n")), text, flags=re.MULTILINE)
    ctx.replacements.append(reps)
    if path is not None:
        ctx.files.append(path)
    ctx.include_depth += 1
    try:
        return render(text.split("\n"), ctx)
    finally:
        ctx.include_depth -= 1
        ctx.replacements.pop()
        if path is not None:
            ctx.files.pop()


def _find_include(arg: str, ctx: Ctx) -> Path | None:
    """The file an include names. Snooty resolves relative paths against the including file and,
    in practice, also against the source root; a few includes name .txt for an .rst file or omit
    the extension."""
    rel = arg.lstrip("/")
    bases = [ctx.project.source_dir] if arg.startswith("/") else [ctx.file.parent, ctx.project.source_dir]
    for base in bases:
        path = base / rel
        stem = path.with_suffix("") if path.suffix in (".rst", ".txt") else path
        for cand in (path, Path(str(path) + ".rst"), Path(str(path) + ".txt"),
                     stem.with_suffix(".rst"), stem.with_suffix(".txt")):
            if cand.is_file():
                return cand
    return None


def _literalinclude(arg: str, options: dict, ctx: Ctx) -> list[str]:
    path = (ctx.project.source_dir / arg.lstrip("/")) if arg.startswith("/") else (ctx.file.parent / arg)
    if not path.is_file():
        rel = path.relative_to(ctx.project.source_dir) if path.is_relative_to(ctx.project.source_dir) else None
        for root in ctx.project.extra_roots if rel is not None else []:
            if (root / rel).is_file():
                path = root / rel
                break
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        ctx.warn(f"literalinclude not found: {arg}")
        return [f"*(code example not found: `{arg}`)*"]
    if options.get("start-after") and options["start-after"] in text:
        text = text.split(options["start-after"], 1)[1].split("\n", 1)[-1]
    if options.get("end-before") and options["end-before"] in text:
        text = text.split(options["end-before"], 1)[0].rsplit("\n", 1)[0]
    lines = text.split("\n")
    if options.get("lines"):
        picked = []
        for part in options["lines"].split(","):
            part = part.strip()
            if not part:
                continue
            a, _, b = part.partition("-")
            try:
                lo = int(a) if a else 1
                hi = int(b) if b else (lo if not _ else len(lines))
            except ValueError:
                continue
            picked += lines[lo - 1:hi]
        lines = picked
    if "dedent" in options:
        try:
            cut = int(options["dedent"] or 0)
            lines = [x[cut:] if x[:cut].strip() == "" else x.lstrip() for x in lines]
        except ValueError:
            lines = dedent(lines)
    lang = options.get("language") or {".py": "python", ".js": "javascript", ".ts": "typescript", ".go": "go",
                                       ".java": "java", ".kt": "kotlin", ".cs": "csharp", ".rb": "ruby",
                                       ".rs": "rust", ".php": "php", ".sh": "sh", ".json": "json",
                                       ".c": "c", ".cpp": "cpp", ".scala": "scala", ".yaml": "yaml",
                                       ".swift": "swift"}.get(path.suffix, "")
    return [f"```{_lang(lang)}", *trim(lines), "```"]


def _giza(arg: str, ctx: Ctx) -> str | None:
    """Content of a legacy YAML-generated include: ``includes/<kind>/<name>.rst`` is built from
    ``includes/<kind>-*.yaml`` (``steps-<name>.yaml`` for steps, else the document whose ``ref``
    is ``<name>``). The ``includes`` folder may have subfolders (``includes/shared/extracts/x``)."""
    parts = PurePosixPath(arg.lstrip("/")).with_suffix("").parts
    if len(parts) < 3 or "includes" not in parts[:-2]:
        return None
    kind, name = parts[-2], parts[-1]
    base = ctx.project.source_dir.joinpath(*parts[:-2])
    if kind == "steps":
        f = base / f"steps-{name}.yaml"
        return _giza_steps(f, ctx) if f.is_file() else None
    stem = kind.rstrip("s")
    files = sorted({*base.glob(f"{stem}*.yaml"), *base.glob(f"{kind}*.yaml")})
    if kind in ("extracts", "facts", "fact"):
        files += sorted(base.glob("extracts-*.yaml"))
    for f in files:
        for doc in _yaml_docs(f, ctx):
            if doc.get("ref") == name:
                return _giza_text(doc, ctx)
    return None


def _yaml_docs(path: Path, ctx: Ctx) -> list[dict]:
    text = _read(path, ctx) or ""
    try:
        return [d for d in yaml.safe_load_all(text) if isinstance(d, dict)]
    except yaml.YAMLError:
        ctx.warn(f"bad YAML include: {path.name}")
        return []


def _giza_text(doc: dict, ctx: Ctx) -> str:
    parts = []
    for key in ("pre", "content", "action", "post"):
        val = doc.get(key)
        if isinstance(val, str):
            parts.append(val)
        elif isinstance(val, dict):
            parts.append(_giza_action(val))
        elif isinstance(val, list):
            parts += [_giza_action(a) if isinstance(a, dict) else str(a) for a in val]
    return "\n\n".join(p for p in parts if p)


def _giza_action(a: dict) -> str:
    out = []
    if a.get("heading"):
        h = a["heading"]
        out.append(f"**{h.get('text', h) if isinstance(h, dict) else h}**")
    if a.get("pre"):
        out.append(a["pre"])
    if a.get("code"):
        lang = a.get("language", "")
        body = "\n".join("   " + x for x in str(a["code"]).split("\n"))
        out.append(f".. code-block:: {lang}\n\n{body}")
    if a.get("content"):
        out.append(a["content"])
    if a.get("post"):
        out.append(a["post"])
    return "\n\n".join(out)


def _giza_steps(path: Path, ctx: Ctx) -> str:
    out = [".. procedure::", ""]
    for doc in _yaml_docs(path, ctx):
        title = doc.get("title", "")
        if isinstance(title, dict):
            title = title.get("text", "")
        body = _giza_text(doc, ctx)
        out.append(f"   .. step:: {title}")
        out.append("")
        out += ["      " + x if x else "" for x in body.split("\n")]
        out.append("")
    return "\n".join(out)


# ---------------------------------------------------------------------------
# pages
# ---------------------------------------------------------------------------
def convert(text: str, project: Project, spec: RstSpec, page_doc: str, file: Path) -> Converted:
    ctx = Ctx(project, spec, page_doc, file)
    text = substitute_constants(text.replace("\t", "    ").replace("\r\n", "\n"), project.constants)
    lines = text.split("\n")
    md = render(lines, ctx)
    body = "\n".join(md)
    body = re.sub(r"\n{3,}", "\n\n", body).strip() + "\n"
    out = ctx.out
    out.body = body
    for label in ctx.__dict__.get("pending_labels", []):
        out.labels.setdefault(label, ("", out.title))
    if ctx.unknown:
        out.meta["_unknown"] = dict(ctx.unknown)
    return out


def resolve_refs(body: str, lookup: Callable[[str, str, str], tuple[str, str] | None],
                 unresolved: Callable[[str, str], None] | None = None) -> str:
    """Replace reference placeholders.

    ``lookup(kind, scope, target)`` returns ``(url_with_anchor, default_text)``
    or None. Unresolved references keep their text (objects as code).
    """
    def repl(m: re.Match) -> str:
        kind, scope, target, text = m.groups()
        found = lookup(kind, scope, target)
        if found is None:
            if unresolved:
                unresolved(kind, target)
            shown = text or target
            return code_span(shown) if kind == "obj" else escape_text(shown)
        url, default = found
        shown = (text or default or target).replace("[", "(").replace("]", ")")
        return f"[{escape_text(shown)}]({url})"

    return PLACEHOLDER_RE.sub(repl, body)

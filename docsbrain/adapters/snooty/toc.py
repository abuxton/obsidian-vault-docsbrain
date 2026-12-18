"""Read the unified table of contents (``content/table-of-contents``).

The MongoDB docs site keeps its navigation as TypeScript data: arrays of
``{label, contentSite, url, items, versions, ...}`` objects spread over many
modules (``toc.ts`` -> ``L1-data`` -> ``L2-data`` / ``docset-data`` ...).

We never run that code. :class:`TsModules` parses the subset of TypeScript
these files use as data: imports, ``const`` declarations, object and array
literals, strings, spreads and references. Anything else (function calls,
arrow functions, ``.map`` over arrays...) becomes :data:`OPAQUE`, except that
``list.map(...)``/``.filter(...)`` keep the original list as an approximation.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from pathlib import Path

log = logging.getLogger(__name__)


class _Opaque:
    def __repr__(self) -> str:
        return "OPAQUE"


OPAQUE = _Opaque()

TOKEN_RE = re.compile(
    r"""(?P<ws>\s+)|(?P<lc>//[^\n]*)|(?P<bc>/\*.*?\*/)"""
    r"""|(?P<str>'(?:[^'\\\n]|\\.)*'|"(?:[^"\\\n]|\\.)*")"""
    r"""|(?P<tpl>`(?:[^`\\]|\\.)*`)"""
    r"""|(?P<num>\d+(?:\.\d+)?)"""
    r"""|(?P<id>[A-Za-z_$][\w$]*)"""
    r"""|(?P<punct>\.\.\.|=>|===|!==|==|!=|&&|\|\||\?\?|\?\.|[{}\[\]();,:.=<>?|&!+\-*/%@#^~])""",
    re.DOTALL,
)


@dataclass
class Ref:
    """A reference to a name, resolved after the module is read."""

    module: Path
    name: str


# helper functions in the TOC data we understand: name -> how to apply them
KNOWN_CALLS = {"inheritContentSite"}


@dataclass
class Call:
    name: str
    args: list


@dataclass
class ModuleList:
    """A list that came from another module (becomes its own hub)."""

    module: Path
    name: str
    items: list


def _unquote(s: str) -> str:
    body = s[1:-1]
    return re.sub(r"\\(.)", lambda m: {"n": "\n", "t": "\t"}.get(m.group(1), m.group(1)), body)


def tokenize(text: str) -> list[tuple[str, str]]:
    out = []
    pos = 0
    while pos < len(text):
        m = TOKEN_RE.match(text, pos)
        if not m:
            out.append(("punct", text[pos]))
            pos += 1
            continue
        pos = m.end()
        kind = m.lastgroup
        if kind in ("ws", "lc", "bc"):
            continue
        out.append((kind, m.group(0)))
    return out


class _Parser:
    def __init__(self, tokens: list[tuple[str, str]], module: Path):
        self.t = tokens
        self.i = 0
        self.module = module

    def peek(self, k: int = 0) -> tuple[str, str]:
        j = self.i + k
        return self.t[j] if j < len(self.t) else ("eof", "")

    def next(self) -> tuple[str, str]:
        tok = self.peek()
        self.i += 1
        return tok

    def at(self, value: str) -> bool:
        return self.peek()[1] == value and self.peek()[0] in ("punct", "id")

    def skip_balanced(self) -> None:
        """Skip one bracketed group starting at the current token."""
        pairs = {"(": ")", "[": "]", "{": "}", "<": ">"}
        open_ = self.next()[1]
        close = pairs.get(open_)
        if close is None:
            return
        depth = 1
        while depth and self.peek()[0] != "eof":
            kind, val = self.next()
            if kind != "punct":
                continue
            if val == open_:
                depth += 1
            elif val == close:
                depth -= 1

    def skip_to_delim(self) -> None:
        while self.peek()[0] != "eof":
            kind, val = self.peek()
            if kind == "punct" and val in (",", "}", "]", ")", ";"):
                return
            if kind == "punct" and val in ("(", "[", "{"):
                self.skip_balanced()
            else:
                self.next()

    def skip_type(self) -> None:
        """Skip a type annotation up to '=', ',', ')' or ';' at depth 0."""
        while self.peek()[0] != "eof":
            kind, val = self.peek()
            if kind == "punct" and val in ("=", ",", ")", ";", "}"):
                return
            if kind == "punct" and val in ("(", "[", "{", "<"):
                self.skip_balanced()
            else:
                self.next()

    # -- expressions -------------------------------------------------------
    def expr(self):
        value = self.primary()
        while True:
            kind, val = self.peek()
            if kind == "id" and val in ("as", "satisfies"):
                self.next()
                if self.at("const"):
                    self.next()
                else:
                    self.skip_type()
                continue
            if kind == "punct" and val in (".", "?."):
                self.next()
                member = self.next()[1]
                if self.at("("):
                    self.skip_balanced()
                    if member in ("map", "filter", "flat", "slice", "concat", "sort", "toSorted"):
                        continue  # keep the list itself
                value = OPAQUE
                continue
            if kind == "punct" and val == "(":
                self.skip_balanced()
                value = OPAQUE
                continue
            if kind == "punct" and val == "[":
                self.skip_balanced()
                value = OPAQUE
                continue
            if kind == "punct" and val not in (",", "}", "]", ")", ";"):
                self.skip_to_delim()
                return OPAQUE
            return value

    def primary(self):
        kind, val = self.peek()
        if kind == "str":
            self.next()
            return _unquote(val)
        if kind == "tpl":
            self.next()
            return OPAQUE if "${" in val else _unquote(val)
        if kind == "num":
            self.next()
            return float(val) if "." in val else int(val)
        if kind == "punct" and val == "{":
            return self.obj()
        if kind == "punct" and val == "[":
            return self.arr()
        if kind == "punct" and val == "(":
            self.skip_balanced()
            if self.at("=>"):
                self.next()
                if self.at("{"):
                    self.skip_balanced()
                else:
                    self.skip_to_delim()
            return OPAQUE
        if kind == "id":
            self.next()
            if val in ("true", "false"):
                return val == "true"
            if val in ("null", "undefined"):
                return None
            if val == "new":
                self.skip_to_delim()
                return OPAQUE
            if self.at("=>"):
                self.next()
                if self.at("{"):
                    self.skip_balanced()
                else:
                    self.skip_to_delim()
                return OPAQUE
            if self.at("(") and val in KNOWN_CALLS:
                self.next()
                args = []
                while self.peek()[0] != "eof" and not self.at(")"):
                    if self.at(","):
                        self.next()
                        continue
                    args.append(self.expr())
                self.next()
                return Call(val, args)
            return Ref(self.module, val)
        self.next()
        return OPAQUE

    def obj(self) -> dict:
        self.next()  # {
        out: dict = {}
        while self.peek()[0] != "eof" and not self.at("}"):
            if self.at(","):
                self.next()
                continue
            if self.at("..."):
                self.next()
                out.setdefault("...", []).append(self.expr())
                continue
            kind, key = self.next()
            if kind == "str":
                key = _unquote(key)
            elif kind == "punct" and key == "[":
                self.i -= 1
                self.skip_balanced()
                key = None
            if self.at(":"):
                self.next()
                value = self.expr()
                if key is not None:
                    out[key] = value
            elif self.at("("):  # method
                self.skip_balanced()
                if self.at(":"):
                    self.next()
                    self.skip_type()
                if self.at("{"):
                    self.skip_balanced()
            elif key is not None and kind == "id":
                out[key] = Ref(self.module, key)  # shorthand
        if self.at("}"):
            self.next()
        return out

    def arr(self) -> list:
        self.next()  # [
        out: list = []
        while self.peek()[0] != "eof" and not self.at("]"):
            if self.at(","):
                self.next()
                continue
            if self.at("..."):
                self.next()
                out.append(("...", self.expr()))
                continue
            out.append(self.expr())
        if self.at("]"):
            self.next()
        return out


class TsModules:
    """Parse and resolve TypeScript data modules under one folder."""

    def __init__(self, root: Path):
        self.root = root
        self._env: dict[Path, dict] = {}
        self._imports: dict[Path, dict[str, tuple[Path, str]]] = {}

    def _path(self, base: Path, spec: str) -> Path | None:
        if not spec.startswith("."):
            return None
        p = (base.parent / spec).resolve()
        for cand in (p, Path(str(p) + ".ts"), p / "index.ts"):
            if cand.is_file():
                return cand
        return None

    def load(self, path: Path) -> dict:
        path = path.resolve()
        if path in self._env:
            return self._env[path]
        env: dict = {}
        imports: dict[str, tuple[Path, str]] = {}
        self._env[path] = env
        self._imports[path] = imports
        try:
            tokens = tokenize(path.read_text(encoding="utf-8"))
        except OSError:
            return env
        p = _Parser(tokens, path)
        while p.peek()[0] != "eof":
            kind, val = p.next()
            if kind == "id" and val == "import":
                names: list[tuple[str, str]] = []
                if p.at("type"):
                    while p.peek()[0] != "eof" and not p.at(";") and p.peek()[0] != "str":
                        p.next()
                    if p.peek()[0] == "str":
                        p.next()
                    continue
                while p.peek()[0] != "eof" and not (p.peek()[0] == "id" and p.peek()[1] == "from") \
                        and p.peek()[0] != "str":
                    k, v = p.next()
                    if k == "id" and v not in ("type", "as"):
                        names.append(("default", v))
                    if k == "punct" and v == "{":
                        while p.peek()[0] != "eof" and not p.at("}"):
                            k2, v2 = p.next()
                            if k2 == "id" and v2 != "type":
                                if p.at("as"):
                                    p.next()
                                    names.append((v2, p.next()[1]))
                                else:
                                    names.append((v2, v2))
                        p.next()
                if p.at("from"):
                    p.next()
                kind2, spec = p.next()
                target = self._path(path, _unquote(spec)) if kind2 == "str" else None
                if target:
                    for exported, local in names:
                        imports[local] = (target, exported)
            elif kind == "id" and val in ("const", "let", "var"):
                name = p.next()[1]
                if p.at(":"):
                    p.next()
                    p.skip_type()
                if p.at("="):
                    p.next()
                    env[name] = p.expr()
            elif kind == "id" and val == "export" and p.at("default"):
                p.next()
                env["default"] = p.expr()
            elif kind == "id" and val in ("function", "class", "type", "interface", "enum"):
                if val in ("type",):
                    p.skip_to_delim()
                    continue
                while p.peek()[0] != "eof" and not p.at("{"):
                    p.next()
                if p.at("{"):
                    p.skip_balanced()
        return env

    def resolve(self, value, depth: int = 0, seen: frozenset = frozenset()):
        """Replace references by their values; lists from other modules become ModuleList."""
        if depth > 60:
            return OPAQUE
        if isinstance(value, Ref):
            key = (value.module, value.name)
            if key in seen:
                return OPAQUE
            env = self.load(value.module)
            if value.name in env:
                return self.resolve(env[value.name], depth + 1, seen | {key})
            imp = self._imports.get(value.module.resolve(), {}).get(value.name)
            if imp:
                target, exported = imp
                tenv = self.load(target)
                if exported in tenv:
                    resolved = self.resolve(tenv[exported], depth + 1, seen | {key})
                    if isinstance(resolved, list):
                        return ModuleList(target, value.name, resolved)
                    return resolved
            return OPAQUE
        if isinstance(value, Call):
            args = [self.resolve(a, depth + 1, seen) for a in value.args]
            if value.name == "inheritContentSite" and len(args) == 2 and isinstance(args[0], str):
                items = args[1].items if isinstance(args[1], ModuleList) else args[1]
                return _inherit(items, args[0]) if isinstance(items, list) else OPAQUE
            return OPAQUE
        if isinstance(value, dict):
            out = {}
            for spread in value.get("...", []):
                s = self.resolve(spread, depth + 1, seen)
                if isinstance(s, ModuleList):
                    s = s.items
                if isinstance(s, dict):
                    out.update(s)
            for k, v in value.items():
                if k != "...":
                    out[k] = self.resolve(v, depth + 1, seen)
            return out
        if isinstance(value, list):
            out = []
            for v in value:
                if isinstance(v, tuple) and v and v[0] == "...":
                    s = self.resolve(v[1], depth + 1, seen)
                    if isinstance(s, ModuleList):
                        s = s.items
                    if isinstance(s, list):
                        out.extend(s)
                    continue
                out.append(self.resolve(v, depth + 1, seen))
            return out
        return value


def _inherit(items: list, site: str) -> list:
    out = []
    for it in items:
        if isinstance(it, dict):
            it = dict(it)
            it.setdefault("contentSite", site)
            if isinstance(it.get("items"), list):
                it["items"] = _inherit(it["items"], site)
        out.append(it)
    return out


# ---------------------------------------------------------------------------
# navigation model
# ---------------------------------------------------------------------------
@dataclass
class TocNode:
    label: str
    url: str | None
    site: str | None  # contentSite
    external: bool = False
    heading: bool = False
    versions: dict | None = None
    children: list[TocNode] = field(default_factory=list)
    module: Path | None = None  # set when children came from another module
    module_title: str = ""


def to_nodes(items, inherited_site: str | None = None) -> list[TocNode]:
    if isinstance(items, ModuleList):
        items = items.items
    if not isinstance(items, list):
        return []
    out = []
    for it in items:
        if not isinstance(it, dict):
            continue
        label = it.get("label")
        if not isinstance(label, str):
            continue
        site = it.get("contentSite") if isinstance(it.get("contentSite"), str) else inherited_site
        url = it.get("url") if isinstance(it.get("url"), str) else None
        node = TocNode(
            label=label,
            url=url,
            site=site,
            external=bool(it.get("isExternal")) or bool(url and url.startswith("http")),
            heading=bool(it.get("group")) and not url,
            versions=it.get("versions") if isinstance(it.get("versions"), dict) else None,
        )
        children = it.get("items")
        if isinstance(children, ModuleList):
            node.module = children.module
            node.module_title = children.name
        node.children = to_nodes(children, site)
        out.append(node)
    return out


def version_allowed(versions: dict | None, names: set[str]) -> bool:
    """Whether an item with a ``versions`` filter shows in the latest version."""
    if not versions or not names:
        return True
    inc, exc = versions.get("includes"), versions.get("excludes")
    if isinstance(inc, list) and all(isinstance(v, str) for v in inc):
        return bool(names & set(inc))
    if isinstance(exc, list) and all(isinstance(v, str) for v in exc):
        return not (names & set(exc))
    return True


def load_toc(root: Path) -> list[TocNode]:
    """The L1 items of the unified TOC, with their children resolved."""
    mods = TsModules(root)
    env = mods.load(root / "toc.ts")
    toc = env.get("toc")
    if toc is None:
        toc = env.get("default")
    return to_nodes(mods.resolve(toc))

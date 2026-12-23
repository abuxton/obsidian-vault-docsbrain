"""Redirect rules written as path patterns, the syntax Next.js and similar sites use.

A pattern names parts of the path:

- ``:name`` matches one segment (``/docs/:version/x`` matches ``/docs/v8.0/x``);
- ``:name*`` matches zero or more segments, and the slash before it is optional
  (``/old/:path*`` matches ``/old`` and ``/old/a/b``);
- ``:name+`` matches one or more segments;
- ``:name(regex)`` matches the regular expression, within the path.

The destination uses the same names: ``/new/:path*``. A docs site's redirect
file is read as data; nothing in it is run.
"""

from __future__ import annotations

import re

NAME_RE = re.compile(r"[A-Za-z_]\w*")
PARAM_RE = re.compile(r"(?:^|/):[A-Za-z_]")


def is_pattern(key: str) -> bool:
    """True for a redirect key written as a path pattern (not an exact path or a ``/*`` prefix rule)."""
    return bool(PARAM_RE.search(key))


def _group(text: str, i: int) -> int:
    """Index just after the parenthesised group that starts at ``text[i]``, or -1."""
    depth, j = 0, i
    while j < len(text):
        c = text[j]
        if c == "\\":
            j += 2
            continue
        if c == "(":
            depth += 1
        elif c == ")":
            depth -= 1
            if depth == 0:
                return j + 1
        j += 1
    return -1


def compile_pattern(source: str) -> re.Pattern | None:
    """Compile a path pattern to a regular expression, or None when it cannot be read."""
    source = source.rstrip("/") or "/"
    out: list[str] = []
    i, n = 0, len(source)
    names: set[str] = set()
    while i < n:
        c = source[i]
        m = NAME_RE.match(source, i + 1) if c == ":" else None
        if not m:
            out.append(re.escape(c))
            i += 1
            continue
        name, i = m.group(0), m.end()
        if name in names:
            return None
        names.add(name)
        inner = r"[^/]+"
        if i < n and source[i] == "(":
            end = _group(source, i)
            if end < 0:
                return None
            inner, i = source[i + 1:end - 1], end
        mod = source[i] if i < n and source[i] in "*+?" else ""
        i += bool(mod)
        if mod in ("*", "+"):
            inner = rf"{inner}(?:/{inner})*"
        slash = out[-1] == "/" if out else False
        if mod in ("*", "?") and slash:
            out[-1] = rf"(?:/(?P<{name}>{inner}))?"
        else:
            out.append(rf"(?P<{name}>{inner})" + ("?" if mod in ("*", "?") else ""))
    try:
        return re.compile("^" + "".join(out) + "/?$")
    except re.error:
        return None


def _literal_prefix(source: str) -> str:
    """The fixed folder a pattern starts with (``/docs/x`` for ``/docs/x/:path*``)."""
    cut = min((i for i in (source.find(":"), source.find("(")) if i >= 0), default=len(source))
    return source[:cut].rsplit("/", 1)[0]


def substitute(destination: str, match: re.Match) -> str:
    """Fill a destination's ``:name`` parts from a match; unknown names are kept as written."""
    groups = match.groupdict()

    def repl(m: re.Match) -> str:
        name = m.group(1)
        return (groups[name] or "") if name in groups else m.group(0)

    out = re.sub(r":([A-Za-z_]\w*)[*+?]?", repl, destination)
    if out.startswith("/"):
        out = re.sub(r"/{2,}", "/", out)
    return out


class PatternRedirects:
    """Pattern rules, tried in the order given; the first that matches wins."""

    def __init__(self, rules: dict[str, str]):
        self.buckets: dict[str, list[tuple[int, re.Pattern, str]]] = {}
        for order, (source, destination) in enumerate(rules.items()):
            rx = compile_pattern(source)
            if rx is not None:
                self.buckets.setdefault(_literal_prefix(source), []).append((order, rx, destination))
        self.cache: dict[str, str | None] = {}

    def __len__(self) -> int:
        return sum(len(b) for b in self.buckets.values())

    def apply(self, path: str) -> str | None:
        """The path a rule sends ``path`` to, or None."""
        if path in self.cache:
            return self.cache[path]
        prefixes = [""] + ["/".join(path.split("/")[:k]) for k in range(2, path.count("/") + 2)]
        candidates = sorted(r for p in dict.fromkeys(prefixes) for r in self.buckets.get(p, ()))
        out = None
        for _, rx, destination in candidates:
            m = rx.match(path)
            if m:
                out = substitute(destination, m)
                break
        self.cache[path] = out
        return out

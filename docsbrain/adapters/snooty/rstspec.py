"""Role, object and tab definitions for the Snooty dialect of RST.

Snooty's parser ships them in ``rstspec.toml``. The brain names where to get
it (adapter option ``rstspec.url``); we download it into the cache at build
time and read it as data; it is never committed. Link roles in
``rstspec.links`` (``{role: [url template, trailing slash]}``) keep offline
builds without a cached copy working, and fill roles the file lacks.
"""

from __future__ import annotations

import logging
import tomllib
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

log = logging.getLogger(__name__)

# Link roles that need no brain config; the brain's ``rstspec.links`` add to them.
FALLBACK_LINKS = {
    "github": ("https://github.com/%s", False),
    "wikipedia": ("https://en.wikipedia.org/wiki/%s", False),
}
FALLBACK_OBJECTS = {
    "binary": "bin", "dbcommand": "dbcmd", "expression": "exp", "group": "grp", "window": "window",
    "operator": "metaOp", "query": "op", "update": "up", "parameter": "param", "pipeline": "pipe",
    "projection": "proj", "method": "", "authrole": "", "authaction": "", "bsontype": "", "data": "",
    "error": "", "limit": "", "readmode": "", "setting": "", "replstate": "", "variable": "",
    "writeconcern": "", "readconcern": "", "rsconf": "", "serverstatus": "", "urioption": "",
    "alert": "", "program": "", "option": "", "envvar": "",
}
CALLABLE = {"method", "py:meth", "py:func", "js:func"}


@dataclass
class ObjectType:
    name: str  # role/directive name, e.g. "dbcommand"
    prefix: str = ""
    callable: bool = False


@dataclass
class RstSpec:
    links: dict[str, tuple[str, bool]] = field(default_factory=dict)  # role -> (template, trailing slash)
    objects: dict[str, ObjectType] = field(default_factory=dict)  # role/directive -> object type
    text_roles: set[str] = field(default_factory=set)
    tabs: dict[str, str] = field(default_factory=dict)  # tab id -> title

    def object_type(self, role: str) -> ObjectType | None:
        role = role.removeprefix("mongodb:").removeprefix("std:")
        return self.objects.get(role)


def parse_links(raw: dict | None) -> dict[str, tuple[str, bool]]:
    """``{role: [template, trailing_slash]}`` (or just ``template``) from the adapter options."""
    out = {}
    for role, v in (raw or {}).items():
        tmpl, slash = (v, False) if isinstance(v, str) else (v[0], bool(v[1]) if len(v) > 1 else False)
        out[str(role)] = (str(tmpl), slash)
    return out


def fetch_rstspec(cache_dir: Path, offline: bool, url: str | None = None) -> Path | None:
    path = cache_dir / "rstspec.toml"
    if url and not offline:
        try:
            with urllib.request.urlopen(url, timeout=30) as resp:
                data = resp.read()
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        except OSError as exc:
            log.warning("Could not download rstspec.toml (%s); using the cached or built-in copy", exc)
    return path if path.is_file() else None


def load_rstspec(path: Path | None, links: dict[str, tuple[str, bool]] | None = None) -> RstSpec:
    spec = RstSpec()
    fallback = {**FALLBACK_LINKS, **(links or {})}
    if path is None:
        spec.links = dict(fallback)
        spec.objects = {k: ObjectType(k, v, k in CALLABLE) for k, v in FALLBACK_OBJECTS.items()}
        return spec
    raw = tomllib.loads(path.read_text(encoding="utf-8"))
    for name, role in (raw.get("role") or {}).items():
        typ = role.get("type")
        if isinstance(typ, dict) and "link" in typ:
            spec.links[name] = (typ["link"], bool(typ.get("ensure_trailing_slash")))
        elif typ == "text":
            spec.text_roles.add(name)
    for full, obj in (raw.get("rstobject") or {}).items():
        domain, _, name = full.rpartition(":")
        if not name:
            continue
        ot = ObjectType(name, obj.get("prefix", ""), obj.get("type") == "callable")
        if domain in ("mongodb", "std", ""):
            spec.objects.setdefault(name, ot)
        spec.objects.setdefault(full, ot)
    for entries in (raw.get("tabs") or {}).values():
        for e in entries:
            if isinstance(e, dict) and "id" in e and "title" in e:
                spec.tabs.setdefault(e["id"], e["title"])
    for name, (tmpl, slash) in fallback.items():
        spec.links.setdefault(name, (tmpl, slash))
    return spec

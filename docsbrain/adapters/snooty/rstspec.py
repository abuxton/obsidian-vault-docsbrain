"""Role, object and tab definitions for the Snooty dialect of RST.

Snooty's parser ships them in ``rstspec.toml`` (mongodb/snooty-parser,
Apache-2.0). We download that file into the cache at build time and read it
as data; it is never committed. A small built-in fallback keeps offline
builds without a cached copy working, with fewer link roles.
"""

from __future__ import annotations

import logging
import tomllib
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

log = logging.getLogger(__name__)

RSTSPEC_URL = "https://raw.githubusercontent.com/mongodb/snooty-parser/main/snooty/rstspec.toml"

# Used only when no rstspec.toml could be fetched or found in the cache.
FALLBACK_LINKS = {
    "manual": ("https://www.mongodb.com/docs/manual%s", True),
    "atlas": ("https://www.mongodb.com/docs/atlas%s", True),
    "driver": ("https://www.mongodb.com/docs/drivers%s", True),
    "issue": ("https://jira.mongodb.org/browse/%s", False),
    "source": ("https://github.com/mongodb/mongo/blob/master/%s", False),
    "github": ("https://github.com/%s", False),
    "wikipedia": ("https://en.wikipedia.org/wiki/%s", False),
    "mongosh": ("https://www.mongodb.com/docs/mongodb-shell%s", True),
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


def fetch_rstspec(cache_dir: Path, offline: bool) -> Path | None:
    path = cache_dir / "rstspec.toml"
    if not offline:
        try:
            with urllib.request.urlopen(RSTSPEC_URL, timeout=30) as resp:
                data = resp.read()
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        except OSError as exc:
            log.warning("Could not download rstspec.toml (%s); using the cached or built-in copy", exc)
    return path if path.is_file() else None


def load_rstspec(path: Path | None) -> RstSpec:
    spec = RstSpec()
    if path is None:
        spec.links = dict(FALLBACK_LINKS)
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
    for name, (tmpl, slash) in FALLBACK_LINKS.items():
        spec.links.setdefault(name, (tmpl, slash))
    return spec

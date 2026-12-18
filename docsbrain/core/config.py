"""Load and validate a brain config (``config/brain.yaml``).

A brain config says where the docs come from, which adapter reads them,
which products to import and how to label them. Everything that is specific
to one docs source lives in this file or in the adapter, never in the core.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import yaml

CONFIG_NAME = Path("config") / "brain.yaml"


def find_root(start: Path | None = None) -> Path:
    """The brain repository: the nearest folder, from ``start`` (default: the working folder) up,
    that holds ``config/brain.yaml``. docsbrain is installed as a package into each brain
    repository, so paths are relative to that repository, never to the package."""
    here = (start or Path.cwd()).resolve()
    for d in (here, *here.parents):
        if (d / CONFIG_NAME).is_file():
            return d
    return here


@dataclass
class Product:
    slug: str
    title: str
    description: str = ""
    group: str = ""
    color: str = ""
    enabled: bool = True
    options: dict = field(default_factory=dict)  # adapter-specific settings


@dataclass
class Group:
    id: str
    title: str
    products: list[str]
    color: str = ""
    description: str = ""


@dataclass
class License:
    name: str = ""
    url: str = ""
    holder: str = ""
    notice: str = ""


@dataclass
class BrainConfig:
    path: Path
    name: str  # short id, used for state and CSS file names
    title: str
    description: str
    repo: str
    ref: str
    site: str  # e.g. https://www.mongodb.com
    raw_base: str  # format string with {ref}, for images
    adapter: str
    adapter_options: dict
    license: License
    groups: list[Group]
    products: dict[str, Product]
    taxonomy_path: Path | None = None
    clone_dir: str = ""  # upstream clone folder, relative to the brain repo (default .cache/<name>/upstream)
    obsidian_legacy_names: list[str] = field(default_factory=list)  # old snippet/state names to migrate

    @property
    def root(self) -> Path:
        """Folder that relative paths in the config are relative to (the repo)."""
        return self.path.parent.parent

    def enabled_products(self, only: set[str] | None = None) -> list[Product]:
        return [p for p in self.products.values() if p.enabled and (not only or p.slug in only)]

    def group_of(self, slug: str) -> Group | None:
        return next((g for g in self.groups if slug in g.products), None)


def load_config(path: Path | None = None) -> BrainConfig:
    path = path or find_root() / CONFIG_NAME
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    brain = raw.get("brain", {})
    up = raw["upstream"]
    adapter = raw.get("adapter", {})
    products: dict[str, Product] = {}
    for slug, p in (raw.get("products") or {}).items():
        p = p or {}
        known = {"title", "description", "group", "color", "enabled"}
        products[slug] = Product(
            slug=slug,
            title=p.get("title", slug),
            description=p.get("description", ""),
            group=p.get("group", ""),
            color=p.get("color", ""),
            enabled=bool(p.get("enabled", True)),
            options={k: v for k, v in p.items() if k not in known},
        )
    groups = []
    for g in raw.get("groups", []):
        members = [slug for slug, p in products.items() if p.group == g["id"]]
        groups.append(Group(g["id"], g["title"], members, g.get("color", ""), g.get("description", "")))
    group_ids = {g.id for g in groups}
    for p in products.values():
        if p.group and p.group not in group_ids:
            raise ValueError(f"product {p.slug!r} names unknown group {p.group!r}")
    lic = raw.get("license", {}) or {}
    tax = brain.get("taxonomy")
    return BrainConfig(
        path=path.resolve(),
        name=brain.get("name", "docsbrain"),
        title=brain.get("title", "Docs brain"),
        description=brain.get("description", ""),
        repo=up["repo"],
        ref=up.get("ref", "main"),
        site=up["site"].rstrip("/"),
        raw_base=up.get("raw", ""),
        adapter=adapter.get("name", ""),
        adapter_options=adapter.get("options", {}) or {},
        license=License(lic.get("name", ""), lic.get("url", ""), lic.get("holder", ""), lic.get("notice", "")),
        groups=groups,
        products=products,
        taxonomy_path=(path.parent / tax).resolve() if tax else None,
        clone_dir=up.get("clone_dir", ""),
        obsidian_legacy_names=list((raw.get("obsidian") or {}).get("legacy_names", []) or []),
    )

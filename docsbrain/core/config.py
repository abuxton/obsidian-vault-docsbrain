"""Load and validate a brain config (``config/brain.yaml``).

A brain config says where the docs come from, which adapter reads them,
which products to import and how to label them. Everything that is specific
to one docs source lives in this file or in the adapter, never in the core.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field, replace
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
    image: str = ""  # graph image for the product hub (see Images)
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
class Images:
    """Product images (logos) shown on product hubs and, with a graph plugin such as Extended
    Graph, as the hub's node in the graph (``obsidian.images`` in brain.yaml).

    A product's ``image`` names a file inside ``archive`` when one is set (a ZIP: an https URL
    downloaded once into the cache, or a path relative to the brain repository), otherwise an https URL or a path relative to the brain repository.
    Images are copied into ``folder`` in the vault and the hub gets ``property: [[file]]``.
    """

    property: str = "image"
    folder: str = "_assets/images"
    archive: str = ""


@dataclass
class Plugin:
    """An Obsidian community plugin the vault suggests (``obsidian.plugins`` in brain.yaml).
    ``docsbrain plugins -y`` downloads it from the GitHub release and writes ``settings`` to
    its data.json when the vault has none yet."""

    id: str
    repo: str  # GitHub owner/name
    version: str = ""  # release tag; empty: latest
    settings: dict = field(default_factory=dict)
    description: str = ""
    hub_only: bool = False  # install only into the hub vault (when the brain has one)


@dataclass
class Vault:
    """One Obsidian vault built from part of the brain's products.

    A brain without ``vaults:`` builds every product into one vault. With
    ``vaults:``, each vault gets the listed products as notes, its own Home,
    colours and Obsidian entry, and links to the docs of ``links`` products
    (which it does not import). Links to pages that live in another vault open
    that vault in Obsidian.
    """

    id: str
    title: str
    folder: str  # vault folder name, also its name in Obsidian
    products: list[str]
    description: str = ""
    links: list[str] = field(default_factory=list)  # products shown as links to the site only
    links_heading: str = "More documentation on the web"
    hub_color: str = ""  # graph colour of hub notes in this vault (default: obsidian.hub_color)


@dataclass
class Hub:
    """A small top-level vault with one note per vault of the brain (``hub:`` in brain.yaml).
    Each note carries its first product's image, so with a graph plugin the hub's graph shows
    one logo per vault, and links to open that vault in Obsidian. Needs ``vaults:``."""

    title: str
    folder: str
    description: str = ""
    graph: dict | None = None  # graph.json settings for the hub (default: obsidian.graph)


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
    vaults: dict[str, Vault] = field(default_factory=dict)  # empty: one vault with every product
    vault: Vault | None = None  # set on the per-vault view from for_vault()
    max_code_line: int = 1000  # longer lines inside code blocks are cut (0: never)
    template: Path | None = None  # hand-written files copied into every vault (obsidian.template)
    images: Images | None = None  # product images (obsidian.images)
    plugins: list[Plugin] = field(default_factory=list)  # suggested community plugins (obsidian.plugins)
    graph: dict = field(default_factory=dict)  # Obsidian graph.json settings, e.g. forces (obsidian.graph)
    hub_color: str = ""  # graph colour of hub notes (obsidian.hub_color; default white)
    hub: Hub | None = None  # top-level vault linking the vaults (hub:)
    adapter_module: str = ""  # "package.module:Class" of an adapter the brain repository provides
    adapter_path: Path | None = None  # folder put on sys.path to import adapter_module
    out: Path | None = None  # vault folder (brain.out; default <repo>/brain)
    snippets: list[Path] = field(default_factory=list)  # CSS files enabled as snippets (obsidian.snippets)
    color_groups: list[dict] = field(default_factory=list)  # graph colour groups (obsidian.color_groups)

    @property
    def root(self) -> Path:
        """Folder that relative paths in the config are relative to (the repo)."""
        return self.path.parent.parent

    def enabled_products(self, only: set[str] | None = None) -> list[Product]:
        return [p for p in self.products.values() if p.enabled and (not only or p.slug in only)]

    def group_of(self, slug: str) -> Group | None:
        return next((g for g in self.groups if slug in g.products), None)

    def vault_products(self) -> set[str]:
        """Products imported into at least one vault (every product when there are no vaults)."""
        if not self.vaults:
            return set(self.products)
        return {s for v in self.vaults.values() for s in v.products}

    def for_vault(self, vault_id: str) -> BrainConfig:
        """This config narrowed to one vault: its products, groups, title and description."""
        v = self.vaults[vault_id]
        keep = set(v.products)
        products = {s: p for s, p in self.products.items() if s in keep}
        groups = [replace(g, products=[s for s in g.products if s in keep]) for g in self.groups]
        return replace(self, title=v.title, description=v.description or self.description,
                       products=products, groups=[g for g in groups if g.products], vault=v)


def load_config(path: Path | None = None) -> BrainConfig:
    path = path or find_root() / CONFIG_NAME
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    brain = raw.get("brain", {})
    up = raw.get("upstream") or {}
    adapter = raw.get("adapter", {}) or {}
    products: dict[str, Product] = {}
    for slug, p in (raw.get("products") or {}).items():
        p = p or {}
        known = {"title", "description", "group", "color", "enabled", "image"}
        products[slug] = Product(
            slug=slug,
            title=p.get("title", slug),
            description=p.get("description", ""),
            group=p.get("group", ""),
            color=p.get("color", ""),
            enabled=bool(p.get("enabled", True)),
            image=str(p.get("image", "") or ""),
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
    vaults: dict[str, Vault] = {}
    for vid, v in (raw.get("vaults") or {}).items():
        v = v or {}
        listed = list(v.get("products", [])) + list(v.get("links", []))
        missing = [s for s in listed if s not in products]
        if missing:
            raise ValueError(f"vault {vid!r} names unknown product(s): {', '.join(missing)}")
        vaults[vid] = Vault(vid, v.get("title", vid), v.get("folder", vid), list(v.get("products", [])),
                            v.get("description", ""), list(v.get("links", [])),
                            v.get("links_heading", "More documentation on the web"), v.get("hub_color", ""))
    notes = raw.get("notes", {}) or {}
    obs = raw.get("obsidian", {}) or {}
    tax = brain.get("taxonomy")
    images = None
    if obs.get("images") is not None:
        im = obs.get("images") or {}
        images = Images(im.get("property", "image"), str(im.get("folder", "_assets/images")).strip("/"),
                        im.get("archive", ""))
    plugins = []
    for pid, pl in (obs.get("plugins") or {}).items():
        pl = pl or {}
        if not pl.get("repo"):
            raise ValueError(f"plugin {pid!r} needs repo: owner/name")
        plugins.append(Plugin(pid, pl["repo"], str(pl.get("version", "") or ""), dict(pl.get("settings") or {}),
                              pl.get("description", ""), bool(pl.get("hub_only", False))))
    hub = None
    if raw.get("hub"):
        h = raw["hub"]
        if not vaults:
            raise ValueError("hub: needs vaults: to link to")
        hub = Hub(h.get("title", "Hub"), h.get("folder", "hub"), h.get("description", ""),
                  dict(h["graph"]) if h.get("graph") is not None else None)
    return BrainConfig(
        path=path.resolve(),
        name=brain.get("name", "docsbrain"),
        title=brain.get("title", "Docs brain"),
        description=brain.get("description", ""),
        repo=up.get("repo", ""),
        ref=up.get("ref", "main"),
        site=up.get("site", "").rstrip("/"),
        raw_base=up.get("raw", ""),
        adapter=adapter.get("name", ""),
        adapter_options=adapter.get("options", {}) or {},
        license=License(lic.get("name", ""), lic.get("url", ""), lic.get("holder", ""), lic.get("notice", "")),
        groups=groups,
        products=products,
        taxonomy_path=(path.parent / tax).resolve() if tax else None,
        clone_dir=up.get("clone_dir", ""),
        obsidian_legacy_names=list((raw.get("obsidian") or {}).get("legacy_names", []) or []),
        vaults=vaults,
        max_code_line=int(notes.get("max_code_line", 1000)),
        template=(path.parent.parent / obs["template"]).resolve() if obs.get("template") else None,
        graph=dict(obs.get("graph") or {}),
        hub_color=obs.get("hub_color", ""),
        images=images,
        plugins=plugins,
        hub=hub,
        adapter_module=adapter.get("module", ""),
        adapter_path=(path.parent.parent / adapter["path"]).resolve() if adapter.get("path") else None,
        out=(path.parent.parent / brain["out"]).resolve() if brain.get("out") else None,
        snippets=[(path.parent.parent / s).resolve() for s in obs.get("snippets") or []],
        color_groups=[color_group(g) for g in obs.get("color_groups") or []],
    )


def color_group(raw: dict) -> dict:
    """One graph colour group from brain.yaml: ``color`` (hex) and any of ``query`` (an Obsidian
    search), ``tag``, ``tags`` and ``path``, joined with OR. Returns ``{"query", "color"}``."""
    parts = []
    if raw.get("tag"):
        parts.append(f"tag:#{raw['tag'].lstrip('#')}")
    parts += [f"tag:#{t.lstrip('#')}" for t in raw.get("tags") or []]
    if raw.get("path"):
        parts.append(f'path:"{raw["path"]}"')
    if raw.get("query"):
        parts.append(raw["query"])
    color = str(raw.get("color", "")).lstrip("#")
    if not parts or not re.fullmatch(r"[0-9A-Fa-f]{6}", color):
        raise ValueError(f"colour group {raw!r} needs color: '#RRGGBB' and a query, tag, tags or path")
    return {"query": " OR ".join(parts), "color": "#" + color.upper()}

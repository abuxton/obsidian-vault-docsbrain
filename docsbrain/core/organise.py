"""Organise the brain: page types, editions, colours and Obsidian settings.

Runs inside every build, driven by the taxonomy file the brain config names
(``config/taxonomy.yaml``), so the organisation is regenerated with the
content and never maintained by hand.

* every note gets a ``type`` (first matching rule) and a ``type/<id>`` tag;
* optional ``edition`` tags from product lists or URL patterns;
* product colours: a product's own colour, or its group's colour, a shade
  lighter for each further product in the group, so families stay together;
* Obsidian: graph colour groups, a CSS snippet for folders and tag pills, and
  graph defaults (tags shown) applied once so later changes in Obsidian stick.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from .config import BrainConfig

GRAPH_DEFAULTS = {"showTags": True, "hideUnresolved": True}
GRAPH_DEFAULTS_VERSION = 1


@dataclass
class TypeRule:
    id: str
    title: str
    regex: re.Pattern
    color: str = ""


@dataclass
class Edition:
    id: str
    title: str
    description: str = ""
    color: str = ""
    products: set[str] = field(default_factory=set)
    regex: re.Pattern | None = None


@dataclass
class Taxonomy:
    types: list[TypeRule]
    editions: list[Edition] = field(default_factory=list)
    related: dict[str, list[str]] = field(default_factory=dict)
    family_step: float = 0.12  # how much lighter each further product in a group is
    family_max: float = 0.6

    def type_title(self, type_id: str) -> str:
        return next((t.title for t in self.types if t.id == type_id), type_id)


def load_taxonomy(path: Path | None) -> Taxonomy:
    if path is None or not path.is_file():
        return Taxonomy(types=[TypeRule("page", "Pages", re.compile(""))])
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    types = [TypeRule(t["id"], t["title"], re.compile(t.get("match", "")), t.get("color", ""))
             for t in raw.get("types", [])]
    if not types:
        types = [TypeRule("page", "Pages", re.compile(""))]
    editions = [
        Edition(e["id"], e["title"], e.get("description", ""), e.get("color", ""),
                set(e.get("products", [])), re.compile(e["match"]) if e.get("match") else None)
        for e in raw.get("editions", [])
    ]
    colors = raw.get("colors", {}) or {}
    return Taxonomy(
        types=types,
        editions=editions,
        related={k: list(v) for k, v in (raw.get("related") or {}).items()},
        family_step=float(colors.get("family_step", 0.12)),
        family_max=float(colors.get("family_max", 0.6)),
    )


def lighten(hex_color: str, amount: float) -> str:
    """Mix a ``#RRGGBB`` colour with white; ``amount`` 0 keeps it, 1 is white."""
    h = hex_color.lstrip("#")
    rgb = [int(h[i:i + 2], 16) for i in (0, 2, 4)]
    return "#" + "".join(f"{round(c + (255 - c) * amount):02X}" for c in rgb)


def classify(slug: str, taxonomy: Taxonomy) -> str:
    """Type id for a page, from its path below the product (``reference/command/find``)."""
    path = "/" + slug.strip("/")
    for rule in taxonomy.types:
        if rule.regex.search(path):
            return rule.id
    return taxonomy.types[-1].id


class Organiser:
    def __init__(self, config: BrainConfig, taxonomy: Taxonomy):
        self.config = config
        self.tax = taxonomy
        self.colors = self._product_colors()

    def _product_colors(self) -> dict[str, str]:
        colors: dict[str, str] = {}
        for g in self.config.groups:
            members = [s for s in g.products if self.config.products[s].enabled]
            for i, slug in enumerate(members):
                own = self.config.products[slug].color
                if own:
                    colors[slug] = own
                elif g.color:
                    colors[slug] = lighten(g.color, min(i * self.tax.family_step, self.tax.family_max))
        for slug, p in self.config.products.items():
            if slug not in colors and p.color:
                colors[slug] = p.color
        return colors

    def note_fields(self, product: str, slug: str, url: str) -> dict:
        editions = [e.id for e in self.tax.editions
                    if product in e.products or (e.regex is not None and e.regex.search(url))]
        return {"type": classify(slug, self.tax), "edition": editions}

    # -- obsidian config --------------------------------------------------
    def write_obsidian(self, out: Path) -> list[str]:
        """Merge colour settings into .obsidian; returns files written (vault-relative)."""
        name = self.config.name
        cfg = out / ".obsidian"
        cfg.mkdir(parents=True, exist_ok=True)
        written = []

        graph_path = cfg / "graph.json"
        graph = _read_json(graph_path)
        groups = [{"query": "tag:#hub", "color": _rgb("#FFFFFF")}]
        groups += [{"query": f"tag:#product/{slug}", "color": _rgb(c)} for slug, c in self.colors.items()]
        graph["colorGroups"] = groups
        state_path = cfg / f"{name}.json"
        state = _read_json(state_path)
        if state.get("graphDefaultsVersion", 0) < GRAPH_DEFAULTS_VERSION:
            graph.update(GRAPH_DEFAULTS)
            state["graphDefaultsVersion"] = GRAPH_DEFAULTS_VERSION
            state_path.write_text(json.dumps(state, indent=2) + "\n")
        written.append(f".obsidian/{name}.json")
        graph_path.write_text(json.dumps(graph, indent=2) + "\n")
        written.append(".obsidian/graph.json")

        snippets = cfg / "snippets"
        snippets.mkdir(exist_ok=True)
        (snippets / f"{name}.css").write_text(self.css())
        written.append(f".obsidian/snippets/{name}.css")

        appearance_path = cfg / "appearance.json"
        appearance = _read_json(appearance_path)
        enabled = appearance.setdefault("enabledCssSnippets", [])
        if name not in enabled:
            enabled.append(name)
        appearance_path.write_text(json.dumps(appearance, indent=2) + "\n")
        written.append(".obsidian/appearance.json")
        return written

    def css(self) -> str:
        lines = [
            f"/* Generated by docsbrain for {self.config.name}. Do not edit; rebuild instead. */",
            "",
            "/* Product folders in the file explorer */",
        ]
        for slug, color in self.colors.items():
            lines += [
                f'.nav-folder-title[data-path="{slug}"], .nav-folder-title[data-path^="{slug}/"] {{',
                f"  color: {color};",
                "}",
                f'.nav-folder-title[data-path="{slug}"] {{ font-weight: 600; border-left: 3px solid {color}; }}',
            ]
        lines += ["", "/* Tags: products, types and editions */"]
        tag_colors = [("product", self.colors),
                      ("type", {t.id: t.color for t in self.tax.types if t.color}),
                      ("edition", {e.id: e.color for e in self.tax.editions if e.color})]
        for prefix, colors in tag_colors:
            for key, color in colors.items():
                lines += [
                    (f'a.tag[href="#{prefix}/{key}"], '
                     f'.multi-select-pill[data-tag="{prefix}/{key}"] {{'),
                    f"  background-color: color-mix(in srgb, {color} 22%, transparent);",
                    f"  color: {color};",
                    f"  border: 1px solid color-mix(in srgb, {color} 55%, transparent);",
                    "}",
                ]
        lines += ["", "/* Hub folder */", '.nav-folder-title[data-path="_hubs"] { font-weight: 700; }', ""]
        return "\n".join(lines) + "\n"


def _rgb(hex_color: str) -> dict:
    return {"a": 1, "rgb": int(hex_color.lstrip("#"), 16)}


def _read_json(path: Path) -> dict:
    try:
        data = json.loads(path.read_text())
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}

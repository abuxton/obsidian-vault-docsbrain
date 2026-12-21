"""The hub: a small top-level Obsidian vault that links every vault of a brain.

With ``vaults:`` a brain builds one Obsidian vault per entry. ``hub:`` adds one
more, holding a Home note and one note per vault. Each vault note carries the
image of the vault's first product that has one (``obsidian.images``), so a
graph plugin such as Extended Graph draws the hub's graph as one logo per
vault, and links to open that vault in Obsidian. Vault notes link to each other
following ``related:`` in the taxonomy, so the graph shows how products relate.

The hub has no docs pages and needs no upstream data; it is rewritten on every
full build.
"""

from __future__ import annotations

import json
from pathlib import Path

from .build import safe_name, to_yaml, wikilink
from .config import BrainConfig, Vault
from .images import write as write_images
from .links import obsidian_link
from .organise import Organiser, Taxonomy, _read_json

GRAPH_DEFAULTS = {"showTags": False, "showAttachments": False, "showOrphans": True}


def vault_note(v: Vault) -> str:
    return safe_name(v.title)


def vault_link(v: Vault) -> str:
    note = vault_note(v)
    return f"[[{note}]]" if note == v.title else wikilink(note, v.title)


def write_hub(config: BrainConfig, out: Path, taxonomy: Taxonomy,
              images: dict[str, tuple[str, bytes]]) -> list[str]:
    """Write the hub vault into ``out``; returns vault-relative files written."""
    hub = config.hub
    assert hub is not None
    written: list[str] = []

    def put(rel: str, text: str) -> None:
        path = out / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        if not path.is_file() or path.read_text(encoding="utf-8") != text:
            path.write_text(text, encoding="utf-8")
        written.append(rel)

    vaults = list(config.vaults.values())
    home_of: dict[str, Vault] = {}  # product -> first vault that imports it
    for v in vaults:
        for slug in v.products:
            home_of.setdefault(slug, v)
    used_images = {}
    for v in vaults:
        slug = next((s for s in v.products if s in images), None)
        products = [config.products[s] for s in v.products if s in config.products]
        fm = {
            "title": v.title,
            "type": "vault",
            "vault": v.folder,
            "products": [p.slug for p in products],
            "up": "[[Home]]",
            "tags": [f"product/{p.slug}" for p in products],
        }
        if slug and config.images:
            used_images[slug] = images[slug]
            fm[config.images.property] = f"[[{images[slug][0]}]]"
        related = []
        for p in products:
            for other in taxonomy.related.get(p.slug, []):
                ov = home_of.get(other)
                if ov and ov.id != v.id and ov not in related:
                    related.append(ov)
        lines = ["---", to_yaml(fm), "---", "", f"# {v.title}", ""]
        desc = v.description or "; ".join(p.description for p in products if p.description)
        if desc:
            lines += [desc, ""]
        lines += [f"**[Open the {v.title} vault]({obsidian_link(v.folder, 'Home')})**", ""]
        if len(products) > 1:
            lines += ["Products: " + ", ".join(p.title for p in products), ""]
        if related:
            lines += ["## Related", ""] + [f"- {vault_link(r)}" for r in related] + [""]
        lines += ["Back to [[Home]].", ""]
        put(vault_note(v) + ".md", "\n".join(lines))

    home = ["---", to_yaml({"title": hub.title, "type": "home"}), "---", "", f"# {hub.title}", ""]
    if hub.description or config.description:
        home += [(hub.description or config.description).strip(), ""]
    home += ["Each note below stands for one vault; open it from the note.", ""]
    shown = set()
    for g in config.groups:
        members = [v for v in vaults if v.id not in shown and any(s in g.products for s in v.products)]
        if not members:
            continue
        home += [f"## {g.title}", ""]
        for v in members:
            home.append(f"- {vault_link(v)}: [open]({obsidian_link(v.folder, 'Home')})")
            shown.add(v.id)
        home.append("")
    rest = [v for v in vaults if v.id not in shown]
    if rest:
        home += ["## Other", ""] + [f"- {vault_link(v)}" for v in rest] + [""]
    put("Home.md", "\n".join(home))

    written += write_images(out, used_images)
    cfg_dir = out / ".obsidian"
    fresh = not (cfg_dir / "graph.json").is_file()
    written += Organiser(config, taxonomy).write_obsidian(out)
    if fresh:  # a small graph of logos: no tag or attachment nodes; later changes in Obsidian stick
        graph_path = cfg_dir / "graph.json"
        graph = _read_json(graph_path)
        graph.update(GRAPH_DEFAULTS)
        graph_path.write_text(json.dumps(graph, indent=2) + "\n")
    return written

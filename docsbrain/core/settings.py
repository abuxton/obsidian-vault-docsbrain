"""Obsidian settings every brain shares, whatever wrote its notes.

* graph settings (``obsidian.graph``): applied when they change, so tweaks made in Obsidian
  stick until the brain's settings change;
* graph colour groups: the brain's groups replace the ones the last build wrote, and groups
  added by hand in Obsidian are kept, first, so they win. When something (Obsidian Sync, an
  open Obsidian) dropped the brain's groups from ``graph.json``, the next build puts them back;
* CSS snippets (``obsidian.snippets``): copied into ``.obsidian/snippets/`` and enabled.

State lives in ``.obsidian/<brain name>.json`` next to Obsidian's own files.
"""

from __future__ import annotations

import json
import logging
import re
from pathlib import Path

log = logging.getLogger(__name__)


def read_json(path: Path) -> dict:
    try:
        data = json.loads(path.read_text())
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def rgb(hex_color: str) -> dict:
    return {"a": 1, "rgb": int(hex_color.lstrip("#"), 16)}


def norm_query(query: str | None) -> str:
    """Comparable form of a search: lower case, single spaces, no space after ``tag:`` etc."""
    q = re.sub(r"\s+", " ", query or "").strip().lower()
    return re.sub(r"\b(tag|path|file):\s+", r"\1:", q)


def apply_graph_settings(graph: dict, state: dict, wanted: dict) -> None:
    """Apply ``wanted`` graph.json keys when they differ from what the last build applied."""
    if not wanted:
        return
    key = json.dumps(wanted, sort_keys=True)
    if state.get("graphSettings") != key:
        graph.update(wanted)
        state["graphSettings"] = key


def merge_color_groups(graph: dict, state: dict, ours: list[dict]) -> int:
    """Replace the colour groups the last build wrote with ``ours`` (``{"query", "color"}``,
    colour as ``#RRGGBB``), keeping hand-made groups first. A hand-made group for the same
    search, or for one part of an OR search, counts as a copy and is replaced.
    Returns how many of the last build's groups had gone missing from graph.json."""
    groups = [{"query": g["query"], "color": rgb(g["color"])} for g in ours]
    before = {norm_query(q) for q in state.get("colorGroups", [])}
    now = {norm_query(g["query"]) for g in groups}
    mine = before | now | {part for q in now for part in q.split(" or ")}
    present = graph.get("colorGroups", [])
    users = [g for g in present if norm_query(g.get("query")) not in mine]
    missing = (before & now) - {norm_query(g.get("query")) for g in present}
    graph["colorGroups"] = users + groups
    state["colorGroups"] = [g["query"] for g in groups]
    return len(missing)


def install_snippets(cfg_dir: Path, snippets: list[Path], appearance: dict) -> list[str]:
    """Copy CSS files into ``.obsidian/snippets/`` and enable them; returns vault-relative paths."""
    written = []
    if not snippets:
        return written
    folder = cfg_dir / "snippets"
    folder.mkdir(parents=True, exist_ok=True)
    enabled = appearance.setdefault("enabledCssSnippets", [])
    for src in snippets:
        if not src.is_file():
            log.warning("CSS snippet %s not found", src)
            continue
        dest = folder / src.name
        if not dest.exists() or dest.read_bytes() != src.read_bytes():
            dest.write_bytes(src.read_bytes())
        written.append(f".obsidian/snippets/{src.name}")
        if src.stem not in enabled:
            enabled.append(src.stem)
    return written


def write_vault_settings(name: str, out: Path, graph_settings: dict, color_groups: list[dict],
                         snippets: list[Path]) -> list[str]:
    """The Obsidian side of a vault a ``VaultAdapter`` wrote; returns files written."""
    cfg = out / ".obsidian"
    cfg.mkdir(parents=True, exist_ok=True)
    graph_path, state_path, appearance_path = cfg / "graph.json", cfg / f"{name}.json", cfg / "appearance.json"
    graph, state, appearance = read_json(graph_path), read_json(state_path), read_json(appearance_path)
    apply_graph_settings(graph, state, graph_settings)
    missing = merge_color_groups(graph, state, color_groups)
    if missing:
        log.warning("Restored %d graph colour group(s) missing from .obsidian/graph.json (Obsidian Sync or an "
                    "open Obsidian replaced it); reload Obsidian to see them", missing)
    written = install_snippets(cfg, snippets, appearance)
    for path, data in ((graph_path, graph), (state_path, state), (appearance_path, appearance)):
        text = json.dumps(data, indent=2) + "\n"
        if not path.exists() or path.read_text() != text:
            path.write_text(text)
        written.append(f".obsidian/{path.name}")
    return written

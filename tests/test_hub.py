import json
from pathlib import Path

import pytest

from docsbrain.core.config import load_config
from docsbrain.core.hub import write_hub
from docsbrain.core.organise import load_taxonomy

CONFIG = """
brain: {name: demo-brain, title: Demo, taxonomy: taxonomy.yaml}
upstream: {repo: https://example.com/docs.git, site: https://docs.example.com}
obsidian:
  images: {folder: _assets/logos}
groups:
  - {id: sec, title: Security}
  - {id: infra, title: Infrastructure}
products:
  alpha: {title: Alpha, group: sec, color: '#FFCF25', description: Secrets., image: logos/alpha.svg}
  beta: {title: Beta Scan, group: sec, color: '#FFB000'}
  gamma: {title: Gamma, group: infra, color: '#7B42BC'}
vaults:
  alpha: {title: Example Alpha, folder: ex-alpha, products: [alpha]}
  beta: {title: Beta Scan, folder: ex-beta, products: [beta]}
  gamma: {title: Gamma, folder: ex-gamma, products: [gamma]}
hub:
  title: Docs hub
  folder: ex-hub
"""
TAXONOMY = """
types: [{id: guides, title: Guides, match: .}]
related:
  alpha: [beta, gamma]
"""


@pytest.fixture
def config(tmp_path: Path):
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "brain.yaml").write_text(CONFIG)
    (tmp_path / "config" / "taxonomy.yaml").write_text(TAXONOMY)
    return load_config(tmp_path / "config" / "brain.yaml")


def test_hub_needs_vaults(tmp_path):
    (tmp_path / "config").mkdir()
    path = tmp_path / "config" / "brain.yaml"
    path.write_text(CONFIG.split("vaults:")[0] + "hub: {title: H, folder: h}\n")
    with pytest.raises(ValueError):
        load_config(path)


def test_hub_writes_one_logo_note_per_vault(config, tmp_path):
    out = tmp_path / "hub"
    images = {"alpha": ("_assets/logos/alpha.svg", b"<svg/>")}
    files = write_hub(config, out, load_taxonomy(config.taxonomy_path), images)
    vault_note = (out / "Example Alpha.md").read_text()
    assert "image: '[[_assets/logos/alpha.svg]]'" in vault_note
    assert "obsidian://open?vault=ex-alpha&file=Home" in vault_note
    assert "[[Beta Scan]]" in vault_note and "[[Gamma]]" in vault_note
    assert "image:" not in (out / "Gamma.md").read_text()
    home = (out / "Home.md").read_text()
    assert home.index("## Security") < home.index("## Infrastructure")
    assert "[[Example Alpha]]" in home
    assert (out / "_assets/logos/alpha.svg").read_bytes() == b"<svg/>"
    graph = json.loads((out / ".obsidian" / "graph.json").read_text())
    assert graph["showTags"] is False and graph["showAttachments"] is False
    assert "Home.md" in files
    # a later build keeps graph settings changed in Obsidian
    graph["showTags"] = True
    (out / ".obsidian" / "graph.json").write_text(json.dumps(graph))
    write_hub(config, out, load_taxonomy(config.taxonomy_path), images)
    assert json.loads((out / ".obsidian" / "graph.json").read_text())["showTags"] is True


def test_graph_settings_apply_when_changed(tmp_path):
    from docsbrain.core.organise import Organiser

    (tmp_path / "config").mkdir()
    cfg_path = tmp_path / "config" / "brain.yaml"
    (tmp_path / "config" / "taxonomy.yaml").write_text(TAXONOMY)
    cfg_path.write_text(CONFIG.replace("  images: {folder: _assets/logos}\n",
                                       "  images: {folder: _assets/logos}\n  graph: {repelStrength: 18}\n")
                        + "  graph: {nodeSizeMultiplier: 2}\n")
    config = load_config(cfg_path)
    assert config.graph == {"repelStrength": 18} and config.hub.graph == {"nodeSizeMultiplier": 2}
    tax = load_taxonomy(config.taxonomy_path)
    out = tmp_path / "v"
    graph_file = out / ".obsidian" / "graph.json"
    Organiser(config, tax).write_obsidian(out)
    assert json.loads(graph_file.read_text())["repelStrength"] == 18
    g = json.loads(graph_file.read_text())
    g["repelStrength"] = 5  # changed in Obsidian: kept while the brain's settings stay the same
    graph_file.write_text(json.dumps(g))
    Organiser(config, tax).write_obsidian(out)
    assert json.loads(graph_file.read_text())["repelStrength"] == 5
    config.graph = {"repelStrength": 25}
    Organiser(config, tax).write_obsidian(out)
    assert json.loads(graph_file.read_text())["repelStrength"] == 25
    hub = tmp_path / "hub"
    write_hub(config, hub, tax, {})
    hg = json.loads((hub / ".obsidian" / "graph.json").read_text())
    assert hg["nodeSizeMultiplier"] == 2 and hg["showTags"] is False and "repelStrength" not in hg


def test_collection_vault_colours_other_products(tmp_path):
    """A vault that holds only a collection product still tags and colours its pages by the
    products they cover, and a vault can colour its hubs."""
    from docsbrain.core.organise import Organiser

    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "brain.yaml").write_text(
        CONFIG.replace("  gamma: {title: Gamma, group: infra, color: '#7B42BC'}",
                       "  gamma: {title: Gamma, group: infra, color: '#7B42BC'}\n"
                       "  guides: {title: Guides, group: infra, color: '#14B8A6'}")
        .replace("  gamma: {title: Gamma, folder: ex-gamma, products: [gamma]}",
                 "  gamma: {title: Gamma, folder: ex-gamma, products: [gamma]}\n"
                 "  guides: {title: Guides, folder: ex-guides, products: [guides], hub_color: '#4B5563'}"))
    (tmp_path / "config" / "taxonomy.yaml").write_text(
        TAXONOMY + "collections:\n- {id: g, product: guides, title: Guides, lighten: 0}\n")
    brain = load_config(tmp_path / "config" / "brain.yaml")
    org = Organiser(brain.for_vault("guides"), load_taxonomy(brain.taxonomy_path), brain)
    assert org.note_fields("guides", "alpha-setup", "/guides/alpha-setup")["about"] == ("g", "alpha")
    org.write_obsidian(tmp_path / "v")
    groups = json.loads((tmp_path / "v" / ".obsidian" / "graph.json").read_text())["colorGroups"]
    assert groups[0] == {"query": "tag:#hub", "color": {"a": 1, "rgb": 0x4B5563}}
    assert {"query": "tag:#g/alpha", "color": {"a": 1, "rgb": 0xFFCF25}} in groups

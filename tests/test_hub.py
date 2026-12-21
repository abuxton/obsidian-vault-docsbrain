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
  vault: {title: Vault, group: sec, color: '#FFCF25', description: Secrets., image: logos/vault.svg}
  radar: {title: Vault Radar, group: sec, color: '#FFB000'}
  terraform: {title: Terraform, group: infra, color: '#7B42BC'}
vaults:
  vault: {title: HashiCorp Vault, folder: hc-vault, products: [vault]}
  radar: {title: Vault Radar, folder: hc-radar, products: [radar]}
  terraform: {title: Terraform, folder: hc-terraform, products: [terraform]}
hub:
  title: Docs hub
  folder: hc-hub
"""
TAXONOMY = """
types: [{id: guides, title: Guides, match: .}]
related:
  vault: [radar, terraform]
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
    images = {"vault": ("_assets/logos/vault.svg", b"<svg/>")}
    files = write_hub(config, out, load_taxonomy(config.taxonomy_path), images)
    vault_note = (out / "HashiCorp Vault.md").read_text()
    assert "image: '[[_assets/logos/vault.svg]]'" in vault_note
    assert "obsidian://open?vault=hc-vault&file=Home" in vault_note
    assert "[[Vault Radar]]" in vault_note and "[[Terraform]]" in vault_note
    assert "image:" not in (out / "Terraform.md").read_text()
    home = (out / "Home.md").read_text()
    assert home.index("## Security") < home.index("## Infrastructure")
    assert "[[HashiCorp Vault]]" in home
    assert (out / "_assets/logos/vault.svg").read_bytes() == b"<svg/>"
    graph = json.loads((out / ".obsidian" / "graph.json").read_text())
    assert graph["showTags"] is False and graph["showAttachments"] is False
    assert "Home.md" in files
    # a later build keeps graph settings changed in Obsidian
    graph["showTags"] = True
    (out / ".obsidian" / "graph.json").write_text(json.dumps(graph))
    write_hub(config, out, load_taxonomy(config.taxonomy_path), images)
    assert json.loads((out / ".obsidian" / "graph.json").read_text())["showTags"] is True

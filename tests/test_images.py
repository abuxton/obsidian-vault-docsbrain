import json
import urllib.error
import zipfile
from pathlib import Path

from docsbrain.core import images
from docsbrain.core.config import load_config
from docsbrain.core.plugins import install

CONFIG = """
brain: {name: t}
upstream: {repo: https://example.com/r.git, site: https://example.com}
obsidian:
  images: {property: image, folder: _assets/logos, archive: logos.zip}
  plugins:
    extended-graph:
      repo: someone/obsidian-extended-graph
      version: 1.0.0
      settings: {imageProperties: [image]}
groups: [{id: g, title: G}]
products:
  alpha: {title: Alpha, group: g, image: Logos/Alpha-LogoMark.svg}
  beta: {title: Beta, group: g, image: Logos/missing.svg}
  gamma: {title: Gamma, group: g}
"""


def _brain(tmp_path: Path) -> Path:
    (tmp_path / "config").mkdir()
    cfg = tmp_path / "config" / "brain.yaml"
    cfg.write_text(CONFIG)
    with zipfile.ZipFile(tmp_path / "logos.zip", "w") as z:
        z.writestr("Logos/Alpha-LogoMark.svg", "<svg/>")
    return cfg


def test_images_and_plugins_load(tmp_path):
    cfg = load_config(_brain(tmp_path))
    assert cfg.images.folder == "_assets/logos" and cfg.images.property == "image"
    assert cfg.products["alpha"].image == "Logos/Alpha-LogoMark.svg"
    assert "image" not in cfg.products["alpha"].options
    assert cfg.plugins[0].id == "extended-graph" and cfg.plugins[0].version == "1.0.0"


def test_collect_reads_archive_and_warns_on_missing(tmp_path):
    cfg = load_config(_brain(tmp_path))
    warnings: list[str] = []
    got = images.collect(cfg, tmp_path / "cache", offline=True, warnings=warnings)
    assert got == {"alpha": ("_assets/logos/alpha.svg", b"<svg/>")}
    assert any("beta" in w for w in warnings)
    out = tmp_path / "vault"
    assert images.write(out, got) == ["_assets/logos/alpha.svg"]
    assert (out / "_assets/logos/alpha.svg").read_bytes() == b"<svg/>"


def test_no_images_section_means_no_images(tmp_path):
    cfg = _brain(tmp_path)
    cfg.write_text(CONFIG.replace("  images: {property: image, folder: _assets/logos, archive: logos.zip}\n", ""))
    assert images.collect(load_config(cfg), tmp_path / "cache", offline=True) == {}


def test_install_plugin_keeps_existing_settings(tmp_path):
    cfg = load_config(_brain(tmp_path))
    vault = tmp_path / "vault"
    (vault / ".obsidian").mkdir(parents=True)
    (vault / ".obsidian" / "community-plugins.json").write_text('["other"]')

    def fetch(url):
        if url.endswith("styles.css"):
            raise urllib.error.HTTPError(url, 404, "nf", None, None)
        assert "/releases/download/1.0.0/" in url
        return b'{"id": "extended-graph", "version": "1.0.0"}' if url.endswith("manifest.json") else b"js"

    assert install(cfg.plugins, vault, fetch=fetch) == 0
    plug = vault / ".obsidian" / "plugins" / "extended-graph"
    assert (plug / "main.js").read_bytes() == b"js" and not (plug / "styles.css").exists()
    assert json.loads((plug / "data.json").read_text()) == {"imageProperties": ["image"]}
    assert json.loads((vault / ".obsidian" / "community-plugins.json").read_text()) == ["other", "extended-graph"]
    (plug / "data.json").write_text('{"mine": true}')
    assert install(cfg.plugins, vault, fetch=fetch) == 0
    assert json.loads((plug / "data.json").read_text()) == {"mine": True}
    assert json.loads((vault / ".obsidian" / "community-plugins.json").read_text()) == ["other", "extended-graph"]


def test_install_rejects_wrong_manifest(tmp_path):
    cfg = load_config(_brain(tmp_path))
    vault = tmp_path / "vault"
    vault.mkdir()
    assert install(cfg.plugins, vault, fetch=lambda url: b'{"id": "evil"}') == 1
    assert not (vault / ".obsidian" / "plugins" / "extended-graph").exists()

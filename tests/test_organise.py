from pathlib import Path

from docsbrain.core.config import load_config
from docsbrain.core.organise import Organiser, classify, lighten, load_taxonomy

ROOT = Path(__file__).resolve().parent / "fixtures"  # an example brain (the MongoDB one)


def test_repo_config_and_taxonomy_load():
    cfg = load_config(ROOT / "config" / "brain.yaml")
    assert cfg.adapter == "snooty" and "manual" in cfg.products
    assert cfg.license.name.startswith("CC BY-NC-SA")
    tax = load_taxonomy(cfg.taxonomy_path)
    assert classify("reference/operator/aggregation/match", tax) == "operators"
    assert classify("release-notes/8.0", tax) == "release-notes"
    assert classify("core/data-modeling", tax) != "release-notes"


def test_family_colours_get_lighter(tmp_path: Path):
    cfg = load_config(ROOT / "config" / "brain.yaml")
    org = Organiser(cfg, load_taxonomy(cfg.taxonomy_path))
    drivers = [s for s in cfg.groups[[g.id for g in cfg.groups].index("drivers")].products]
    first, second = org.colors[drivers[0]], org.colors[drivers[1]]
    assert first == "#FFC010" and second == lighten("#FFC010", 0.1)
    written = org.write_obsidian(tmp_path)
    assert ".obsidian/graph.json" in written
    assert (tmp_path / ".obsidian" / "snippets" / "mongodb-brain.css").is_file()


def test_lighten():
    assert lighten("#000000", 0.5) == "#808080"


def test_find_root_walks_up_to_the_brain_config(tmp_path):
    from docsbrain.core.config import find_root

    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "brain.yaml").write_text("brain: {name: x}\n")
    (tmp_path / "a" / "b").mkdir(parents=True)
    assert find_root(tmp_path / "a" / "b") == tmp_path.resolve()

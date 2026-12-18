"""Splitting a brain into several vaults, cross-vault links and long code lines."""

from pathlib import Path

import pytest

from docsbrain.core.build import cap_code_lines
from docsbrain.core.config import load_config
from docsbrain.core.links import Linker, Target, obsidian_link

CONFIG = """
brain: {name: demo-brain, title: Demo}
upstream: {repo: https://example.com/docs.git, site: https://docs.example.com}
adapter: {name: snooty}
groups:
  - {id: cloud, title: Cloud}
  - {id: server, title: Server}
  - {id: libs, title: Libraries}
products:
  cloud: {title: Cloud, group: cloud}
  cli: {title: Cloud CLI, group: cloud}
  manual: {title: Manual, group: server}
  shell: {title: Shell, group: server}
  node: {title: Node driver, group: libs}
vaults:
  cloud:
    title: Demo cloud
    folder: demo-cloud
    products: [cloud, cli, shell]
    links: [node]
  server:
    title: Demo server
    products: [manual, shell]
"""


@pytest.fixture
def config(tmp_path: Path):
    (tmp_path / "config").mkdir()
    path = tmp_path / "config" / "brain.yaml"
    path.write_text(CONFIG)
    return load_config(path)


def test_vaults_load(config):
    assert list(config.vaults) == ["cloud", "server"]
    cloud = config.vaults["cloud"]
    assert cloud.folder == "demo-cloud" and cloud.links == ["node"]
    assert config.vaults["server"].folder == "server"
    assert config.vault_products() == {"cloud", "cli", "manual", "shell"}


def test_for_vault_narrows_products_and_groups(config):
    view = config.for_vault("cloud")
    assert view.title == "Demo cloud"
    assert set(view.products) == {"cloud", "cli", "shell"}
    assert [(g.id, g.products) for g in view.groups] == [("cloud", ["cloud", "cli"]), ("server", ["shell"])]
    assert view.vault.id == "cloud"
    assert set(config.products) == {"cloud", "cli", "manual", "shell", "node"}  # the full config is unchanged


def test_unknown_vault_product_is_an_error(tmp_path: Path):
    (tmp_path / "config").mkdir()
    path = tmp_path / "config" / "brain.yaml"
    path.write_text(CONFIG.replace("links: [node]", "links: [nope]"))
    with pytest.raises(ValueError, match="nope"):
        load_config(path)


def test_links_to_other_vaults_open_obsidian():
    index = {
        "/docs/cloud/a": Target("cloud/a", {}),
        "/docs/manual/b": Target("manual/b", {"x": "X"}, vault="server"),
    }
    linker = Linker(index, {}, "https://docs.example.com")
    body = linker.rewrite_links("[A](/docs/cloud/a) and [B](/docs/manual/b#x) and [C](/docs/other)", "/docs/cloud/z",
                                None)
    assert "[[cloud/a|A]]" in body
    assert f"[B]({obsidian_link('server', 'manual/b')})" in body
    assert "[C](https://docs.example.com/docs/other)" in body
    assert linker.stats["other_vault"] == 1


def test_obsidian_link_is_encoded():
    assert obsidian_link("my vault", "a b/c") == "obsidian://open?vault=my%20vault&file=a%20b/c"


def test_long_code_lines_are_cut_but_prose_is_not():
    long = "x" * 50
    body = f"{long}\n\n```json\n{long}\nshort\n```\n\n> ```\n> {long}\n> ```\n{long}"
    out = cap_code_lines(body, 20).split("\n")
    assert out[0] == long and out[-1] == long
    assert out[3].startswith("x" * 10 + " … [40 more characters cut")
    assert out[4] == "short"
    assert "more characters cut" in out[8]


def test_fence_inside_code_is_content():
    body = "````md\n```js\n" + "y" * 30 + "\n```\n" + "z" * 30 + "\n````\n" + "w" * 30
    out = cap_code_lines(body, 20).split("\n")
    assert "cut" in out[2] and "cut" in out[4] and out[-1] == "w" * 30

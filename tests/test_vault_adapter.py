"""Adapters a brain repository brings itself, vault adapters and the shared Obsidian settings."""

import json
from pathlib import Path

import pytest

from docsbrain.adapters import VaultAdapter, get_adapter
from docsbrain.cli import main
from docsbrain.core.config import color_group, load_config
from docsbrain.core.settings import merge_color_groups, write_vault_settings

ADAPTER = '''
from pathlib import Path
from docsbrain.adapters import VaultAdapter


class BookAdapter(VaultAdapter):
    def build(self, out, fetch=True):
        (out / "Home.md").write_text("# Books\\n")
        (out / "ch1.md").write_text("---\\ntags: [chapter]\\n---\\n# One\\n")
        return {"notes": 2, "fetch": fetch}

    def status_lines(self):
        return ["  book: 1 chapter"]

    def color_groups(self, out):
        return [{"query": 'path:"ch1.md"', "color": "#112233"}]
'''

CONFIG = """
brain: {name: books, title: Books, out: output}
adapter: {module: "book_adapter:BookAdapter", path: adapters}
obsidian:
  graph: {repelStrength: 12}
  snippets: [config/books.css]
  color_groups:
    - {tag: chapter, color: "#AABBCC"}
    - {query: "file:Home", color: "D7263D"}
"""


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "brain.yaml").write_text(CONFIG)
    (tmp_path / "config" / "books.css").write_text("body { color: black; }\n")
    (tmp_path / "adapters").mkdir()
    (tmp_path / "adapters" / "book_adapter.py").write_text(ADAPTER)
    return tmp_path


def test_config_without_upstream(repo):
    cfg = load_config(repo / "config" / "brain.yaml")
    assert cfg.repo == "" and cfg.adapter_module == "book_adapter:BookAdapter"
    assert cfg.adapter_path == repo / "adapters"
    assert cfg.out == repo / "output"
    assert cfg.snippets == [repo / "config" / "books.css"]
    assert cfg.color_groups == [{"query": "tag:#chapter", "color": "#AABBCC"},
                                {"query": "file:Home", "color": "#D7263D"}]


def test_color_group_forms():
    assert color_group({"tags": ["a", "#b"], "path": "x/y.md", "color": "#010203"}) == {
        "query": 'tag:#a OR tag:#b OR path:"x/y.md"', "color": "#010203"}
    with pytest.raises(ValueError):
        color_group({"tag": "a"})
    with pytest.raises(ValueError):
        color_group({"color": "#010203"})


def test_module_adapter_loads(repo):
    cls = get_adapter("", "book_adapter:BookAdapter", repo / "adapters")
    assert issubclass(cls, VaultAdapter)
    with pytest.raises(SystemExit):
        get_adapter("", "book_adapter:Missing", repo / "adapters")
    with pytest.raises(SystemExit):
        get_adapter("", "no-colon", None)
    with pytest.raises(SystemExit, match="Unknown adapter"):
        get_adapter("nope")


def test_merge_keeps_hand_made_groups():
    graph = {"colorGroups": [{"query": "tag:#mine", "color": {"a": 1, "rgb": 1}},
                             {"query": "Tag: #chapter ", "color": {"a": 1, "rgb": 2}}]}
    state: dict = {}
    assert merge_color_groups(graph, state, [{"query": "tag:#chapter OR tag:#x", "color": "#000010"}]) == 0
    assert [g["query"] for g in graph["colorGroups"]] == ["tag:#mine", "tag:#chapter OR tag:#x"]
    # Obsidian Sync replaced graph.json: the brain's group is restored and reported
    graph = {"colorGroups": [{"query": "tag:#mine", "color": {"a": 1, "rgb": 1}}]}
    assert merge_color_groups(graph, state, [{"query": "tag:#chapter OR tag:#x", "color": "#000010"}]) == 1
    assert graph["colorGroups"][-1] == {"query": "tag:#chapter OR tag:#x", "color": {"a": 1, "rgb": 16}}


def test_graph_settings_stick_until_changed(tmp_path):
    write_vault_settings("b", tmp_path, {"repelStrength": 12}, [], [])
    graph_path = tmp_path / ".obsidian" / "graph.json"
    graph = json.loads(graph_path.read_text())
    graph["repelStrength"] = 3  # changed in Obsidian
    graph_path.write_text(json.dumps(graph))
    write_vault_settings("b", tmp_path, {"repelStrength": 12}, [], [])
    assert json.loads(graph_path.read_text())["repelStrength"] == 3
    write_vault_settings("b", tmp_path, {"repelStrength": 20}, [], [])
    assert json.loads(graph_path.read_text())["repelStrength"] == 20


def test_cli_builds_with_vault_adapter(repo, capsys):
    cfg = ["-c", str(repo / "config" / "brain.yaml"), "--cache", str(repo / ".cache")]
    assert main(["build", *cfg]) == 0
    out = repo / "output"
    assert (out / "ch1.md").is_file()
    obs = out / ".obsidian"
    groups = json.loads((obs / "graph.json").read_text())["colorGroups"]
    assert [g["query"] for g in groups] == ["tag:#chapter", "file:Home", 'path:"ch1.md"']
    assert json.loads((obs / "graph.json").read_text())["repelStrength"] == 12
    assert (obs / "snippets" / "books.css").is_file()
    assert "books" in json.loads((obs / "appearance.json").read_text())["enabledCssSnippets"]
    assert main(["status", *cfg]) == 0
    assert "book: 1 chapter" in capsys.readouterr().out
    assert main(["fetch", *cfg]) == 0
    # a second build keeps groups added by hand in Obsidian, ahead of the brain's
    graph = json.loads((obs / "graph.json").read_text())
    graph["colorGroups"].insert(0, {"query": "tag:#todo", "color": {"a": 1, "rgb": 5}})
    (obs / "graph.json").write_text(json.dumps(graph))
    assert main(["sync", *cfg]) == 0
    groups = json.loads((obs / "graph.json").read_text())["colorGroups"]
    assert [g["query"] for g in groups][:2] == ["tag:#todo", "tag:#chapter"] and len(groups) == 4

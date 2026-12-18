"""MDX adapter: versions, paths, redirects, link rules, study guides, tutorials, collections."""

import json
from pathlib import Path

import yaml

from docsbrain.adapters.mdx import MdxAdapter, load_redirects, note_path_for, url_for
from docsbrain.adapters.mdx.certifications import html_to_markdown
from docsbrain.adapters.mdx.versions import latest_version, sort_versions
from docsbrain.core.config import load_config
from docsbrain.core.links import Linker, Target
from docsbrain.core.organise import Organiser, load_taxonomy

SITE = "https://developer.hashicorp.com"


def _brain(tmp_path: Path, taxonomy: dict | None = None):
    cfg = {
        "brain": {"name": "demo", "title": "Demo", "taxonomy": "taxonomy.yaml"},
        "upstream": {"repo": "https://github.com/hashicorp/web-unified-docs.git", "site": SITE},
        "obsidian": {"legacy_names": ["oldtool"]},
        "adapter": {"name": "mdx", "options": {"tutorials": True}},
        "groups": [{"id": "g", "title": "G"}],
        "products": {
            "vault": {"title": "Vault", "group": "g", "color": "#FFCF25",
                      "sources": [{"id": "vault", "versioned": True, "content_dir": "content"}]},
            "vault-radar": {"title": "Vault Radar", "group": "g", "color": "#FFB000"},
            "validated-designs": {"title": "Validated Designs", "group": "g", "color": "#14B8A6"},
        },
    }
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "brain.yaml").write_text(yaml.safe_dump(cfg))
    tax = taxonomy or {
        "types": [{"id": "api", "title": "API", "match": "/api-docs(/|$)"}, {"id": "guides", "title": "Guides",
                                                                              "match": "."}],
        "editions": [{"id": "enterprise", "title": "Enterprise", "match": "/enterprise(/|$)"}],
        "collections": [{"id": "hvd", "product": "validated-designs", "title": "Validated designs",
                         "lighten": 0.45}],
    }
    (tmp_path / "config" / "taxonomy.yaml").write_text(yaml.safe_dump(tax))
    return load_config(tmp_path / "config" / "brain.yaml")


# -- versions, paths, redirects -----------------------------------------------
def test_latest_version_rules():
    assert latest_version(["global", "v1.9.x", "v1.10.x", "v1.21.x", "v2.x"]) == "v2.x"
    assert latest_version(["v1.14.x", "v1.15.x (beta)", "v1.13.x"]) == "v1.14.x"
    assert latest_version(["v0.4.x (beta)", "v0.5.x (beta)"]) == "v0.5.x (beta)"
    dirs = ["releases", "v202501-1", "v202410-1", "1.0.x", "1.1.x", "2.1.x"]
    assert latest_version(dirs) == "2.1.x"
    assert sort_versions(dirs)[-1] == "v202410-1"


def test_url_and_note_paths():
    assert url_for("docs/secrets/kv/index.mdx", "vault") == "/vault/docs/secrets/kv"
    assert note_path_for("docs/secrets/kv/index.mdx", "vault") == "vault/docs/secrets/kv/kv"
    assert url_for("docs/secrets/kv/kv-v2.mdx", "vault") == "/vault/docs/secrets/kv/kv-v2"
    assert note_path_for("index.mdx", "hcp") == "hcp/hcp"


def test_redirects_jsonc():
    text = """[
      // comment with "quotes"
      { "source": "/vault/docs/old", "destination": "/vault/docs/new", "permanent": true },
      { "source": "/vault/docs/:slug*", "destination": "/x", "permanent": true }, /* block */
    ]"""
    assert load_redirects(text) == {"/vault/docs/old": "/vault/docs/new"}


# -- link rules ------------------------------------------------------------------
def _linker(tmp_path):
    adapter = MdxAdapter(_brain(tmp_path), None, tmp_path / ".cache")
    adapter.latest["vault"] = {"v2.x"}
    kv = Target("vault/docs/secrets/kv/kv", {"kv-version-2": "KV version 2"})
    index = {"/vault/docs/secrets/kv": kv, "/vault/docs/concepts/policies": Target("vault/docs/concepts/policies", {})}
    linker = Linker(index, {"/vault/docs/old-kv": "/vault/docs/secrets/kv"}, SITE, **adapter.link_options())
    return adapter, linker, kv


def test_links_pinned_to_the_imported_version_resolve(tmp_path):
    _, linker, kv = _linker(tmp_path)
    assert "[[vault/docs/secrets/kv/kv|a]]" in linker.rewrite_links("[a](/vault/docs/old-kv)", "/p", kv)
    assert "[[vault/docs/concepts/policies|c]]" in linker.rewrite_links(
        "[c](/vault/docs/v2.x/concepts/policies)", "/p", kv)
    out = linker.rewrite_links("See [KV](/vault/docs/secrets/kv#kv-version-2).", "/x", None)
    assert out == "See [[vault/docs/secrets/kv/kv#KV version 2|KV]]."


def test_links_pinned_to_other_versions_stay_external_except_for_guides(tmp_path):
    adapter, linker, kv = _linker(tmp_path)
    out = linker.rewrite_links("[d](/vault/docs/v1.20.x/concepts/policies)", "/p", kv)
    assert out == f"[d]({SITE}/vault/docs/v1.20.x/concepts/policies)"
    assert linker.unresolved == {"/vault/docs/v1.20.x/concepts/policies": 1}
    follow = linker.rewrite_links("[d](/vault/docs/v1.20.x/concepts/policies)", "/p", None,
                                  normalise=lambda p: adapter._normalise(p, follow_old_versions=True))
    assert follow == "[[vault/docs/concepts/policies|d]]"


def test_tutorial_links_do_not_count_as_missing_docs(tmp_path):
    _, linker, kv = _linker(tmp_path)
    linker.rewrite_links("[t](/vault/tutorials/x/y) [o](/other/docs/z)", "/p", kv)
    assert linker.unresolved == {}


# -- notes hooks -------------------------------------------------------------
def test_tutorials_are_collected_and_code_restored(tmp_path):
    adapter = MdxAdapter(_brain(tmp_path), None, tmp_path / ".cache")
    adapter._collect_tutorials(f"See [KV tutorial]({SITE}/vault/tutorials/secrets/kv).", "a")
    adapter._collect_tutorials(f"[here]({SITE}/vault/tutorials/secrets/kv)", "b")
    tut = adapter.tutorials[f"{SITE}/vault/tutorials/secrets/kv"]
    assert tut.title == "KV tutorial" and tut.cited_by == {"a", "b"} and tut.collection == "secrets"


HTML = """<h1>Exam content list</h1>
<p class="mdx-p">Intro <a href="/vault/docs/v1.16.x/auth">auth docs</a>.</p>
<h2 class="mdx-headings">Objectives <a class="permalink" href="#o"><svg></svg></a></h2>
<div><table><thead><tr><th></th><th>Objective</th><th>Docs</th></tr></thead>
<tbody><tr><td>1a</td><td>Explain auth</td><td><ul class="mdx-lists"><li><a href="/a">A</a></li>
<li><a href="/b">B</a></li></ul></td></tr></tbody></table></div>
<ul class="mdx-lists"><li><p>Item one</p></li></ul>"""


def test_html_to_markdown():
    md = html_to_markdown(HTML)
    assert "Intro [auth docs](/vault/docs/v1.16.x/auth)." in md
    assert "## Objectives" in md and "permalink" not in md
    assert "| 1a | Explain auth | [A](/a); [B](/b) |" in md
    assert "- Item one" in md


# -- core features the adapter relies on ------------------------------------------
def test_collections_tag_relate_and_colour(tmp_path):
    cfg = _brain(tmp_path)
    org = Organiser(cfg, load_taxonomy(cfg.taxonomy_path))
    assert org.note_fields("validated-designs", "vault-radar/intro", "/validated-designs/vault-radar/intro")[
        "about"] == ("hvd", "vault-radar")
    assert org.note_fields("validated-designs", "vault/x", "/validated-designs/vault/x")["about"] == ("hvd", "vault")
    assert "about" not in org.note_fields("vault", "docs/x", "/vault/docs/x")
    assert org.note_fields("vault", "docs/enterprise/x", "/vault/docs/enterprise/x", ["community"])["edition"] == [
        "community", "enterprise"]
    org.write_obsidian(tmp_path)
    queries = [g["query"] for g in json.loads((tmp_path / ".obsidian/graph.json").read_text())["colorGroups"]]
    assert queries.index("tag:#hvd/vault") < queries.index("tag:#product/validated-designs")
    css = (tmp_path / ".obsidian/snippets/demo.css").read_text()
    assert css.index('data-path^="validated-designs/vault"]') < css.index('data-path^="validated-designs/vault-radar"]')


def test_legacy_snippet_is_replaced_and_graph_state_kept(tmp_path):
    cfg = _brain(tmp_path)
    obs = tmp_path / ".obsidian"
    (obs / "snippets").mkdir(parents=True)
    (obs / "snippets" / "oldtool.css").write_text("/* old */")
    (obs / "appearance.json").write_text(json.dumps({"enabledCssSnippets": ["oldtool", "mine"]}))
    (obs / "oldtool.json").write_text(json.dumps({"graphDefaultsVersion": 2}))
    (obs / "graph.json").write_text(json.dumps({"showTags": False}))  # the user turned tags off
    Organiser(cfg, load_taxonomy(cfg.taxonomy_path)).write_obsidian(tmp_path)
    assert json.loads((obs / "appearance.json").read_text())["enabledCssSnippets"] == ["mine", "demo"]
    assert not (obs / "snippets" / "oldtool.css").exists() and not (obs / "oldtool.json").exists()
    assert json.loads((obs / "graph.json").read_text())["showTags"] is False

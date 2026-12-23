"""Redirect rules written as path patterns, and the snooty adapter reading a site's redirect file."""

import json
from pathlib import Path
from types import SimpleNamespace

import yaml

from docsbrain.adapters.snooty import SnootyAdapter
from docsbrain.core.config import load_config
from docsbrain.core.links import Linker, Target
from docsbrain.core.redirects import PatternRedirects, compile_pattern, is_pattern


def test_is_pattern():
    assert is_pattern("/docs/:version/x")
    assert is_pattern("/:lang/x")
    assert not is_pattern("/docs/old/*")
    assert not is_pattern("/docs/a:b")


def test_one_segment_and_many():
    rx = compile_pattern("/docs/:version/core/old/")
    assert rx.match("/docs/manual/core/old")["version"] == "manual"
    assert not rx.match("/docs/a/b/core/old")
    rx = compile_pattern("/old/:path*")
    assert rx.match("/old")["path"] is None
    assert rx.match("/old/a/b")["path"] == "a/b"
    assert not rx.match("/older")
    assert compile_pattern("/old/:path+").match("/old/a")
    assert not compile_pattern("/old/:path+").match("/old")


def test_custom_regex_with_nested_groups():
    rx = compile_pattern(r"/docs/tool/:first((?!current|v\d)[^/]+)/:rest*")
    assert rx.match("/docs/tool/install/linux").groupdict() == {"first": "install", "rest": "linux"}
    assert not rx.match("/docs/tool/current/install")
    assert not rx.match("/docs/tool/v2/install")


def test_unreadable_patterns_are_skipped():
    assert compile_pattern("/docs/:a/:a") is None
    assert compile_pattern("/docs/:a(unclosed") is None


def test_rules_fill_the_destination_and_the_first_match_wins():
    rules = PatternRedirects({
        "/docs/:version/core/index-text/": "/docs/:version/core/indexes/index-text/",
        "/docs/old/:path*": "/docs/new/:path*",
        "/docs/x/:splat": "/docs/y/:path*",  # the destination names a part the source does not
        "/docs/:version/:page": "/docs/:version/elsewhere/:page",
    })
    assert len(rules) == 4
    assert rules.apply("/docs/manual/core/index-text") == "/docs/manual/core/indexes/index-text/"
    assert rules.apply("/docs/old") == "/docs/new/"
    assert rules.apply("/docs/old/a/b") == "/docs/new/a/b"
    assert rules.apply("/docs/manual/page") == "/docs/manual/elsewhere/page"
    assert rules.apply("/docs/x/z") == "/docs/y/:path*"  # earlier rule wins over the broader one
    assert rules.apply("/other") is None


def test_linker_follows_pattern_rules_after_exact_and_prefix_rules():
    index = {"/docs/manual/core/indexes/index-text": Target("manual/index-text", {}),
             "/docs/search/stage": Target("search/stage", {}),
             "/docs/kept": Target("kept", {})}
    redirects = {
        "/docs/atlas/search/stage": "/docs/kept",  # exact, wins over the pattern below
        "/docs/:version/core/index-text/": "/docs/:version/core/indexes/index-text/",
        "/docs/atlas/search/:path*": "/docs/search/:path*",
    }
    lk = Linker(index, redirects, "https://www.example.com", ("/docs/",))
    out = lk.rewrite_links("[a](/docs/manual/core/index-text/) [b](/docs/atlas/search/stage) "
                           "[c](/docs/atlas/search/missing)", "/docs/x", None)
    assert out == "[[manual/index-text|a]] [[kept|b]] [c](https://www.example.com/docs/atlas/search/missing)"


def _snooty(tmp_path: Path, options: dict) -> SnootyAdapter:
    cfg = {
        "brain": {"name": "demo", "title": "Demo"},
        "upstream": {"repo": "https://github.com/example/docs.git", "site": "https://www.example.com"},
        "adapter": {"name": "snooty", "options": options},
        "groups": [{"id": "g", "title": "G"}],
        "products": {"widget": {"title": "Widget", "group": "g"}},
    }
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "brain.yaml").write_text(yaml.safe_dump(cfg, sort_keys=False))
    up = SimpleNamespace(dir=tmp_path / "upstream")
    return SnootyAdapter(load_config(tmp_path / "config" / "brain.yaml"), up, tmp_path / ".cache")


def test_snooty_reads_the_sites_redirect_file(tmp_path):
    adapter = _snooty(tmp_path, {
        "upstream_redirects": "site/redirects.json",
        "redirects": {"/docs/a": "/docs/hand", "/docs/:v/hand/:p*": "/docs/hand/:p*"},
    })
    f = adapter.up.dir / "site" / "redirects.json"
    f.parent.mkdir(parents=True)
    f.write_text(json.dumps([
        {"source": "/docs/a/", "destination": "/docs/site", "statusCode": 301},
        {"source": "/docs/b/", "destination": "/docs/c/", "statusCode": 301},
        {"source": "/docs/:v/hand/:p*", "destination": "/docs/site/:p*", "statusCode": 301},
        {"source": "/docs/d", "destination": "/docs/e", "has": [{"type": "query", "key": "x"}]},
    ]))
    assert "/site/redirects.json" in adapter.sparse_patterns([])
    out = adapter.redirects([])
    assert out["/docs/a"] == "/docs/hand"  # hand-written wins
    assert out["/docs/b"] == "/docs/c/"
    assert "/docs/d" not in out  # conditional rules are skipped
    assert list(out)[:2] == ["/docs/a", "/docs/:v/hand/:p*"]  # hand-written patterns are tried first
    assert out["/docs/:v/hand/:p*"] == "/docs/hand/:p*"


def test_snooty_warns_when_the_redirect_file_is_missing(tmp_path):
    adapter = _snooty(tmp_path, {"upstream_redirects": ["missing.json"]})
    assert adapter.redirects([]) == {}
    assert adapter.warnings == ["upstream redirects file missing.json not found"]

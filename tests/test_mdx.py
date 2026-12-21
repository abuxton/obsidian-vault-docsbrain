from pathlib import Path

import pytest

from docsbrain.adapters import mdx as mdx_adapter
from docsbrain.adapters.mdx.mdx import (
    PageContext,
    apply_directives,
    convert,
    escape_stray_tags,
    load_badges,
    slugify,
    split_frontmatter,
)


@pytest.fixture
def ctx(tmp_path: Path) -> PageContext:
    content = tmp_path / "content"
    partials = content / "widget" / "v2.x" / "content" / "partials"
    partials.mkdir(parents=True)
    (partials / "alerts").mkdir()
    (partials / "alerts" / "beta.mdx").write_text("<Note>\n\nThis is **beta**.\n\n</Note>\n")
    gpartials = content / "global" / "partials"
    gpartials.mkdir(parents=True)
    (gpartials / "shared.mdx").write_text("Shared text.\n")
    return PageContext(
        source_id="widget",
        product="widget",
        version="v2.x",
        partials_dir=partials,
        global_partials_dir=gpartials,
        content_root=content / "widget" / "v2.x" / "content",
        upstream_content_dir=content,
        directive_tags={"Widget": "widget", "Cloud": "widget-cloud", "Pro": "widget-pro"},
    )


def test_frontmatter_split():
    fm, body = split_frontmatter("---\npage_title: Hello\ndescription: x\n---\n\n# Hi\n")
    assert fm == {"page_title": "Hello", "description": "x"}
    assert body.strip() == "# Hi"


def test_callouts_and_partials(ctx):
    doc = convert("---\npage_title: T\n---\n\n@include 'alerts/beta.mdx'\n\n@include '{{global}}/shared.mdx'\n", ctx)
    out = doc.render()
    assert "> [!note]" in out
    assert "> This is **beta**." in out
    assert "Shared text." in out
    assert doc.title == "T"


def test_missing_partial_is_reported(ctx):
    doc = convert("@include 'nope.mdx'\n", ctx)
    assert any("missing partial" in w for w in doc.warnings)
    assert "[!missing]" in doc.render()


def test_code_blocks_are_untouched(ctx):
    src = "Text <NAME>\n\n```shell\nwidget write <PATH> <Note>x</Note>\n```\n\nUse `<TOKEN>` here.\n"
    out = convert(src, ctx).render()
    assert "widget write <PATH> <Note>x</Note>" in out
    assert "`<TOKEN>`" in out
    assert "Text &lt;NAME&gt;" in out


def test_tabs_become_example_callouts_with_code(ctx):
    src = (
        "<Tabs>\n<Tab heading=\"CLI\" group=\"cli\">\n\n```shell\nwidget status\n```\n\n</Tab>\n"
        "<Tab heading=\"API\">\n\nCall the API.\n\n</Tab>\n</Tabs>\n"
    )
    out = convert(src, ctx).render()
    assert "> [!example] CLI" in out
    assert "> ```shell\n> widget status\n> ```" in out
    assert "> [!example] API" in out
    assert "<Tab" not in out


def test_nested_callouts(ctx):
    src = "<Tip title=\"Outer\">\n\nA\n\n<Warning>\n\nB\n\n</Warning>\n\n</Tip>\n"
    out = convert(src, ctx).render()
    assert "> [!tip] Outer" in out
    assert "> > [!warning]" in out
    assert "> > B" in out


def test_badge_component(ctx):
    badges = load_badges({"ProAlert": {"edition": "pro", "label": "Pro", "text": "Needs a Pro licence."}})
    doc = convert("## Feature <ProAlert inline />\n\n<ProAlert product=\"widget\" />\n", ctx, badges=badges)
    out = doc.render()
    assert "## Feature (Pro)" in out
    assert "> [!info] Pro" in out and "Needs a Pro licence." in out
    assert doc.editions == ["pro"]


def test_unconfigured_badge_is_dropped(ctx):
    doc = convert("## Feature <ProAlert inline />\n", ctx)
    assert "(Pro)" not in doc.render() and doc.editions == []


def test_edition_list():
    badges = list(load_badges({"ProAlert": {"edition": "pro", "shared_with": "free"}}).values())
    assert mdx_adapter.edition_list(["free", "pro"], [], badges) == ["free"]
    assert mdx_adapter.edition_list(["free", "pro"], ["pro"], badges) == ["free", "pro"]
    assert mdx_adapter.edition_list(["cloud", "pro"], [], badges) == ["cloud", "pro"]
    assert mdx_adapter.edition_list(["free"], ["pro"], badges) == ["free", "pro"]
    assert mdx_adapter.edition_list(["free", "pro"], [], []) == ["free", "pro"]


def test_comments_removed(ctx):
    out = convert("A <!-- hidden --> B\n\n{/* mdx comment */}\nC\n", ctx).render()
    assert "hidden" not in out and "mdx comment" not in out


def test_custom_heading_anchor(ctx):
    doc = convert("## Some heading ((#custom-id))\n", ctx)
    assert "((#" not in doc.render()
    assert doc.headings["custom-id"] == "Some heading"
    assert doc.headings["some-heading"] == "Some heading"


def test_duplicate_heading_slugs(ctx):
    doc = convert("## Usage\n\n## Usage\n", ctx)
    assert set(doc.headings) == {"usage", "usage-1"}


def test_directives(ctx):
    text = (
        "<!-- BEGIN: Widget:>=v2.x -->new<!-- END: Widget:>=v2.x -->"
        "<!-- BEGIN: Widget:<v1.21.x -->old<!-- END: Widget:<v1.21.x -->"
        "<!-- BEGIN: Cloud:only -->cloud<!-- END: Cloud:only -->"
        "<!-- BEGIN: Other:only -->other<!-- END: Other:only -->"
    )
    out = apply_directives(text, ctx)
    assert "new" in out and "old" not in out and "cloud" not in out and "other" not in out


def test_directive_only_for_target(ctx):
    ctx.source_id = "widget-cloud"
    text = (
        "<!-- BEGIN: Cloud:only name:x -->keep<!-- END: Cloud:only name:x -->"
        "<!-- BEGIN: Pro:only -->drop<!-- END: Pro:only -->"
    )
    out = apply_directives(text, ctx)
    assert out == "keep"


def test_escape_stray_tags_keeps_html_and_autolinks():
    text = "<br/> <div>x</div> <https://example.com> <your-name>"
    out = escape_stray_tags(text)
    assert "<br/>" in out and "<div>" in out and "<https://example.com>" in out
    assert "&lt;your-name&gt;" in out


def test_slugify():
    assert slugify("KV version 2") == "kv-version-2"
    assert slugify("What's new?") == "whats-new"

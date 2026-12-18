from docsbrain.core.links import Linker, Target, site_hosts


def linker():
    index = {
        "/docs/manual/core/indexes": Target("manual/core/indexes/indexes", {"single": "Single Field Indexes"}),
        "/docs/drivers/node/current": Target("node/node", {}),
    }
    redirects = {"/docs/drivers/node": "/docs/drivers/node/current",
                 "/docs/compass/current/*": "/docs/compass"}
    return Linker(index, redirects, "https://www.mongodb.com", ("/docs/",))


def test_site_hosts():
    assert "https://mongodb.com" in site_hosts("https://www.mongodb.com")


def test_internal_links_become_wikilinks_with_headings():
    out = linker().rewrite_links(
        "See [indexes](https://www.mongodb.com/docs/manual/core/indexes/#single) and [node](/docs/drivers/node).",
        "/docs/x", None)
    assert out == ("See [[manual/core/indexes/indexes#Single Field Indexes|indexes]] and [[node/node|node]].")


def test_unknown_internal_links_become_absolute_and_are_counted():
    lk = linker()
    out = lk.rewrite_links("[x](/docs/atlas/sample-data/) [y](https://example.com)", "/docs/x", None)
    assert out == "[x](https://www.mongodb.com/docs/atlas/sample-data/) [y](https://example.com)"
    assert lk.unresolved == {"/docs/atlas/sample-data": 1}


def test_prefix_redirects_and_tables_and_code():
    lk = linker()
    lk.index["/docs/compass/query"] = Target("compass/query", {})
    out = lk.rewrite_links("| [q](/docs/compass/current/query) |\n```\n[no](/docs/compass/query)\n```", "/x", None)
    assert out.splitlines()[0] == "| [[compass/query\\|q]] |"
    assert "[no](/docs/compass/query)" in out


def test_escaped_alias_is_unescaped():
    out = linker().rewrite_links("[\\$match](/docs/manual/core/indexes)", "/x", None)
    assert out == "[[manual/core/indexes/indexes|$match]]"

"""Snooty RST -> Markdown conversion, on small hand-written samples."""

from docsbrain.adapters.snooty import rst

PAGE = """\
.. _guide-label:

=========
The Guide
=========

.. meta::
   :description: A short guide.

.. facet::
   :name: genre
   :values: tutorial

Intro with ``code``, *emphasis* and {+product+} {+version+} for |service|.

.. _section-label:

First Section
-------------

See :ref:`guide-label` and :ref:`the other <section-label>`.

.. note::

   A note with a :manual:`link </reference/x>`.

.. tip:: Reuse It

   Body text.

- one
- two

  nested paragraph

#. first
#. second
"""


def test_title_description_facets_and_constants(convert):
    out = convert(PAGE)
    assert out.title == "The Guide"
    assert out.description == "A short guide."
    assert out.meta["facets"] == {"genre": ["tutorial"]}
    assert "Demo DB 8.0 for Atlas" in out.body
    assert out.body.startswith("# The Guide")
    assert "## First Section" in out.body


def test_labels_point_at_page_and_section(convert):
    out = convert(PAGE)
    assert out.labels["guide-label"] == ("", "The Guide")
    assert out.labels["section-label"] == ("section-label", "First Section")
    assert out.headings["first-section"] == "First Section"


def test_refs_become_placeholders_then_links(convert):
    out = convert(PAGE)
    assert out.body.count("\x02ref") == 2

    def lookup(kind, scope, target):
        return {"guide-label": ("/docs/demo/guide", "The Guide"),
                "section-label": ("/docs/demo/guide#section-label", "First Section")}.get(target)

    body = rst.resolve_refs(out.body, lookup)
    assert "[The Guide](/docs/demo/guide)" in body
    assert "[the other](/docs/demo/guide#section-label)" in body


def test_callouts_and_link_roles(convert):
    body = convert(PAGE).body
    assert "> [!note]\n> A note with a [link](https://www.mongodb.com/docs/manual/reference/x/)." in body
    assert "> [!tip] Reuse It\n> Body text." in body


def test_lists(convert):
    body = convert(PAGE).body
    assert "- one\n- two\n\n  nested paragraph" in body
    assert "1. first\n1. second" in body


def test_code_block_and_literal_block(convert):
    body = convert("""\
Title
=====

.. code-block:: python
   :copyable: true

   print("hi")

Example::

   raw text
""").body
    assert '```python\nprint("hi")\n```' in body
    assert "Example:\n\n```\nraw text\n```" in body


def test_include_with_replacement(convert, project):
    (project.source_dir / "includes" / "fact.rst").write_text("Use |driver| here.\n")
    body = convert("""\
Title
=====

.. include:: /includes/fact.rst

   .. replacement:: driver

      the Node.js driver
""").body
    assert "Use the Node.js driver here." in body


def test_include_without_extension(convert, project):
    (project.source_dir / "includes" / "fact-x.rst").write_text("Included.\n")
    assert "Included." in convert("T\n=\n\n.. include:: /includes/fact-x\n").body


def test_tabs_become_example_callouts(convert):
    body = convert("""\
T
=

.. tabs::

   .. tab:: Shell
      :tabid: shell

      Use mongosh.

   .. tab::
      :tabid: python

      Use PyMongo.
""").body
    assert "> [!example] Shell\n> Use mongosh." in body
    assert "> [!example] Python\n> Use PyMongo." in body


def test_procedure_numbers_steps(convert):
    body = convert("""\
T
=

.. procedure::

   .. step:: Install

      Run it.

   .. step:: Connect

      Connect.
""").body
    assert "**Step 1: Install**" in body
    assert "**Step 2: Connect**" in body


def test_list_table(convert):
    body = convert("""\
T
=

.. list-table::
   :header-rows: 1

   * - Name
     - Meaning
   * - ``a``
     - first | letter
""").body
    assert "| Name | Meaning |" in body
    assert "| `a` | first \\| letter |" in body


def test_list_table_with_code_falls_back_to_records(convert):
    body = convert("""\
T
=

.. list-table::
   :header-rows: 1

   * - Field
     - Example
   * - x
     - .. code-block:: json

          { "a": 1 }
""").body
    assert "- **x**" in body
    assert "**Example**:" in body
    assert '{ "a": 1 }' in body


def test_object_directive_registers_target(convert):
    out = convert("""\
db.collection.find()
====================

.. method:: db.collection.find(query, projection)

   Selects documents.

.. dbcommand:: find

   The command.
""")
    assert out.objects[("method", "db.collection.find()")][1] == "db.collection.find()"
    assert ("dbcommand", "dbcmd.find") in out.objects
    assert "## db.collection.find()" in out.body
    assert "## find" in out.body


def test_object_roles(convert):
    body = convert("T\n=\n\nUse :method:`db.collection.find()` or :dbcommand:`find`.\n").body
    assert "\x02obj\x1fmethod\x1fdb.collection.find()\x1fdb.collection.find()\x03" in body
    assert "\x02obj\x1fdbcommand\x1fdbcmd.find\x1ffind\x03" in body


def test_doc_role_resolves_relative_paths(convert):
    body = convert("T\n=\n\nSee :doc:`other` and :doc:`/top/page`.\n", page="/a/b").body
    assert "\x1f/a/other\x1f" in body
    assert "\x1f/top/page\x1f" in body


def test_hyperlinks_and_escaping(convert):
    body = convert("T\n=\n\nRead `the site <https://example.com>`__ about <tags> and $match.\n").body
    assert "[the site](https://example.com)" in body
    assert "\\<tags>" in body
    assert "\\$match" in body


def test_image(convert, project):
    (project.source_dir / "images").mkdir()
    (project.source_dir / "images" / "a.png").write_bytes(b"x")
    body = convert("T\n=\n\n.. image:: /images/a.png\n   :alt: Diagram\n").body
    assert "![Diagram](https://raw.example/a.png)" in body


def test_toctree_is_collected(convert):
    out = convert("T\n=\n\n.. toctree::\n   :titlesonly:\n\n   Install </install>\n   other\n", page="/index")
    assert out.toctree == [("Install", "/install"), ("", "/other")]


def test_unknown_directive_is_unwrapped_and_counted(convert):
    out = convert("T\n=\n\n.. mystery:: Thing\n\n   Inner text.\n")
    assert "Inner text." in out.body
    assert out.meta["_unknown"] == {"directive:mystery": 1}



def test_include_paths_resolve_like_snooty(project, convert):
    inc = project.source_dir / "includes"
    (inc / "sub").mkdir()
    (inc / "note.rst").write_text("Shared text.\n")
    # relative path from inside an include, and .txt named for an .rst file
    (inc / "sub" / "outer.rst").write_text(".. include:: includes/note.txt\n")
    out = convert("Title\n=====\n\n.. include:: /includes/sub/outer.rst\n")
    assert "Shared text." in out.body
    assert not out.warnings


def test_giza_extract_in_subfolder_and_other_kinds(project, convert):
    inc = project.source_dir / "includes"
    (inc / "shared").mkdir()
    (inc / "shared" / "extracts-bar.yaml").write_text("ref: query-bar\ncontent: From the bar.\n")
    (inc / "release-pinning.yaml").write_text("ref: pin-intro\ncontent: Pin it.\n")
    out = convert("T\n=\n\n.. include:: /includes/shared/extracts/query-bar.rst\n\n"
                  ".. include:: /includes/release/pin-intro.rst\n")
    assert "From the bar." in out.body and "Pin it." in out.body


def test_literalinclude_uses_fetched_examples(project, convert, tmp_path):
    fetched = tmp_path / "examples" / "source"
    (fetched / "driver-examples").mkdir(parents=True)
    (fetched / "driver-examples" / "ex.py").write_text("x = 1\n# Start Example 1\nprint(x)\n# End Example 1\n")
    project.extra_roots.append(fetched)
    out = convert("T\n=\n\n.. literalinclude:: /driver-examples/ex.py\n   :start-after: Start Example 1\n"
                  "   :end-before: End Example 1\n")
    assert "print(x)" in out.body and "x = 1" not in out.body

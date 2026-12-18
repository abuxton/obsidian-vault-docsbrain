"""The unified TOC is read as data from TypeScript, never run."""

from pathlib import Path

from docsbrain.adapters.snooty.toc import OPAQUE, TsModules, load_toc, version_allowed


def write(root: Path, rel: str, text: str) -> None:
    f = root / rel
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(text)


def test_toc_resolves_imports_spreads_and_helpers(tmp_path: Path):
    write(tmp_path, "types.ts", "export type TocItem = { label: string };\n")
    write(tmp_path, "version-arrays/v.ts", "const versions = new Versions(['a'], [], new Map());\nexport default versions;\n")
    write(tmp_path, "docset-data/node.ts", """\
import type { TocItem } from '../types';
import { inheritContentSite } from '../types';
import docsVersions from '../version-arrays/v';
const more: TocItem[] = [{ label: 'More', url: '/docs/node/:version/more' }];
const tocData: TocItem[] = [
  {
    label: 'Node.js Driver', // a comment
    contentSite: 'node',
    group: true,
    items: inheritContentSite('node', [
      { label: "Overview", url: '/docs/node/:version' },
      { label: 'Old', url: '/docs/node/:version/old', versions: { includes: ['v1.x'] } },
      { label: 'New', url: '/docs/node/:version/new', versions: { excludes: docsVersions.before('v2') } },
      ...more,
    ]),
  },
];
export default tocData;
""")
    write(tmp_path, "toc.ts", """\
import NodeData from './docset-data/node';
import type { L1TocItem } from './types';
export const toc: L1TocItem[] = [
  { label: 'Client Libraries', contentSite: 'drivers', url: '/docs/drivers/', items: NodeData },
];
""")
    (l1,) = load_toc(tmp_path)
    assert l1.label == "Client Libraries" and l1.url == "/docs/drivers/"
    assert l1.module is not None and l1.module.name == "node.ts"
    (group,) = l1.children
    assert group.heading and group.site == "node"
    labels = [c.label for c in group.children]
    assert labels == ["Overview", "Old", "New", "More"]
    assert all(c.site == "node" for c in group.children[:3])
    assert group.children[1].versions == {"includes": ["v1.x"]}
    assert group.children[2].versions["excludes"] is OPAQUE


def test_version_filters():
    assert version_allowed(None, {"current"})
    assert not version_allowed({"includes": ["v1.x"]}, {"current"})
    assert version_allowed({"includes": ["current", "upcoming"]}, {"current"})
    assert not version_allowed({"excludes": ["current"]}, {"current"})
    assert version_allowed({"excludes": OPAQUE}, {"current"})


def test_dotted_module_names_and_map(tmp_path: Path):
    write(tmp_path, "v/cpp-v3.x.ts", "const t = [{ label: 'A' }];\nexport default t;\n")
    write(tmp_path, "m.ts", """\
import t from './v/cpp-v3.x';
const mapped = t.map((x) => { return x; });
export default mapped;
""")
    mods = TsModules(tmp_path)
    value = mods.resolve(mods.load(tmp_path / "m.ts")["default"])
    assert value.items == [{"label": "A"}]

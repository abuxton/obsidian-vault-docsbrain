from pathlib import Path

import pytest

from docsbrain.adapters.snooty import rst
from docsbrain.adapters.snooty.rstspec import load_rstspec


@pytest.fixture
def spec():
    # what a brain sets in adapter.options.rstspec.links; no network
    links = {"manual": ("https://docs.example.com/manual%s", True), "issue": ("https://issues.example.com/%s", False)}
    return load_rstspec(None, links)


@pytest.fixture
def project(tmp_path: Path):
    src = tmp_path / "source"
    (src / "includes").mkdir(parents=True)
    return rst.Project(id="demo", name="demo", source_dir=src, constants={"product": "Demo DB", "version": "8.0"},
                       substitutions={"service": "Atlas"},
                       image_url=lambda f: "https://raw.example/" + f.name)


@pytest.fixture
def convert(project, spec):
    def run(text: str, page: str = "/guide"):
        f = project.source_dir / (page.lstrip("/") + ".txt")
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(text)
        return rst.convert(text, project, spec, page, f)
    return run

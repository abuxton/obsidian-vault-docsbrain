"""Data passed between an adapter and the core builder."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class Source:
    """One upstream folder imported into one product, at one version."""

    product: str  # product slug
    id: str  # adapter's id for the upstream folder
    version: str | None  # None when upstream keeps a single version
    root: Path  # folder on disk
    url_base: str  # site path every page URL starts with, e.g. /docs/drivers/node/current
    label: str = ""
    editions: list[str] = field(default_factory=list)  # edition ids every page of this source has
    extra: dict = field(default_factory=dict)


@dataclass
class Doc:
    """A converted page."""

    title: str
    body: str  # Markdown; links to the site use site paths or full site URLs
    description: str = ""
    headings: dict[str, str] = field(default_factory=dict)  # anchor -> heading text
    meta: dict = field(default_factory=dict)  # extra note properties
    warnings: list[str] = field(default_factory=list)
    editions: list[str] | None = None  # overrides the source's editions for this page
    tags: list[str] = field(default_factory=list)  # extra tags
    related: list[str] = field(default_factory=list)  # note paths shown as `related`


@dataclass
class Page:
    source: Source
    file: Path
    slug: str  # path below the source's url_base, '' for its landing page
    url: str  # site path, no trailing slash
    note: str  # vault path without .md
    doc: Doc

    @property
    def product(self) -> str:
        return self.source.product


@dataclass
class NavItem:
    title: str
    url: str | None = None  # site path, or an absolute URL when external
    children: list[NavItem] = field(default_factory=list)
    heading: bool = False  # a static group heading, not a link
    hub: str | None = None  # id of another NavTree this item opens


@dataclass
class NavTree:
    """One navigation hub: a titled tree of links."""

    id: str
    title: str
    product: str
    items: list[NavItem]
    url: str | None = None  # landing page site path
    description: str = ""
    name: str | None = None  # hub note name (without the hubs folder); default from title and product
    source: str | None = None  # source id this tree belongs to
    base: str | None = None  # URL prefix the tree covers: its pages take it as their `up` hub
    meta: dict = field(default_factory=dict)  # extra hub properties

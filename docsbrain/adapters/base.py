"""The contract between the docsbrain core and a docs source adapter."""

from __future__ import annotations

from abc import ABC, abstractmethod
from pathlib import Path

from ..core.config import BrainConfig, Product
from ..core.model import NavTree, Page, Source
from ..core.upstream import GitUpstream


class Adapter(ABC):
    """Reads one kind of docs source.

    The core calls, in order: :meth:`resolve` (pick the latest version of
    each product, from the git tree only), :meth:`sparse_patterns` (what to
    check out), :meth:`prepare` (read shared data once files are on disk),
    :meth:`load` (convert pages), :meth:`finish` (resolve cross-page
    references once every page is known), then :meth:`nav` and
    :meth:`redirects`.

    Page bodies the adapter returns are Markdown. Links to the docs site use
    site paths (``/docs/manual/core/indexes``) or full site URLs; the core turns
    the ones it imported into wikilinks.
    """

    name = "base"

    def __init__(self, config: BrainConfig, upstream: GitUpstream, cache_dir: Path, offline: bool = False):
        self.config = config
        self.up = upstream
        self.cache_dir = cache_dir
        self.offline = offline
        self.warnings: list[str] = []

    @abstractmethod
    def resolve(self, products: list[Product]) -> list[Source]: ...

    @abstractmethod
    def sparse_patterns(self, sources: list[Source]) -> list[str]: ...

    def prepare(self, sources: list[Source]) -> None:
        """Read shared data (constants, role definitions...) after checkout."""

    @abstractmethod
    def load(self, sources: list[Source]) -> list[Page]: ...

    def finish(self, pages: list[Page]) -> None:
        """Resolve references between pages; may rewrite page bodies."""

    @abstractmethod
    def nav(self, sources: list[Source], pages: dict[str, Page]) -> list[NavTree]: ...

    def redirects(self, sources: list[Source]) -> dict[str, str]:
        return {}

    # -- optional hooks while the core writes the brain -----------------------
    def link_options(self) -> dict:
        """Extra ``Linker`` arguments: ``normalise`` (site path -> lookup path, or None to keep
        the link external) and ``is_internal`` (counts a missing page in the build report)."""
        return {}

    def before_notes(self, builder, linker) -> None:
        """Called once links can be resolved, before any page note is written. May add
        ``doc.meta``, ``doc.tags`` or ``doc.related`` to pages."""

    def on_note(self, page: Page, body: str) -> str:
        """Called with each page's linked body before its note is written; returns the body."""
        return body

    def after_notes(self, builder, linker) -> None:
        """Called after page notes, before hubs and Home. May write extra notes
        (``builder.write_note``, ``builder.hub_page``) and add lines to
        ``builder.product_sections[slug]`` and ``builder.home_sections[heading]``."""

    def unknown_sources(self) -> list[str]:
        """Upstream folders the config does not mention (for `status`)."""
        return []

    def status_lines(self, sources: list[Source]) -> list[str]:
        return [f"  {s.product:<28} {s.id:<34} {s.version or 'unversioned':<12} {s.url_base}" for s in sources]


class VaultAdapter(ABC):
    """Writes a whole vault itself, for sources that are not docs sites (books, data files...).

    Use this when the source has no site URLs or navigation for the core to work with. The
    adapter writes its notes (and any images) into the vault folder; docsbrain then adds the
    Obsidian side that every brain shares: graph settings, colour groups, CSS snippets, the
    vault template, community plugins (``docsbrain plugins``) and opening the vault
    (``docsbrain open``). No upstream git repository is needed (``upstream:`` may be left out).

    The core calls :meth:`build` for ``docsbrain sync`` and ``docsbrain build``,
    :meth:`status_lines` for ``docsbrain status`` and :meth:`color_groups` after a build.
    """

    name = "vault"

    def __init__(self, config: BrainConfig, cache_dir: Path, offline: bool = False):
        self.config = config
        self.cache_dir = cache_dir
        self.offline = offline
        self.warnings: list[str] = []

    @abstractmethod
    def build(self, out: Path, fetch: bool = True) -> dict:
        """Write the vault into ``out``. ``fetch`` is False for ``docsbrain build`` (no network).
        Returns stats for the log, for example ``{"notes": 120}``."""

    def status_lines(self) -> list[str]:
        """What a build would read (for ``docsbrain status``)."""
        return []

    def color_groups(self, out: Path) -> list[dict]:
        """Graph colour groups worked out from the built vault, each ``{"query", "color"}``
        (``color`` as ``#RRGGBB``). They follow ``obsidian.color_groups`` from brain.yaml."""
        return []

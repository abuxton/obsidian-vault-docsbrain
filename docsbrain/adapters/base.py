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

    def unknown_sources(self) -> list[str]:
        """Upstream folders the config does not mention (for `status`)."""
        return []

    def status_lines(self, sources: list[Source]) -> list[str]:
        return [f"  {s.product:<28} {s.id:<34} {s.version or 'unversioned':<12} {s.url_base}" for s in sources]

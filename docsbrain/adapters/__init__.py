"""Adapters turn one kind of docs source into pages and navigation.

Two ship with docsbrain (``snooty``, ``mdx``). A brain repository can bring its own:

* ``adapter: {module: "package.module:Class", path: scripts}`` in ``brain.yaml`` imports the
  class from the brain repository (``path`` is put on ``sys.path`` first);
* or an installed package registers it under the ``docsbrain.adapters`` entry point group,
  and ``adapter: {name: <entry point name>}`` selects it.

docsbrain never knows the brains that use it: these hooks are how a brain adds its own.
"""

from __future__ import annotations

import importlib
import sys
from importlib.metadata import entry_points
from pathlib import Path

from .base import Adapter, VaultAdapter

ENTRY_POINT_GROUP = "docsbrain.adapters"
BUILT_IN = ("snooty", "mdx")

__all__ = ["Adapter", "VaultAdapter", "get_adapter", "load_module_adapter"]


def get_adapter(name: str, module: str = "", path: Path | None = None) -> type[Adapter | VaultAdapter]:
    if module:
        return load_module_adapter(module, path)
    if name == "snooty":
        from .snooty import SnootyAdapter

        return SnootyAdapter
    if name == "mdx":
        from .mdx import MdxAdapter

        return MdxAdapter
    found = [ep for ep in entry_points(group=ENTRY_POINT_GROUP) if ep.name == name]
    if found:
        return _checked(found[0].load(), f"entry point {name!r}")
    plugins = sorted(ep.name for ep in entry_points(group=ENTRY_POINT_GROUP))
    known = ", ".join([*BUILT_IN, *plugins])
    raise SystemExit(f"Unknown adapter {name!r}. Known: {known}. "
                     "A brain's own adapter is set with adapter.module: 'package.module:Class'.")


def load_module_adapter(spec: str, path: Path | None = None):
    """Import ``package.module:Class``, with ``path`` (a folder) on ``sys.path`` first."""
    mod_name, _, cls_name = spec.partition(":")
    if not mod_name or not cls_name:
        raise SystemExit(f"adapter.module {spec!r} must look like 'package.module:Class'")
    if path is not None:
        if not path.is_dir():
            raise SystemExit(f"adapter.path {path} is not a folder")
        if str(path) not in sys.path:
            sys.path.insert(0, str(path))
    try:
        module = importlib.import_module(mod_name)
    except ImportError as e:
        raise SystemExit(f"Cannot import adapter module {mod_name!r}: {e}") from e
    cls = getattr(module, cls_name, None)
    if cls is None:
        raise SystemExit(f"Adapter module {mod_name!r} has no {cls_name!r}")
    return _checked(cls, spec)


def _checked(cls, what: str):
    if not (isinstance(cls, type) and issubclass(cls, (Adapter, VaultAdapter))):
        raise SystemExit(f"{what} is not a docsbrain Adapter or VaultAdapter subclass")
    return cls

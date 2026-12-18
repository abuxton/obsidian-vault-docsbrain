"""Pick the latest version folder of a versioned upstream product.

This mirrors scripts/prebuild/gather-version-metadata.mjs in
hashicorp/web-unified-docs so we choose the same "latest" as
developer.hashicorp.com:

* only folders that look like versions count (``v1.21.x``, ``v2.x``,
  ``1.0.x``, Terraform Enterprise's ``v202410-1``, optionally with a
  `` (beta)`` / `` (rc)`` / `` (alpha)`` suffix);
* semver-like versions sort above Terraform Enterprise date versions;
* the newest *stable* version wins; if none is stable, the newest wins.
"""

from __future__ import annotations

import re

RELEASE_STAGES = {"alpha", "beta", "rc"}
_COERCE_RE = re.compile(r"(\d+)(?:\.(\d+))?(?:\.(\d+))?")
TFE_VERSION_RE = re.compile(r"^v[0-9]{6}-\d+$", re.IGNORECASE)
_STAGE_RE = re.compile(r"\s*\(([^)]+)\)")


def coerce(version: str) -> tuple[int, int, int] | None:
    """Rough equivalent of ``semver.coerce``: first number group, padded."""
    m = _COERCE_RE.search(version)
    if not m:
        return None
    return tuple(int(g) if g else 0 for g in m.groups())  # type: ignore[return-value]


def release_stage(version: str) -> str:
    m = _STAGE_RE.search(version)
    if not m:
        return "stable"
    stage = m.group(1).strip()
    return stage if stage in RELEASE_STAGES else "unknown"


def _is_semverish(version: str) -> bool:
    """True if the folder name normalises to a real semver (not a TFE date)."""
    clean = _STAGE_RE.sub("", version).strip()
    if TFE_VERSION_RE.match(clean):
        return False
    return coerce(clean) is not None


def sort_versions(names: list[str]) -> list[str]:
    """Return version folder names newest first, ignoring non-version folders."""
    candidates = [n for n in names if coerce(n) is not None]
    semverish = [n for n in candidates if _is_semverish(n)]
    others = [n for n in candidates if not _is_semverish(n)]
    semverish.sort(key=lambda n: coerce(_STAGE_RE.sub("", n)), reverse=True)
    others.sort(key=lambda n: _STAGE_RE.sub("", n), reverse=True)
    return semverish + others


def latest_version(names: list[str]) -> str | None:
    ordered = sort_versions(names)
    if not ordered:
        return None
    for name in ordered:
        if release_stage(name) == "stable":
            return name
    return ordered[0]


def version_key(version: str) -> tuple[int, int, int]:
    """Comparable key for directive checks such as ``Vault:>=v1.21.x``."""
    return coerce(version) or (0, 0, 0)

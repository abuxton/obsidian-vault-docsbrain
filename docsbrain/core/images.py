"""Product images (logos) for product hubs and graph nodes.

Driven by ``obsidian.images`` and each product's ``image`` in brain.yaml. An
image is a file inside the configured ZIP archive (downloaded once into the
cache, so ``build`` works offline), an https URL, or a path relative to the
brain repository. Images are copied into the vault unchanged; the product hub
gets a property pointing at the file, which graph plugins such as Extended
Graph draw as the node.

Images are optional: anything missing is a warning, never a failed build.
"""

from __future__ import annotations

import hashlib
import logging
import urllib.request
import zipfile
from pathlib import Path, PurePosixPath

from .config import BrainConfig

log = logging.getLogger("docsbrain")


def _download(url: str, dest: Path) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".part")
    req = urllib.request.Request(url, headers={"User-Agent": "docsbrain"})
    with urllib.request.urlopen(req, timeout=60) as resp, tmp.open("wb") as fh:
        while chunk := resp.read(1 << 16):
            fh.write(chunk)
    tmp.replace(dest)


def _cached(url: str, cache: Path, offline: bool) -> Path | None:
    name = PurePosixPath(url.split("?", 1)[0]).name or "download"
    dest = cache / f"{hashlib.sha1(url.encode()).hexdigest()[:10]}-{name}"
    if dest.is_file():
        return dest
    if offline:
        log.warning("Image source %s is not cached; run sync once with network", url)
        return None
    try:
        log.info("Downloading %s", url)
        _download(url, dest)
    except OSError as exc:
        log.warning("Could not download %s: %s", url, exc)
        return None
    return dest


def collect(config: BrainConfig, cache: Path, offline: bool = False,
            warnings: list[str] | None = None) -> dict[str, tuple[str, bytes]]:
    """Product slug -> (vault-relative file, bytes) for every enabled product with an image."""
    im = config.images
    wanted = {p.slug: p.image for p in config.enabled_products() if p.image}
    if im is None or not wanted:
        return {}
    warnings = warnings if warnings is not None else []
    archive = None
    if im.archive:
        if im.archive.startswith("https://"):
            path = _cached(im.archive, cache, offline)
        else:
            path = config.root / im.archive
            path = path if path.is_file() else None
        if path:
            try:
                archive = zipfile.ZipFile(path)
            except zipfile.BadZipFile:
                warnings.append(f"images: {im.archive} is not a ZIP file")
                if im.archive.startswith("https://"):
                    path.unlink(missing_ok=True)
        if archive is None:
            warnings.append(f"images: archive {im.archive} unavailable; product images skipped")
            return {}
    out: dict[str, tuple[str, bytes]] = {}
    for slug, ref in wanted.items():
        data = None
        try:
            if archive is not None:
                data = archive.read(ref)
            elif ref.startswith("https://"):
                path = _cached(ref, cache, offline)
                data = path.read_bytes() if path else None
            else:
                data = (config.root / ref).read_bytes()
        except (KeyError, OSError):
            data = None
        if not data:
            warnings.append(f"images: {slug}: {ref} not found")
            continue
        ext = PurePosixPath(ref.split("?", 1)[0]).suffix.lower() or ".png"
        out[slug] = (f"{im.folder}/{slug}{ext}", data)
    if archive is not None:
        archive.close()
    return out


def write(out_dir: Path, images: dict[str, tuple[str, bytes]]) -> list[str]:
    """Copy images into the vault; returns vault-relative paths."""
    written = []
    for rel, data in images.values():
        path = out_dir / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        if not path.is_file() or path.read_bytes() != data:
            path.write_bytes(data)
        written.append(rel)
    return written

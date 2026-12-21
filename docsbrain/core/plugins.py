"""Install the Obsidian community plugins a brain suggests (``obsidian.plugins``).

Obsidian installs a community plugin by copying ``main.js``, ``manifest.json``
and (optionally) ``styles.css`` from the plugin's GitHub release into
``<vault>/.obsidian/plugins/<id>/`` and listing the id in
``.obsidian/community-plugins.json``. ``docsbrain plugins -y`` does the same,
and writes the brain's ``settings`` to the plugin's ``data.json`` only when the
vault has none yet, so changes made in Obsidian are kept.

Without ``-y`` nothing is downloaded or changed. Obsidian keeps community
plugins off in "Restricted mode" until you turn them on once per vault
(Settings > Community plugins).
"""

from __future__ import annotations

import json
import logging
import urllib.error
import urllib.request
from pathlib import Path

from .config import Plugin

log = logging.getLogger("docsbrain")

FILES = ("main.js", "manifest.json", "styles.css")
OPTIONAL = {"styles.css"}


def release_url(plugin: Plugin, name: str) -> str:
    if plugin.version:
        return f"https://github.com/{plugin.repo}/releases/download/{plugin.version}/{name}"
    return f"https://github.com/{plugin.repo}/releases/latest/download/{name}"


def explain(plugins: list[Plugin], vaults: list[Path]) -> str:
    lines = ["The brain suggests these Obsidian community plugins:", ""]
    for p in plugins:
        ver = p.version or "latest release"
        lines.append(f"  {p.id}  ({p.repo}, {ver})" + (f": {p.description}" if p.description else ""))
    lines += ["", "With -y, for each vault below, docsbrain would:",
              "  - download main.js, manifest.json and styles.css from the plugin's GitHub release",
              "    into .obsidian/plugins/<id>/ (replacing an older copy)",
              "  - add the id to .obsidian/community-plugins.json",
              "  - write the brain's plugin settings to data.json, only if the vault has none yet", ""]
    lines += [f"  {v}" for v in vaults]
    lines += ["", "Community plugins run code inside Obsidian; read each plugin's page before installing.",
              "Afterwards, turn community plugins on once in Obsidian (Settings > Community plugins) if asked,",
              "and reload the vault. Run again with -y to install (make plugins Y=1)."]
    return "\n".join(lines)


def _fetch(url: str) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "docsbrain"})
    with urllib.request.urlopen(req, timeout=60) as resp:
        return resp.read()


def install(plugins: list[Plugin], vault: Path, fetch=_fetch) -> int:
    """Install every plugin into ``vault``; returns 0 on success, 1 if any failed."""
    if not vault.is_dir():
        log.error("Vault %s not found; build it first (make sync)", vault)
        return 1
    cfg = vault / ".obsidian"
    status = 0
    enabled_path = cfg / "community-plugins.json"
    try:
        enabled = json.loads(enabled_path.read_text())
        enabled = enabled if isinstance(enabled, list) else []
    except (OSError, json.JSONDecodeError):
        enabled = []
    for p in plugins:
        files: dict[str, bytes] = {}
        try:
            for name in FILES:
                try:
                    files[name] = fetch(release_url(p, name))
                except urllib.error.HTTPError as exc:
                    if name in OPTIONAL and exc.code == 404:
                        continue
                    raise
            manifest = json.loads(files["manifest.json"])
        except (OSError, ValueError) as exc:
            log.error("Could not download %s from %s: %s", p.id, p.repo, exc)
            status = 1
            continue
        if manifest.get("id") != p.id:
            log.error("%s: the release's manifest id is %r, not %r; skipped", p.repo, manifest.get("id"), p.id)
            status = 1
            continue
        dest = cfg / "plugins" / p.id
        dest.mkdir(parents=True, exist_ok=True)
        for name, data in files.items():
            (dest / name).write_bytes(data)
        data_path = dest / "data.json"
        if p.settings and not data_path.exists():
            data_path.write_text(json.dumps(p.settings, indent=2) + "\n")
        if p.id not in enabled:
            enabled.append(p.id)
        log.info("Installed %s %s into %s", p.id, manifest.get("version", ""), dest)
    cfg.mkdir(parents=True, exist_ok=True)
    enabled_path.write_text(json.dumps(enabled, indent=2) + "\n")
    return status

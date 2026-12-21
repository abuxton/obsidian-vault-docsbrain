"""Open the brain in the Obsidian desktop app.

Obsidian's `obsidian://open?path=...` URI only works for folders it already
knows as vaults, and there is no official command to add one. Obsidian keeps
its vault list in `obsidian.json` in its config folder, so `docsbrain open`
registers the brain there (only when Obsidian is not running, because Obsidian
rewrites that file when it quits) and then opens `Home.md` through the URI.

Without `-y` it changes nothing and only explains what it would do, including
the exact command to run next, so nobody edits Obsidian's settings or quits
the app by accident.
"""

from __future__ import annotations

import json
import logging
import os
import secrets
import shutil
import subprocess
import sys
import time
import urllib.parse
from pathlib import Path

log = logging.getLogger("docsbrain")

INSTALL_HINTS = {
    "darwin": "brew install --cask obsidian",
    "linux": "flatpak install -y flathub md.obsidian.Obsidian   (or the AppImage/.deb from https://obsidian.md/download)",
    "win32": "winget install --id Obsidian.Obsidian -e",
}


def platform_key() -> str:
    if sys.platform.startswith("linux"):
        return "linux"
    return sys.platform


def config_dirs(home: Path | None = None) -> list[Path]:
    """Candidate Obsidian config folders for this platform, most likely first."""
    home = home or Path.home()
    plat = platform_key()
    if plat == "darwin":
        return [home / "Library" / "Application Support" / "obsidian"]
    if plat == "win32":
        appdata = os.environ.get("APPDATA")
        return [Path(appdata) / "obsidian"] if appdata else [home / "AppData" / "Roaming" / "obsidian"]
    xdg = os.environ.get("XDG_CONFIG_HOME")
    return [
        (Path(xdg) if xdg else home / ".config") / "obsidian",
        home / ".var" / "app" / "md.obsidian.Obsidian" / "config" / "obsidian",  # Flatpak
        home / "snap" / "obsidian" / "current" / ".config" / "obsidian",  # Snap
    ]


def find_config(home: Path | None = None) -> Path:
    """Path to obsidian.json: the first existing one, else the default location."""
    dirs = config_dirs(home)
    for d in dirs:
        if (d / "obsidian.json").exists():
            return d / "obsidian.json"
    for d in dirs:
        if d.is_dir():
            return d / "obsidian.json"
    return dirs[0] / "obsidian.json"


def is_installed() -> bool:
    plat = platform_key()
    if plat == "darwin":
        return any(p.exists() for p in (Path("/Applications/Obsidian.app"),
                                         Path.home() / "Applications" / "Obsidian.app"))
    if plat == "win32":
        local = os.environ.get("LOCALAPPDATA", "")
        return bool(local) and (Path(local) / "Programs" / "obsidian" / "Obsidian.exe").exists()
    if shutil.which("obsidian"):
        return True
    if shutil.which("flatpak"):
        r = subprocess.run(["flatpak", "info", "md.obsidian.Obsidian"], capture_output=True, check=False)
        if r.returncode == 0:
            return True
    return any(d.is_dir() for d in config_dirs())  # e.g. an AppImage that has run once


def is_running() -> bool:
    plat = platform_key()
    if plat == "win32":
        r = subprocess.run(["tasklist", "/FI", "IMAGENAME eq Obsidian.exe"], capture_output=True, text=True, check=False)
        return "Obsidian.exe" in r.stdout
    if not shutil.which("pgrep"):
        return False
    pattern = ["-x", "Obsidian"] if plat == "darwin" else ["-ix", "obsidian"]
    return subprocess.run(["pgrep", *pattern], capture_output=True, check=False).returncode == 0


def registered(config: Path, vault: Path) -> bool:
    if not config.exists():
        return False
    data = json.loads(config.read_text(encoding="utf-8") or "{}")
    target = str(vault.resolve())
    return any(v.get("path") == target for v in data.get("vaults", {}).values())


def register(config: Path, vault: Path) -> bool:
    """Add `vault` to Obsidian's vault list. Returns False if it was already there."""
    data = json.loads(config.read_text(encoding="utf-8") or "{}") if config.exists() else {}
    vaults = data.setdefault("vaults", {})
    target = str(vault.resolve())
    if any(v.get("path") == target for v in vaults.values()):
        return False
    vault_id = secrets.token_hex(8)
    while vault_id in vaults:
        vault_id = secrets.token_hex(8)
    vaults[vault_id] = {"path": target, "ts": int(time.time() * 1000)}
    config.parent.mkdir(parents=True, exist_ok=True)
    tmp = config.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data), encoding="utf-8")
    tmp.replace(config)
    return True


def open_uri(vault: Path) -> str:
    """The URI that opens the vault at its Home note (or the folder itself)."""
    home = vault.resolve() / "Home.md"
    target = home if home.exists() else vault.resolve()
    return "obsidian://open?path=" + urllib.parse.quote(str(target), safe="")


def launch(uri: str) -> None:
    plat = platform_key()
    if plat == "darwin":
        subprocess.run(["open", uri], check=True)
    elif plat == "win32":
        os.startfile(uri)  # type: ignore[attr-defined]
    else:
        subprocess.run(["xdg-open", uri], check=True)


def quit_obsidian() -> bool:
    """Quit Obsidian (macOS only). Returns True once it has stopped.

    Asks politely first (AppleScript `quit`, which may show a one-time macOS
    permission prompt), then falls back to SIGTERM, which Electron apps also
    treat as a normal quit.
    """
    if platform_key() != "darwin":
        return False
    subprocess.run(["osascript", "-e", 'quit app "Obsidian"'], capture_output=True, check=False)
    if _wait_stopped(10):
        return True
    log.info("Obsidian did not quit when asked; sending it a normal terminate signal")
    subprocess.run(["pkill", "-TERM", "-x", "Obsidian"], capture_output=True, check=False)
    return _wait_stopped(10)


def _wait_stopped(seconds: float) -> bool:
    for _ in range(int(seconds * 2)):
        if not is_running():
            time.sleep(1)  # let it finish writing obsidian.json
            return True
        time.sleep(0.5)
    return False


def next_step(built: bool, installed: bool, known: bool, running: bool,
              cmd: str = "make open", sync: str = "make sync") -> list[str]:
    """The exact commands to type next, given the current state. ``cmd`` is the make command
    that opens this vault (for example ``make open-atlas`` when a brain has several)."""
    yes, restart = f"{cmd} Y=1", f"{cmd} Y=1 RESTART=1"
    if not built:
        return ["The brain is not built yet. Run:", f"    {sync}", f"then run `{cmd}` again."]
    if not installed:
        hint = INSTALL_HINTS.get(platform_key(), "download it from https://obsidian.md/download")
        return ["Obsidian is not installed. Install it:", f"    {hint}", "then run:", f"    {yes}"]
    if known or not running:
        return ["To go ahead, run:", f"    {yes}"]
    if platform_key() == "darwin":
        return ["Obsidian is running, and it only reads its vault list when it starts. Either run",
                f"    {restart}",
                "to let this command quit Obsidian for you (unsaved work in Obsidian is saved as usual), or",
                "quit Obsidian yourself (Cmd+Q) and run:", f"    {yes}"]
    return ["Obsidian is running, and it only reads its vault list when it starts.",
            "Quit Obsidian, then run:", f"    {yes}"]


def usage(cmd: str = "make open", raw: str = "uv run docsbrain open") -> str:
    w = len(cmd) + 22
    return "\n".join([
        "Options (make passes options as VAR=1, not as -flags):",
        f"  {cmd:<{w}}explain only, change nothing (this screen)",
        f"  {cmd + ' Y=1':<{w}}do it",
        f"  {cmd + ' Y=1 RESTART=1':<{w}}do it, quitting a running Obsidian first (macOS)",
        f"  {raw} -y --restart   the same without make",
    ])


def explain(vault: Path, restart: bool = False, cmd: str = "make open", sync: str = "make sync",
            raw: str = "uv run docsbrain open") -> str:
    """What `docsbrain open -y` would do on this machine, without doing it."""
    config = find_config()
    target = vault.resolve()
    built = (vault / "Home.md").exists()
    installed = is_installed()
    known = registered(config, vault)
    running = is_running()
    lines = [
        f"{cmd}: open {vault.name} as a vault in the Obsidian desktop app.",
        "",
        "Nothing has been changed. When you confirm, this command will:",
    ]
    step = 1
    if running and (restart or not known):
        lines.append(f"  {step}. Quit Obsidian (only with RESTART=1, macOS), because Obsidian only reads its"
                     " vault list and settings when it starts.")
        step += 1
    if not known:
        lines.append(f"  {step}. Add {target} to Obsidian's vault list in")
        lines.append(f"     {config} (your other vaults and settings are kept).")
        step += 1
    lines.append(f"  {step}. Open Obsidian at the brain's Home note: {open_uri(vault)}")
    lines += [
        "",
        "On this machine now:",
        f"  brain built:              {'yes' if built else 'no'}",
        f"  Obsidian installed:       {'yes' if installed else 'no'}",
        f"  brain already a vault:    {'yes' if known else 'no'}",
        f"  Obsidian running:         {'yes' if running else 'no'}",
        "",
        *next_step(built, installed, known, running, cmd, sync),
        "",
        usage(cmd, raw),
    ]
    return "\n".join(lines)


def open_vault(vault: Path, restart: bool = False, cmd: str = "make open", sync: str = "make sync",
               others: list[Path] | None = None) -> int:
    """Register the brain with Obsidian if needed and open it. Returns an exit code.

    ``others`` (the brain's other vaults) are registered too when built, so links that open
    another vault (``obsidian://open?vault=...``) find it."""
    built = (vault / "Home.md").exists()
    installed = built and is_installed()
    if not (built and installed):
        log.error("\n".join(next_step(built, installed, False, False, cmd, sync)))
        return 2 if not built else 3
    config = find_config()
    uri = open_uri(vault)
    extra = [o for o in (others or []) if (o / "Home.md").exists() and not registered(config, o)]
    new = not registered(config, vault) or bool(extra)
    # With restart, quit a running Obsidian even when nothing is new: an open graph view
    # writes its old settings back over the ones a build just wrote.
    if (new or restart) and is_running():
        if not restart:
            log.error("\n".join(next_step(True, True, False, True, cmd, sync)))
            return 4
        log.info("Quitting Obsidian so it reloads the vaults and their settings")
        if not quit_obsidian():
            log.error("Could not quit Obsidian. Quit it yourself (Cmd+Q), then run:\n    %s Y=1", cmd)
            return 4
    if new:
        for v in [vault, *extra]:
            if register(config, v):
                log.info("Registered %s as an Obsidian vault (%s)", v.resolve(), config)
    log.info("Opening %s", uri)
    launch(uri)
    log.info("Done. Obsidian should now show the brain at Home.")
    return 0

import json
from pathlib import Path

from docsbrain.core import obsidian


def test_register_creates_config_and_is_idempotent(tmp_path: Path):
    config = tmp_path / "obsidian" / "obsidian.json"
    vault = tmp_path / "brain"
    vault.mkdir()
    assert not obsidian.registered(config, vault)
    assert obsidian.register(config, vault) is True
    assert obsidian.registered(config, vault)
    assert obsidian.register(config, vault) is False
    vaults = json.loads(config.read_text())["vaults"]
    assert len(vaults) == 1
    (vault_id, entry), = vaults.items()
    assert len(vault_id) == 16 and entry["path"] == str(vault.resolve()) and entry["ts"] > 0


def test_register_keeps_existing_vaults_and_settings(tmp_path: Path):
    config = tmp_path / "obsidian.json"
    config.write_text(json.dumps({"vaults": {"abc": {"path": "/x", "ts": 1, "open": True}}, "frame": "hidden"}))
    vault = tmp_path / "brain"
    vault.mkdir()
    obsidian.register(config, vault)
    data = json.loads(config.read_text())
    assert data["frame"] == "hidden"
    assert data["vaults"]["abc"] == {"path": "/x", "ts": 1, "open": True}
    assert len(data["vaults"]) == 2


def test_open_uri_targets_home_note(tmp_path: Path):
    vault = tmp_path / "my brain"
    vault.mkdir()
    assert obsidian.open_uri(vault).endswith("my%20brain")
    (vault / "Home.md").write_text("# Home")
    uri = obsidian.open_uri(vault)
    assert uri.startswith("obsidian://open?path=%2F")
    assert uri.endswith("my%20brain%2FHome.md")


def test_open_vault_needs_a_built_brain(tmp_path: Path):
    assert obsidian.open_vault(tmp_path) == 2


def test_open_without_yes_changes_nothing(tmp_path: Path, monkeypatch, capsys):
    from docsbrain import cli

    vault = tmp_path / "brain"
    vault.mkdir()
    (vault / "Home.md").write_text("# Home")
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "cfg"))
    monkeypatch.setenv("APPDATA", str(tmp_path / "cfg"))
    monkeypatch.setattr(obsidian, "launch", lambda uri: (_ for _ in ()).throw(AssertionError("launched")))
    monkeypatch.setattr(obsidian, "quit_obsidian", lambda: (_ for _ in ()).throw(AssertionError("quit")))
    assert cli.main(["open", "-o", str(vault)]) == 0
    out = capsys.readouterr().out
    assert "Nothing has been changed" in out and "-y" in out
    assert not list(tmp_path.rglob("obsidian.json"))


def test_next_step_gives_make_commands_for_a_running_obsidian(monkeypatch):
    monkeypatch.setattr(obsidian, "platform_key", lambda: "darwin")
    text = "\n".join(obsidian.next_step(built=True, installed=True, known=False, running=True))
    assert "make open Y=1 RESTART=1" in text
    assert "--restart" not in text
    assert obsidian.next_step(True, True, True, True)[-1].strip() == "make open Y=1"
    assert "make sync" in "\n".join(obsidian.next_step(False, True, False, False))


def test_next_step_names_the_vault_command(monkeypatch):
    monkeypatch.setattr(obsidian, "platform_key", lambda: "darwin")
    steps = obsidian.next_step(True, True, False, True, cmd="make open-atlas", sync="make sync VAULT=atlas")
    assert "    make open-atlas Y=1 RESTART=1" in steps and steps[-1].strip() == "make open-atlas Y=1"
    assert "make sync VAULT=atlas" in "\n".join(obsidian.next_step(False, True, False, False, "make open-atlas",
                                                                   "make sync VAULT=atlas"))


def test_restart_quits_obsidian_even_when_registered(tmp_path: Path, monkeypatch):
    vault = tmp_path / "brain"
    vault.mkdir()
    (vault / "Home.md").write_text("# Home")
    calls = []
    monkeypatch.setattr(obsidian, "is_installed", lambda: True)
    monkeypatch.setattr(obsidian, "find_config", lambda: tmp_path / "obsidian.json")
    monkeypatch.setattr(obsidian, "registered", lambda config, v: True)
    monkeypatch.setattr(obsidian, "is_running", lambda: True)
    monkeypatch.setattr(obsidian, "quit_obsidian", lambda: calls.append("quit") or True)
    monkeypatch.setattr(obsidian, "launch", lambda uri: calls.append("launch"))
    assert obsidian.open_vault(vault) == 0
    assert calls == ["launch"]
    calls.clear()
    assert obsidian.open_vault(vault, restart=True) == 0
    assert calls == ["quit", "launch"]

"""Отключение возвращает клиентские файлы, не теряя пользовательские изменения."""

import json
import os
from pathlib import Path

import pytest

from agent_engineering_kit.agent_kit_state import set_enabled
from agent_engineering_kit.client_restore import ClientJournal, publish_clients, restore_clients, track_exposure
from agent_engineering_kit.clients import (
    expose_native_instructions, expose_native_skills, register_native_mcp, sync_clients,
)
from agent_engineering_kit.client_models import sync_client_models
from agent_engineering_kit.io import write_if_changed
from agent_engineering_kit.paths import KitPaths
from agent_engineering_kit.errors import AgentKitError
from conftest import make_model_repository, model, write_yaml

REPOSITORY = Path(__file__).resolve().parents[1]


@pytest.fixture
def environment(tmp_path, monkeypatch):
    data = tmp_path / "data"
    paths = KitPaths(REPOSITORY, data, data / "runtime", data / "projects", data / "overrides")
    home = tmp_path / "home"
    monkeypatch.setattr(Path, "home", lambda: home)
    monkeypatch.setenv("CODEX_HOME", str(home / ".codex"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(home / ".config"))
    for name in ("CLAUDE_CONFIG_DIR", "CLINE_DIR", "CLINE_DATA_DIR", "CLINE_MCP_SETTINGS_PATH", "CLINE_PROVIDER_SETTINGS_PATH"):
        monkeypatch.delenv(name, raising=False)
    return paths, home


def files(home):
    if not home.exists():
        return {}
    return {str(path.relative_to(home)): ("link", str(path.readlink())) if path.is_symlink()
            else ("file", path.read_bytes())
            for path in home.rglob("*") if path.is_file() or path.is_symlink()}


def test_real_publication_disable_restores_exact_client_bytes(environment):
    paths, home = environment
    originals = {
        ".codex/AGENTS.md": b"# Personal\r\n",
        ".codex/config.toml": b'# Keep comment\r\nmodel = "personal/model"\r\n',
        ".claude/CLAUDE.md": b"# Personal Claude\n",
        ".claude.json": b'{"oauthAccount":{"accountUuid":"fixture"},"mcpServers":{"personal":{"command":"custom"}}}',
        ".config/opencode/opencode.jsonc": b'// personal comment\n{"theme":"personal","instructions":["user.md"],}\n',
        ".cline/data/settings/cline_mcp_settings.json": b'{"mcpServers":{"personal":{"command":"custom"}},"extra":true}',
    }
    for name, value in originals.items():
        path = home / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(value)
    baseline = files(home)
    sync_clients(REPOSITORY, paths)
    expose_native_skills(REPOSITORY, paths, home=home)
    expose_native_instructions(REPOSITORY, paths, home=home)
    register_native_mcp(REPOSITORY, paths)
    assert files(home) != baseline
    set_enabled(paths, False)
    report = restore_clients(REPOSITORY, paths, home=home)
    assert report.conflicts == []
    assert report.warnings == []
    assert files(home) == baseline
    assert restore_clients(REPOSITORY, paths, home=home).restored == []


def test_disable_removes_only_kit_created_files_and_empty_parents(environment):
    paths, home = environment
    expose_native_skills(REPOSITORY, paths, home=home)
    expose_native_instructions(REPOSITORY, paths, home=home)
    set_enabled(paths, False)
    assert restore_clients(REPOSITORY, paths, home=home).conflicts == []
    assert not home.exists()


def test_three_way_restore_keeps_new_user_settings(environment):
    paths, home = environment
    config = home / "config.json"
    config.parent.mkdir()
    config.write_text('{"theme":"original","instructions":["personal.md"]}')
    @publish_clients
    def publish(repository, paths):
        write_if_changed(config, '{"theme":"kit","instructions":["personal.md","kit.md"],"managed":true}')
    publish(REPOSITORY, paths)
    config.write_text('{"theme":"kit","instructions":["personal.md","kit.md","new.md"],"managed":true,"user":42}')
    set_enabled(paths, False)
    report = restore_clients(REPOSITORY, paths, home=home)
    assert report.conflicts == []
    assert json.loads(config.read_text()) == {"theme": "original", "instructions": ["personal.md", "new.md"], "user": 42}


def test_conflicting_user_value_is_preserved_and_reported(environment):
    paths, home = environment
    home.mkdir()
    target = home / "settings.json"
    target.write_text('{"model":"personal"}')
    @publish_clients
    def publish(repository, paths):
        write_if_changed(target, '{"model":"kit"}')
    publish(REPOSITORY, paths)
    target.write_text('{"model":"new-user-choice"}')
    set_enabled(paths, False)
    report = restore_clients(REPOSITORY, paths, home=home)
    assert report.conflicts == [str(target)]
    assert json.loads(target.read_text()) == {"model": "new-user-choice"}
    assert str(target) in ClientJournal(paths).document["entries"]


def test_text_merge_preserves_user_changes_outside_kit_block(environment):
    paths, home = environment
    target = home / ".codex/config.toml"
    target.parent.mkdir(parents=True)
    target.write_text('# User\nmodel = "personal"\n')
    @publish_clients
    def publish(repository, paths):
        write_if_changed(target, '# User\nmodel = "personal"\n\n# Kit\nmanaged = true\n')
    publish(REPOSITORY, paths)
    with target.open("a") as stream:
        stream.write('\n# Added later\nuser = true\n')
    set_enabled(paths, False)
    report = restore_clients(REPOSITORY, paths, home=home)
    assert report.conflicts == []
    assert 'managed = true' not in target.read_text()
    assert 'user = true' in target.read_text()


def test_disabled_publication_and_models_do_not_reconnect_clients(environment):
    paths, home = environment
    set_enabled(paths, False)
    assert sync_clients(REPOSITORY, paths) == []
    assert expose_native_skills(REPOSITORY, paths, home=home) == []
    assert expose_native_instructions(REPOSITORY, paths, home=home) == []
    register_native_mcp(REPOSITORY, paths)
    assert sync_client_models(REPOSITORY, paths)["codex"]["status"] == "DISABLED"
    assert not home.exists()


def test_windows_copy_fallback_is_restored(environment, monkeypatch):
    paths, home = environment
    def no_symlinks(*_args, **_kwargs):
        raise OSError("Windows policy forbids symlinks")
    monkeypatch.setattr(Path, "symlink_to", no_symlinks)
    expose_native_skills(REPOSITORY, paths, home=home)
    assert any((path / ".agent-kit-managed.json").exists() for path in (home / ".agents/skills").iterdir())
    set_enabled(paths, False)
    assert restore_clients(REPOSITORY, paths, home=home).conflicts == []
    assert not home.exists()


def test_changed_skill_copy_is_archived_before_removal(environment, monkeypatch):
    paths, home = environment
    def no_symlinks(*_args, **_kwargs):
        raise OSError("No symlinks")
    monkeypatch.setattr(Path, "symlink_to", no_symlinks)
    expose_native_skills(REPOSITORY, paths, home=home)
    copied = next((home / ".agents/skills").iterdir())
    extra = copied / "personal.txt"
    extra.write_text("user data")
    set_enabled(paths, False)
    report = restore_clients(REPOSITORY, paths, home=home)
    assert report.conflicts == []
    assert any("skill_recovery" in warning for warning in report.warnings)
    assert not copied.exists()
    import base64
    saved = ClientJournal(paths).document["skill_recovery"][str(copied)]["entries"]["personal.txt"]
    assert base64.b64decode(saved["data"]) == b"user data"


def test_disabled_launcher_does_not_read_credentials_or_start_process(environment):
    paths, _home = environment
    from agent_engineering_kit.mcp_launcher import launch, write_launch_contract
    import sys
    contract = write_launch_contract(paths, {"id": "sample", "args": [],
                                           "environment": {}, "required_environment": ["MISSING"]}, Path(sys.executable))
    set_enabled(paths, False)
    with pytest.raises(AgentKitError, match="Kit отключён"):
        launch(contract, paths=paths, exec_process=lambda *_: pytest.fail("Disabled Kit launched MCP"))


def test_journal_is_private_and_contains_no_symlink_traversal(environment):
    paths, home = environment
    home.mkdir()
    @publish_clients
    def publish(repository, paths):
        write_if_changed(home / "settings.json", '{"apiKey":"test-only-secret"}')
    publish(REPOSITORY, paths)
    journal = paths.secrets / "client-restore.json"
    if os.name == "posix":
        assert journal.stat().st_mode & 0o077 == 0
    assert not (paths.state / "client-restore.json").exists()
    assert ClientJournal(paths).document["version"] == 1


def test_legacy_disable_removes_known_kit_entries_preserving_user_data(environment):
    paths, home = environment
    config = home / ".claude.json"
    config.parent.mkdir()
    config.write_text(json.dumps({"oauthAccount": {"accountUuid": "fixture"}, "mcpServers": {
        "personal": {"command": "user-mcp"}, "agent-kit-sonarqube": {"command": "docker"}}}))
    bridge = home / ".codex/AGENTS.md"
    bridge.parent.mkdir()
    bridge.write_text("# User\n<!-- agent-engineering-kit:start -->\nKit\n<!-- agent-engineering-kit:end -->\n")
    set_enabled(paths, False)
    report = restore_clients(REPOSITORY, paths, home=home)
    assert report.warnings
    assert report.conflicts == []
    assert bridge.read_text() == "# User\n"
    assert json.loads(config.read_text()) == {"oauthAccount": {"accountUuid": "fixture"}, "mcpServers": {"personal": {"command": "user-mcp"}}}


def test_model_adapters_restore_overwritten_provider_and_credentials(environment, tmp_path):
    paths, home = environment
    repository = make_model_repository(tmp_path, REPOSITORY, [])
    write_yaml(repository / "models/corporate.yaml", {
        "version": 1, "enabled": True,
        "providers": [{"id": "company-ai", "base_url": "https://kit.example.test/v1", "api_key_env": "COMPANY_AI_KEY"}],
        "models": [model("company-coder", "company-ai")],
    })
    config = home / ".config/opencode/opencode.json"
    config.parent.mkdir(parents=True)
    config.write_text(json.dumps({"providers": {"company-ai": {
        "name": "personal", "settings": {"baseURL": "https://original.example.test", "apiKey": "test-only-key"}, "models": {},
    }}}))
    providers = home / ".cline/data/settings/providers.json"
    providers.parent.mkdir(parents=True)
    providers.write_text(json.dumps({"providers": {"company-ai": {"settings": {"apiKey": "test-only-key"}, "updatedAt": "old"}}}))
    baseline = files(home)
    sync_client_models(repository, paths, home=home)
    assert files(home) != baseline
    set_enabled(paths, False)
    report = restore_clients(repository, paths, home=home)
    assert report.conflicts == report.warnings == []
    assert files(home) == baseline


def test_enable_cycle_uses_new_user_baseline(environment):
    paths, home = environment
    target = home / ".codex/AGENTS.md"
    target.parent.mkdir(parents=True)
    target.write_text("# Original\n")
    for content in ("# Original\n", "# User changed while disabled\n"):
        target.write_text(content)
        set_enabled(paths, True)
        expose_native_instructions(REPOSITORY, paths, home=home)
        set_enabled(paths, False)
        assert restore_clients(REPOSITORY, paths, home=home).conflicts == []
        assert target.read_text() == content


def test_restore_uses_recorded_custom_homes_after_environment_changes(environment, tmp_path, monkeypatch):
    paths, home = environment
    profile = tmp_path / "custom-profile"
    codex = profile / "codex"
    claude = profile / "claude"
    codex.mkdir(parents=True)
    (codex / "AGENTS.override.md").write_text("# Original override\n")
    monkeypatch.setenv("CODEX_HOME", str(codex))
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(claude))
    before = files(profile)
    expose_native_instructions(REPOSITORY, paths, home=home)
    monkeypatch.setenv("CODEX_HOME", str(home / "other-codex"))
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(home / "other-claude"))
    set_enabled(paths, False)
    assert restore_clients(REPOSITORY, paths, home=home).conflicts == []
    assert files(profile) == before


def test_invalid_private_journal_fails_without_modifying_clients(environment):
    paths, home = environment
    home.mkdir()
    target = home / "config.json"
    target.write_text('{"personal":true}')
    journal = ClientJournal(paths)
    journal.path.write_text("invalid-private-journal")
    journal.path.chmod(0o600)
    with pytest.raises(AgentKitError, match="журнал"):
        restore_clients(REPOSITORY, paths, home=home)
    assert target.read_text() == '{"personal":true}'


def test_jsonc_restore_preserves_urls_and_user_changes(environment):
    paths, home = environment
    target = home / "config.jsonc"
    home.mkdir()
    target.write_text('{"theme":"original","url":"https://example.test/a/*literal*/b"}')
    @publish_clients
    def publish(repository, paths):
        write_if_changed(target, '{"theme":"kit","url":"https://example.test/a/*literal*/b"}')
    publish(REPOSITORY, paths)
    target.write_text('// comment\n{"theme":"kit","url":"https://example.test/a/*literal*/b","personal":true,}')
    set_enabled(paths, False)
    report = restore_clients(REPOSITORY, paths, home=home)
    assert report.conflicts == []
    assert json.loads(target.read_text()) == {"theme": "original", "url": "https://example.test/a/*literal*/b", "personal": True}


def test_disabled_resync_restores_clients_without_install_or_publication(environment, monkeypatch):
    paths, home = environment
    expose_native_instructions(REPOSITORY, paths, home=home)
    set_enabled(paths, False)
    import agent_engineering_kit.resync as module
    from agent_engineering_kit.result import ValidationResult
    monkeypatch.setattr(module, "validate", lambda *_a, **_kw: ValidationResult())
    monkeypatch.setattr(module, "sync_repository_env", lambda *_a, **_kw: [])
    def forbidden(*_args, **_kwargs):
        pytest.fail("Disabled Kit must not install or publish clients")
    monkeypatch.setattr(module.SecurityToolManager, "install", forbidden)
    monkeypatch.setattr(module, "sync_clients", forbidden)
    monkeypatch.setattr(module, "register_native_mcp", forbidden)
    report = module.resync(REPOSITORY, paths, update_kit=False)
    assert report.clients == []
    assert not home.exists()


def test_markdown_merge_keeps_new_user_text_with_windows_line_endings(environment):
    paths, home = environment
    target = home / ".codex/AGENTS.md"
    target.parent.mkdir(parents=True)
    target.write_bytes(b"# Original\r\n")
    expose_native_instructions(REPOSITORY, paths, home=home)
    current = target.read_text(encoding="utf-8").replace("# Original", "# User changed title")
    target.write_bytes(current.replace("\n", "\r\n").encode("utf-8"))
    set_enabled(paths, False)
    report = restore_clients(REPOSITORY, paths, home=home)
    assert report.conflicts == []
    assert "User changed title" in target.read_text()
    assert "agent-engineering-kit:start" not in target.read_text()


def test_cli_disable_enable_disable_is_reversible(environment, monkeypatch, capsys, tmp_path):
    paths, home = environment
    from agent_engineering_kit.cli import run
    monkeypatch.setenv("AGENT_KIT_DATA_HOME", str(paths.data))
    monkeypatch.setenv("AGENT_KIT_REPOSITORY", str(REPOSITORY))
    monkeypatch.chdir(tmp_path)
    target = home / ".codex/AGENTS.md"
    target.parent.mkdir(parents=True)
    target.write_bytes(b"# Personal\r\n")
    before = files(home)
    assert run(["enable"]) == 0
    assert files(home) != before
    capsys.readouterr()
    assert run(["disable"]) == 0
    assert "отключён" in capsys.readouterr().out
    assert files(home) == before
    assert run(["disable"]) == 0
    assert files(home) == before


def test_modified_claude_account_after_publication_is_preserved(environment):
    paths, home = environment
    home.mkdir()
    target = home / ".claude.json"
    target.write_text('{"oauthAccount":{"accountUuid":"original"},"mcpServers":{}}')
    register_native_mcp(REPOSITORY, paths)
    current = json.loads(target.read_text(encoding="utf-8"))
    current["oauthAccount"] = {"accountUuid": "new-user-session"}
    current["projects"] = {"/work": {"hasTrustDialogAccepted": True}}
    target.write_text(json.dumps(current), encoding="utf-8")
    set_enabled(paths, False)
    report = restore_clients(REPOSITORY, paths, home=home)
    assert report.conflicts == []
    restored = json.loads(target.read_text(encoding="utf-8"))
    assert restored["oauthAccount"] == current["oauthAccount"]
    assert restored["projects"] == current["projects"]
    assert restored["mcpServers"] == {}
    if os.name == "posix":
        assert target.stat().st_mode & 0o077 == 0


def test_repeated_publication_does_not_rollback_new_login_or_user_settings(environment):
    paths, home = environment
    target = home / "config.json"
    home.mkdir()
    target.write_text('{"oauthAccount":"old-session","theme":"personal"}')
    @publish_clients
    def publish(repository, paths, revision):
        current = json.loads(target.read_text())
        write_if_changed(target, json.dumps({**current, "kitRevision": revision}))
    publish(REPOSITORY, paths, 1)
    target.write_text('{"oauthAccount":"new-session","theme":"new-user-theme","kitRevision":1,"personal":true}')
    publish(REPOSITORY, paths, 2)
    publish(REPOSITORY, paths, 3)
    set_enabled(paths, False)
    report = restore_clients(REPOSITORY, paths, home=home)
    assert report.conflicts == []
    assert json.loads(target.read_text()) == {"oauthAccount": "new-session", "theme": "new-user-theme", "personal": True}
    if os.name == "posix":
        assert target.stat().st_mode & 0o077 == 0


def test_reasserting_same_kit_value_preserves_intermediate_user_choice(environment):
    paths, home = environment
    target = home / "config.json"
    home.mkdir()
    target.write_text('{"theme":"original"}')
    @publish_clients
    def publish(repository, paths):
        write_if_changed(target, '{"theme":"kit"}')
    publish(REPOSITORY, paths)
    target.write_text('{"theme":"new-user-choice"}')
    publish(REPOSITORY, paths)
    set_enabled(paths, False)
    report = restore_clients(REPOSITORY, paths, home=home)
    assert report.conflicts == []
    assert json.loads(target.read_text()) == {"theme": "new-user-choice"}

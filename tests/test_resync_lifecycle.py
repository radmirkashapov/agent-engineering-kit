"""Повторная публикация не создаёт соединений MCP и событий file watchers."""

import json
import subprocess
import sys
from pathlib import Path

import pytest

from agent_engineering_kit.clients import (
    _managed_link, _sync_claude_code_mcp, expose_native_instructions,
    expose_native_skills, register_native_mcp, sync_clients,
)
from agent_engineering_kit.errors import AgentKitError
from agent_engineering_kit.io import write_if_changed
from agent_engineering_kit.mcp_launcher import write_launch_contract
from agent_engineering_kit.paths import KitPaths
from agent_engineering_kit.process import CommandResult
from agent_engineering_kit.resync import _resync_lock
from conftest import write_yaml

REPOSITORY = Path(__file__).resolve().parents[1]


def paths_for(tmp_path):
    data = tmp_path / "data with spaces"
    return KitPaths(REPOSITORY, data, data / "runtime", data / "projects", data / "overrides")


def snapshot(root):
    return {str(path.relative_to(root)): (path.lstat().st_mtime_ns, path.lstat().st_ino)
            for path in root.rglob("*")}


def test_unchanged_write_does_not_replace_file(tmp_path):
    target = tmp_path / "config.json"
    assert write_if_changed(target, "кириллица\n")
    before = target.stat()
    assert not write_if_changed(target, "кириллица\n")
    assert target.stat().st_mtime_ns == before.st_mtime_ns
    assert target.stat().st_ino == before.st_ino
    assert write_if_changed(target, "changed\n")
    assert target.read_bytes() == b"changed\n"


def test_repeated_publication_preserves_watched_files(tmp_path, monkeypatch):
    paths = paths_for(tmp_path)
    home = tmp_path / "home"
    monkeypatch.setenv("CODEX_HOME", str(home / ".codex"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(home / ".config"))
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    write_yaml(paths.overrides / "global/model-enforcement.yaml", {"version": 1, "enabled": False})

    def publish():
        sync_clients(REPOSITORY, paths)
        expose_native_skills(REPOSITORY, paths, home=home)
        expose_native_instructions(REPOSITORY, paths, home=home)

    publish()
    before = snapshot(paths.installations), snapshot(home)
    for _ in range(3):
        publish()
        assert (snapshot(paths.installations), snapshot(home)) == before


def test_windows_copy_fallback_preserves_scripts_and_updates_drift(tmp_path, monkeypatch):
    paths = paths_for(tmp_path)
    source = paths.installations / "shared/source"
    target = tmp_path / "home/skills/sample"
    source.mkdir(parents=True)
    (source / "SKILL.md").write_text("# Skill\n", encoding="utf-8")
    script = source / "scripts/run.py"
    script.parent.mkdir()
    script.write_text("print(1)\n")
    def no_symlinks(*_args, **_kwargs):
        raise OSError("Windows symlinks unavailable")
    monkeypatch.setattr(Path, "symlink_to", no_symlinks)
    _managed_link(target, source, paths)
    before = snapshot(target)
    for _ in range(3):
        _managed_link(target, source, paths)
        assert snapshot(target) == before
    script.write_text("print(2)\n")
    _managed_link(target, source, paths)
    assert (target / "scripts/run.py").read_text() == "print(2)\n"
    script.unlink()
    _managed_link(target, source, paths)
    assert not (target / "scripts/run.py").exists()


def test_unchanged_launcher_contract_keeps_file_identity(tmp_path):
    paths = paths_for(tmp_path)
    item = {"id": "sonarqube", "args": ["run", "--rm", "image"], "environment": {}, "required_environment": []}
    contract = write_launch_contract(paths, item, Path(sys.executable))
    before = contract.stat()
    for _ in range(3):
        write_launch_contract(paths, item, Path(sys.executable))
    assert contract.stat().st_mtime_ns == before.st_mtime_ns
    assert contract.stat().st_ino == before.st_ino


@pytest.mark.parametrize("recover_from_error", [False, True])
def test_registration_never_probes_or_starts_mcp(tmp_path, monkeypatch, recover_from_error):
    paths = paths_for(tmp_path)
    home = tmp_path / "home"
    monkeypatch.setattr(Path, "home", lambda: home)
    monkeypatch.setenv("CODEX_HOME", str(home / ".codex"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(home / ".config"))
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    monkeypatch.setenv("SONARQUBE_TOKEN", "test-only-token")
    monkeypatch.setenv("SONARQUBE_URL", "https://sonar.example.test")
    write_yaml(paths.overrides / "global/access.yaml", {"version": 1, "mcp": {"allow": ["sonarqube"], "block": []}})
    from agent_engineering_kit.mcp_manager import McpManager
    from agent_engineering_kit.projects import LogicalProject
    root = tmp_path / "project"
    root.mkdir()
    (root / "sonar-project.properties").touch()
    project = LogicalProject(root, root / ".ai-team/project.yaml", {
        "id": "project", "repositories": [{"id": "root", "path": "."}],
    })
    monkeypatch.setattr(McpManager, "executable", lambda *_: Path(sys.executable))
    monkeypatch.setattr(McpManager, "_docker_ready", lambda *_: True)
    calls = []
    def runner(args, **_kwargs):
        calls.append(list(args))
        assert "mcp" not in args and "run" not in args, "Registration must not connect to servers"
        return CommandResult(tuple(args), 0, "", "")
    if recover_from_error:
        from agent_engineering_kit.component_state import Lifecycle, write_state
        from agent_engineering_kit.catalog import resolve_desired
        write_state(paths, 'mcp', 'sonarqube', Lifecycle.ERROR, reason='registry unavailable test-only-token')
        state = register_native_mcp(REPOSITORY, paths, project=project, access_profile="administrator", runner=runner)
        rows = [row for row in json.loads(state.read_text(encoding="utf-8"))["registrations"] if row.get('mcp') == 'sonarqube' and row.get('status') == 'ERROR']
        assert len(rows) == 4
        assert all('registry unavailable' in row['reason'] for row in rows)
        assert 'test-only-token' not in state.read_text(encoding="utf-8")
        manager = McpManager(REPOSITORY, paths, runner=runner)
        sonar = next(row for row in resolve_desired(REPOSITORY, 'mcp') if row[0]['id'] == 'sonarqube')
        manager.desired = lambda *a, **kw: [sonar]
        assert manager.install(project=project).ok
        assert not any('pull' in call for call in calls)
    state = register_native_mcp(REPOSITORY, paths, project=project, access_profile="administrator", runner=runner)
    # Injected runner deliberately selects an isolated config home.
    config = paths.data / "test-home/.claude.json"
    assert "agent-kit-sonarqube" in json.loads(config.read_text(encoding="utf-8"))["mcpServers"]
    before = snapshot(paths.installations), snapshot(paths.data / "test-home")
    for _ in range(5):
        register_native_mcp(REPOSITORY, paths, project=project, access_profile="administrator", runner=runner)
    assert (snapshot(paths.installations), snapshot(paths.data / "test-home")) == before
    assert all(not row.get("changed") for row in json.loads(state.read_text(encoding="utf-8"))["registrations"])


def test_claude_merge_preserves_auth_project_state_and_custom_config_dir(tmp_path):
    paths = paths_for(tmp_path)
    profile = tmp_path / "custom claude"
    config = profile / ".claude.json"
    document = {"oauthAccount": {"accountUuid": "fixture"}, "projects": {"/work": {"mcpServers": {"project": {}}}},
                "mcpServers": {"user": {"command": "user-mcp"}, "agent-kit-obsolete": {"command": "old"}}}
    profile.mkdir()
    config.write_text(json.dumps(document))
    status, changed, _ = _sync_claude_code_mcp(paths, {}, None, {}, home=tmp_path,
                                             environment={"CLAUDE_CONFIG_DIR": str(profile)})
    assert status == "SYNCED" and changed
    assert json.loads(config.read_text()) == {**document, "mcpServers": {"user": {"command": "user-mcp"}}}
    assert _sync_claude_code_mcp(paths, {}, None, {}, home=tmp_path,
                               environment={"CLAUDE_CONFIG_DIR": str(profile)})[1] is False


def test_resync_lock_rejects_nested_and_concurrent_processes_and_releases(tmp_path):
    paths = paths_for(tmp_path)
    with _resync_lock(paths):
        with pytest.raises(AgentKitError, match="уже выполняется"):
            with _resync_lock(paths):
                pytest.fail("Nested resync acquired the lock")
        program = (
            "import sys\nfrom pathlib import Path\n"
            "from agent_engineering_kit.paths import KitPaths\n"
            "from agent_engineering_kit.resync import _resync_lock\n"
            "from agent_engineering_kit.errors import AgentKitError\n"
            "data=Path(sys.argv[1]); paths=KitPaths(data, data, data/'runtime', data/'projects', data/'overrides')\n"
            "try:\n    with _resync_lock(paths): sys.exit(9)\n"
            "except AgentKitError: sys.exit(0)\n"
        )
        completed = subprocess.run([sys.executable, "-c", program, str(paths.data)], capture_output=True, timeout=15)
        assert completed.returncode == 0, completed.stderr
    with pytest.raises(RuntimeError):
        with _resync_lock(paths):
            raise RuntimeError("test release after failure")
    with _resync_lock(paths):
        pass

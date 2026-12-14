from pathlib import Path

import pytest

import agent_engineering_kit.executables as executables
from agent_engineering_kit.executables import managed_executable
from agent_engineering_kit.mcp_manager import McpManager
from agent_engineering_kit.paths import KitPaths
from agent_engineering_kit.security_tools import SecurityToolManager
from agent_engineering_kit.errors import AgentKitError


@pytest.mark.parametrize("command", ["gitleaks", "semgrep", "skillevaluator", "skillspector", "bumblebee", "uvx", "docker", "scanner.v2", "scanner.exe"])
def test_all_managed_binary_lookups_share_windows_exe_rules(tmp_path, monkeypatch, command):
    monkeypatch.setattr(executables.platform, "system", lambda: "Windows")
    paths = KitPaths(tmp_path, tmp_path / "data with spaces", tmp_path / "runtime", tmp_path / "projects", tmp_path / "overrides")
    for kind, manager in (("security", SecurityToolManager(tmp_path, paths)), ("mcp", McpManager(tmp_path, paths))):
        name = command if command.endswith(".exe") else command + ".exe"
        binary = paths.installations / kind / "fixture/bin" / name
        binary.parent.mkdir(parents=True)
        binary.touch()
        item = {"id": "fixture", "command": command, "installation": {"type": "uv-tool"}}
        assert manager.executable(item) == binary


def test_posix_does_not_infer_exe_and_windows_prefers_exe(tmp_path, monkeypatch):
    plain, exe = tmp_path / "scanner.v2", tmp_path / "scanner.v2.exe"
    exe.touch()
    monkeypatch.setattr(executables.platform, "system", lambda: "Linux")
    assert managed_executable(tmp_path, "scanner.v2") is None
    plain.touch()
    assert managed_executable(tmp_path, "scanner.v2") == plain
    monkeypatch.setattr(executables.platform, "system", lambda: "Windows")
    assert managed_executable(tmp_path, "scanner.v2") == exe


def test_windows_git_bash_is_resolved_from_git_distribution(tmp_path, monkeypatch):
    root = tmp_path / 'Git with spaces'
    git = root / 'cmd/git.exe'
    bash = root / 'bin/bash.exe'
    git.parent.mkdir(parents=True)
    bash.parent.mkdir(parents=True)
    git.touch()
    bash.touch()
    monkeypatch.setattr(executables.shutil, 'which', lambda command: str(git) if command == 'git' else 'WSL bash.exe')
    assert executables.windows_git_bash() == bash
    bash.unlink()
    from agent_engineering_kit.process import CommandResult
    with pytest.raises(AgentKitError, match='Git Bash'):
        executables.windows_git_bash(runner=lambda command, **_kwargs: CommandResult(tuple(command), 0, str(root / 'mingw64/libexec/git-core'), ''))

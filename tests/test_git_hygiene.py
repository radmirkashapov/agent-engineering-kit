from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from agent_engineering_kit.git_hygiene import GITLEAKS_FINDINGS_EXIT_CODE, validate_git_hygiene


IGNORE = """models/user.local.yaml
models/*.local.yaml
overrides/local/
.local/
.runtime/
clients/**/generated/
.env
.env.*
!.env.example
mcp-creds.env
mcp-creds.*.env
!mcp-creds.example.env
skills.env
skills.*.env
skills-creds.env
skills-creds.*.env
!skills-creds.example.env
skiils-creds.env
secrets/
*.token
*.secret
*.pem
*.key
"""


@pytest.fixture
def repository(tmp_path: Path) -> Path:
    subprocess.run(["git", "init", "-q", tmp_path], check=True)
    (tmp_path / ".gitignore").write_text(IGNORE, encoding="utf-8")
    subprocess.run(["git", "-C", tmp_path, "add", ".gitignore"], check=True)
    return tmp_path


@pytest.mark.parametrize(
    "name",
    ["models/user.local.yaml", "overrides/local/skill.yaml", ".runtime/state", "clients/codex/generated/state.json"],
)
def test_local_only_tracked_fails(repository: Path, name: str) -> None:
    path = repository / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("local", encoding="utf-8")
    subprocess.run(["git", "-C", repository, "add", "-f", name], check=True)
    assert not validate_git_hygiene(repository).ok


def test_secret_tracked_fails(repository: Path) -> None:
    (repository / "credentials.token").write_text("not-a-real-secret", encoding="utf-8")
    subprocess.run(["git", "-C", repository, "add", "-f", "credentials.token"], check=True)
    assert not validate_git_hygiene(repository).ok


@pytest.mark.parametrize("name", ["mcp-creds.env", "mcp-creds.work.env"])
def test_git_hygiene_rejects_tracked_mcp_credentials(repository: Path, name: str) -> None:
    path = repository / name
    path.write_text("TOKEN=fixture-value\n", encoding="utf-8")
    subprocess.run(["git", "-C", repository, "add", "-f", name], check=True)
    result = validate_git_hygiene(repository)
    assert any(f"Потенциальный secret tracked/staged: {name}" in diagnostic.message for diagnostic in result.diagnostics)


def test_git_hygiene_rejects_deleted_staged_mcp_credentials(repository: Path) -> None:
    path = repository / "mcp-creds.env"
    path.write_text("TOKEN=fixture-value\n", encoding="utf-8")
    subprocess.run(["git", "-C", repository, "add", "-f", path.name], check=True)
    path.unlink()

    result = validate_git_hygiene(repository)
    assert not result.ok
    assert any("Потенциальный secret tracked/staged: mcp-creds.env" in diagnostic.message for diagnostic in result.diagnostics)


def test_git_hygiene_accepts_mcp_credential_example(repository: Path) -> None:
    path = repository / "mcp-creds.example.env"
    path.write_text("TOKEN=\n", encoding="utf-8")
    subprocess.run(["git", "-C", repository, "add", "mcp-creds.example.env"], check=True)
    assert validate_git_hygiene(repository).ok
    assert subprocess.run(["git", "-C", repository, "check-ignore", "-q", "mcp-creds.example.env"]).returncode == 1


def test_clean_repository_passes(repository: Path) -> None:
    assert validate_git_hygiene(repository).ok


def test_missing_optional_gitleaks_does_not_hide_staged_secret(repository, tmp_path):
    from agent_engineering_kit.paths import KitPaths

    paths = KitPaths(repository, tmp_path, tmp_path / 'runtime', tmp_path / 'projects', tmp_path / 'overrides')
    (repository / 'settings.txt').write_text('api_key = ' + 'A' * 32, encoding='utf-8')
    subprocess.run(['git', '-C', repository, 'add', 'settings.txt'], check=True)
    result = validate_git_hygiene(repository, paths)
    assert not result.ok
    assert any(item.severity == 'ERROR' and 'literal secret' in item.message for item in result.diagnostics)


@pytest.mark.parametrize('required', [False, True])
def test_gitleaks_findings_remain_errors_in_optional_and_required_modes(repository, tmp_path, monkeypatch, required):
    from agent_engineering_kit.paths import KitPaths
    from agent_engineering_kit.security_tools import SecurityToolManager

    paths = KitPaths(repository, tmp_path, tmp_path / 'runtime', tmp_path / 'projects', tmp_path / 'overrides')
    binary = tmp_path / 'gitleaks.exe'
    binary.touch()
    monkeypatch.setattr(SecurityToolManager, 'executable', lambda *_: binary)
    original = subprocess.run

    def run(args, **kwargs):
        if args[0] == str(binary):
            assert args[-2:] == ['--exit-code', str(GITLEAKS_FINDINGS_EXIT_CODE)]
            return subprocess.CompletedProcess(args, GITLEAKS_FINDINGS_EXIT_CODE)
        return original(args, **kwargs)

    monkeypatch.setattr(subprocess, 'run', run)
    result = validate_git_hygiene(repository, paths, require_gitleaks=required)
    assert not result.ok
    assert sum(item.severity == 'ERROR' and 'обнаружил secret' in item.message for item in result.diagnostics) == 2


@pytest.mark.parametrize('required', [False, True])
@pytest.mark.parametrize('failure', ['launch', 'exit'])
def test_unavailable_scanner_warns_by_default_and_fails_when_required(repository, tmp_path, monkeypatch, required, failure):
    from agent_engineering_kit.paths import KitPaths
    from agent_engineering_kit.security_tools import SecurityToolManager

    paths = KitPaths(repository, tmp_path, tmp_path / 'runtime', tmp_path / 'projects', tmp_path / 'overrides')
    binary = tmp_path / 'gitleaks.exe'
    binary.touch()
    monkeypatch.setattr(SecurityToolManager, 'executable', lambda *_: binary)
    original = subprocess.run

    def run(args, **kwargs):
        if args[0] == str(binary):
            if failure == 'launch':
                raise OSError('executable blocked')
            return subprocess.CompletedProcess(args, 2)
        return original(args, **kwargs)

    monkeypatch.setattr(subprocess, 'run', run)
    result = validate_git_hygiene(repository, paths, require_gitleaks=required)
    assert result.ok is not required
    assert any(item.severity == ('ERROR' if required else 'WARNING') and 'Managed Gitleaks' in item.message
               for item in result.diagnostics)


def test_static_preflight_skips_broken_binary_and_still_rejects_secrets(repository, tmp_path, monkeypatch):
    from agent_engineering_kit.paths import KitPaths
    from agent_engineering_kit.security_tools import SecurityToolManager

    paths = KitPaths(repository, tmp_path, tmp_path / "runtime", tmp_path / "projects", tmp_path / "overrides")
    monkeypatch.setattr(SecurityToolManager, "executable", lambda *_: pytest.fail("Do not resolve unverified binary"))
    assert validate_git_hygiene(repository, paths, run_gitleaks=False).ok
    (repository / "credentials.token").write_text("fixture")
    subprocess.run(["git", "-C", repository, "add", "-f", "credentials.token"], check=True)
    assert not validate_git_hygiene(repository, paths, run_gitleaks=False).ok
    assert not validate_git_hygiene(repository, paths, run_gitleaks=False, require_gitleaks=True).ok


def test_windows_managed_gitleaks_exe_is_used_for_both_scans(repository, tmp_path, monkeypatch):
    from agent_engineering_kit.paths import KitPaths
    import agent_engineering_kit.security_tools as security_tools
    data = tmp_path / "data"
    paths = KitPaths(repository, data, data / "runtime", data / "projects", data / "overrides")
    binary = paths.installations / "security/gitleaks/bin/gitleaks.exe"
    binary.parent.mkdir(parents=True)
    binary.touch()
    monkeypatch.setattr(security_tools.platform, "system", lambda: "Windows")
    run = subprocess.run
    calls = []

    def fake_run(args, **kwargs):
        if args[0] == str(binary):
            calls.append(args)
            return subprocess.CompletedProcess(args, 0)
        return run(args, **kwargs)

    monkeypatch.setattr(subprocess, "run", fake_run)
    result = validate_git_hygiene(repository, paths, require_gitleaks=True)
    assert result.ok
    assert [args[1] for args in calls] == ["git", "stdin"]


@pytest.mark.parametrize("name", ["nested/mcp-creds.env", "nested/deep/mcp-creds.work.env"])
@pytest.mark.parametrize("state", ["tracked", "staged", "staged-deleted"])
def test_nested_credentials_are_rejected_in_index(repository, name, state):
    path = repository / name
    path.parent.mkdir(parents=True)
    path.write_text("TOKEN=fixture\n")
    subprocess.run(["git", "-C", repository, "add", "-f", name], check=True)
    if state == "tracked":
        subprocess.run(["git", "-C", repository, "-c", "user.name=Test", "-c", "user.email=test@example.invalid", "commit", "-qm", "fixture"], check=True)
    elif state == "staged-deleted":
        path.unlink()
    result = validate_git_hygiene(repository)
    assert any(f"Потенциальный secret tracked/staged: {name}" in row.message for row in result.diagnostics)


def test_nested_credential_example_is_allowed(repository):
    path = repository / "nested/mcp-creds.example.env"
    path.parent.mkdir()
    path.write_text("TOKEN=\n")
    subprocess.run(["git", "-C", repository, "add", str(path)], check=True)
    assert validate_git_hygiene(repository).ok


@pytest.mark.parametrize("deleted", [False, True])
def test_unicode_nested_credentials_are_rejected_with_default_git_quoting(repository, deleted):
    name = "секреты/mcp-creds.env"
    path = repository / name
    path.parent.mkdir()
    path.write_text("TOKEN=fixture\n", encoding="utf-8")
    subprocess.run(["git", "-C", repository, "config", "core.quotePath", "true"], check=True)
    subprocess.run(["git", "-C", repository, "add", "-f", name], check=True)
    if deleted:
        path.unlink()

    result = validate_git_hygiene(repository)
    assert not result.ok
    assert any("mcp-creds.env" in row.message for row in result.diagnostics)

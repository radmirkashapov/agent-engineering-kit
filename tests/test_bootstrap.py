from __future__ import annotations

import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys

import pytest


REPOSITORY = Path(__file__).resolve().parents[1]


def test_powershell_scripts_have_utf8_bom_for_windows_powershell_51() -> None:
    for path in (REPOSITORY / "bootstrap").glob("*.ps1"):
        assert path.read_bytes().startswith(b"\xef\xbb\xbf"), path.name
        assert path.read_text(encoding="utf-8-sig").startswith('$ErrorActionPreference = "Stop"')


def test_posix_installer_registers_the_checkout_as_canonical_repository(tmp_path: Path) -> None:
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    fake_python = fake_bin / "python3"
    fake_python.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    fake_python.chmod(fake_python.stat().st_mode | stat.S_IXUSR)
    data = tmp_path / "data"
    environment = {
        **os.environ,
        "AGENT_KIT_DATA_HOME": str(data),
        "PATH": f"{fake_bin}{os.pathsep}{os.environ.get('PATH', '')}",
    }

    completed = subprocess.run(
        ["sh", "bootstrap/install.sh"],
        cwd=REPOSITORY,
        env=environment,
        text=True,
        capture_output=True,
        check=False,
    )

    assert completed.returncode == 0, completed.stderr
    assert (data / "state/repository-path").read_text(encoding="utf-8").strip() == str(REPOSITORY)
    assert completed.stdout.index("agent-kit resync --no-update") < completed.stdout.index("agent-kit validate --ci")


def test_posix_installer_rejects_zip_archive_without_git_metadata(tmp_path: Path) -> None:
    archive = tmp_path / "agent-engineering-kit-main"
    bootstrap = archive / "bootstrap"
    bootstrap.mkdir(parents=True)
    shutil.copy2(REPOSITORY / "bootstrap/install.sh", bootstrap / "install.sh")

    completed = subprocess.run(
        ["sh", "bootstrap/install.sh"],
        cwd=archive,
        text=True,
        capture_output=True,
        check=False,
    )

    assert completed.returncode == 1
    assert "полного Git checkout" in completed.stderr


def test_posix_installer_rejects_zip_nested_in_another_git_checkout(tmp_path: Path) -> None:
    foreign_checkout = tmp_path / "foreign"
    foreign_checkout.mkdir()
    subprocess.run(["git", "init", "-q", str(foreign_checkout)], check=True)
    archive = foreign_checkout / "agent-engineering-kit-main"
    bootstrap = archive / "bootstrap"
    bootstrap.mkdir(parents=True)
    shutil.copy2(REPOSITORY / "bootstrap/install.sh", bootstrap / "install.sh")
    data = tmp_path / "data"

    completed = subprocess.run(
        ["sh", "bootstrap/install.sh"],
        cwd=archive,
        env={**os.environ, "AGENT_KIT_DATA_HOME": str(data)},
        text=True,
        capture_output=True,
        check=False,
    )

    assert completed.returncode == 1
    assert "полного Git checkout" in completed.stderr
    assert not (data / "state/repository-path").exists()


def test_windows_installer_guards_git_root_and_failed_pip_before_pointer_write() -> None:
    script = (REPOSITORY / "bootstrap/install.ps1").read_text(encoding="utf-8")

    assert "if ($GitRoot -ne $Repository)" in script
    pip_position = script.index("python -m pip install --user $Repository")
    pip_guard_position = script.index('throw "Не удалось установить Python-пакет agent-kit.', pip_position)
    pointer_write_position = script.index("[System.IO.File]::WriteAllText")
    assert pip_position < pip_guard_position < pointer_write_position


def test_posix_installer_switches_registered_checkout(tmp_path: Path) -> None:
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    fake_python = fake_bin / "python3"
    fake_python.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    fake_python.chmod(fake_python.stat().st_mode | stat.S_IXUSR)
    data = tmp_path / "data"
    environment = {
        **os.environ,
        "AGENT_KIT_DATA_HOME": str(data),
        "PATH": f"{fake_bin}{os.pathsep}{os.environ.get('PATH', '')}",
    }
    checkouts: list[Path] = []
    for name in ("checkout-a", "checkout-b"):
        checkout = tmp_path / name
        bootstrap = checkout / "bootstrap"
        bootstrap.mkdir(parents=True)
        shutil.copy2(REPOSITORY / "bootstrap/install.sh", bootstrap / "install.sh")
        subprocess.run(["git", "init", "-q", str(checkout)], check=True)
        checkouts.append(checkout)

    first = subprocess.run(
        ["sh", "bootstrap/install.sh"], cwd=checkouts[0], env=environment, check=False,
    )
    second = subprocess.run(
        ["sh", "bootstrap/install.sh"], cwd=checkouts[1], env=environment, check=False,
    )

    assert first.returncode == 0
    assert second.returncode == 0
    assert (data / "state/repository-path").read_text(encoding="utf-8").strip() == str(checkouts[1])


def test_posix_installer_syncs_all_repository_env_files_before_model_sync(tmp_path: Path) -> None:
    checkout = tmp_path / "checkout"
    bootstrap = checkout / "bootstrap"
    bootstrap.mkdir(parents=True)
    shutil.copy2(REPOSITORY / "bootstrap/install.sh", bootstrap / "install.sh")
    subprocess.run(["git", "init", "-q", str(checkout)], check=True)
    (checkout / "mcp-creds.env").write_text("GITLAB_MCP_URL=https://gitlab.example.test/mcp\n", encoding="utf-8")
    (checkout / "model-creds.env").write_text("COMPANY_AI_API_KEY=private\n", encoding="utf-8")
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    fake_python = fake_bin / "python3"
    fake_python.write_text('#!/bin/sh\nprintf "%s\\n" "$*" >> "$FAKE_LOG"\nexit 0\n', encoding="utf-8")
    fake_python.chmod(fake_python.stat().st_mode | stat.S_IXUSR)
    log = tmp_path / "calls.log"

    completed = subprocess.run(
        ["sh", "bootstrap/install.sh"], cwd=checkout,
        env={**os.environ, "FAKE_LOG": str(log), "PATH": f"{fake_bin}{os.pathsep}{os.environ.get('PATH', '')}"},
        text=True, capture_output=True, check=False,
    )

    calls = log.read_text(encoding="utf-8")
    assert completed.returncode == 0, completed.stderr
    assert f"--module repository_env {checkout}" in calls
    assert calls.index("--module repository_env") < calls.index("models sync")


def test_posix_installer_stops_when_env_sync_fails(tmp_path: Path) -> None:
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    executable = fake_bin / "python3"
    executable.write_text(
        '#!/bin/sh\ncase "$*" in *repository_env*) exit 7;; esac\nexit 0\n',
        encoding="utf-8",
    )
    executable.chmod(0o700)
    result = subprocess.run(
        ["sh", "bootstrap/install.sh"], cwd=REPOSITORY,
        env={**os.environ, "AGENT_KIT_DATA_HOME": str(tmp_path / "data"),
             "PATH": f"{fake_bin}{os.pathsep}{os.environ.get('PATH', '')}"},
        capture_output=True, text=True,
    )
    assert result.returncode == 7
    assert "agent-kit установлен" not in result.stdout


def test_windows_installer_guards_env_sync_failure_before_client_sync() -> None:
    script = (REPOSITORY / "bootstrap/install.ps1").read_text(encoding="utf-8")
    position = script.index('python (Join-Path $Repository "bootstrap/agent_kit.py") --module repository_env $Repository')
    guard = script.index('throw "Не удалось синхронизировать env-файлы Kit"', position)
    assert position < guard < script.index('python (Join-Path $Repository "bootstrap/agent_kit.py") models sync')
    wrapper = (REPOSITORY / "bootstrap/resync.ps1").read_text(encoding="utf-8")
    assert "if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }" in wrapper


@pytest.mark.skipif(os.name == 'nt', reason='Requires a POSIX shell')
def test_posix_model_sync_failure_warns_and_continues_to_resync(tmp_path):
    fake_bin = tmp_path / 'bin'
    fake_bin.mkdir()
    executable = fake_bin / 'python3'
    log = tmp_path / 'calls.log'
    executable.write_text(
        '#!/bin/sh\nprintf "%s\\n" "$*" >> "$FAKE_LOG"\n'
        'case "$*" in *"models sync"*) exit 23;; esac\nexit 0\n', encoding='utf-8',
    )
    executable.chmod(0o700)
    checkout = tmp_path / 'kit'
    (checkout / 'bootstrap').mkdir(parents=True)
    shutil.copy2(REPOSITORY / 'bootstrap/install.sh', checkout / 'bootstrap/install.sh')
    subprocess.run(['git', 'init', '-q', str(checkout)], check=True)
    (checkout / 'kit-settings.env').touch()
    result = subprocess.run(['sh', 'bootstrap/install.sh'], cwd=checkout,
                            env={**os.environ, 'FAKE_LOG': str(log), 'AGENT_KIT_DATA_HOME': str(tmp_path / 'data'),
                                 'PATH': str(fake_bin) + os.pathsep + os.environ.get('PATH', '')},
                            capture_output=True, text=True)
    assert result.returncode == 0
    assert 'WARNING' in result.stderr
    assert 'resync --no-update' in log.read_text(encoding='utf-8')
    assert 'agent-kit установлен' in result.stdout


@pytest.mark.skipif(os.name == 'nt', reason='Requires a POSIX shell')
@pytest.mark.parametrize('exit_code', [0, 37])
def test_posix_resync_uses_its_checkout_and_preserves_arguments_and_exit_code(tmp_path, exit_code):
    checkout = tmp_path / 'kit with spaces'
    bootstrap = checkout / 'bootstrap'
    bootstrap.mkdir(parents=True)
    for name in ('agent_kit.py', 'resync.sh'):
        shutil.copy2(REPOSITORY / 'bootstrap' / name, bootstrap / name)
    package = checkout / 'src/agent_engineering_kit'
    package.mkdir(parents=True)
    (package / '__init__.py').touch()
    (package / 'cli.py').write_text(
        'import json, sys\nprint(json.dumps(sys.argv[1:]))\n' + f'sys.exit({exit_code})\n', encoding='ascii',
    )
    fake_bin = tmp_path / 'bin'
    fake_bin.mkdir()
    (fake_bin / 'python3').symlink_to(sys.executable)
    result = subprocess.run(['sh', str(bootstrap / 'resync.sh'), '--no-update', '--force'],
                            env={**os.environ, 'PATH': str(fake_bin) + os.pathsep + os.environ.get('PATH', '')},
                            capture_output=True, text=True)
    assert result.returncode == exit_code, result.stderr
    import json
    assert json.loads(result.stdout) == ['resync', '--no-update', '--force']

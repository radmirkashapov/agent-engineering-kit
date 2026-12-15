"""Exercise the CMD launcher and its standard-library installer."""

import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from types import SimpleNamespace

import pytest


REPOSITORY = Path(__file__).resolve().parents[1]


@pytest.fixture
def installer():
    spec = importlib.util.spec_from_file_location('kit_windows_bootstrap', REPOSITORY / 'bootstrap/install_windows.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def checkout(tmp_path: Path) -> Path:
    root = tmp_path / 'kit with spaces (тест) & tools!'
    root.mkdir()
    subprocess.run(['git', 'init', '-q', str(root)], check=True)
    return root


def test_install_bat_runs_python_without_powershell() -> None:
    script = (REPOSITORY / 'bootstrap/install.bat').read_text(encoding='ascii').lower()
    assert 'python "%~dp0install_windows.py"' in script
    assert 'exit /b %errorlevel%' in script
    assert 'disabledelayedexpansion' in script
    assert 'powershell' not in script and 'pwsh' not in script


def test_python_installer_registers_checkout_and_imports_env_before_clients(installer, checkout, tmp_path, capsys) -> None:
    data = tmp_path / 'data with spaces'
    (checkout / 'kit-settings.env').touch()
    calls = []

    def run(command, **kwargs):
        calls.append((command, kwargs))
        if command[0] == 'git':
            return SimpleNamespace(returncode=0, stdout=str(checkout), stderr='')
        return SimpleNamespace(returncode=0)

    installer.install(checkout, environment={'AGENT_KIT_DATA_HOME': str(data)}, runner=run)

    pointer = data / 'state/repository-path'
    assert pointer.read_bytes() == (str(checkout) + '\n').encode('utf-8')
    commands = [command for command, _ in calls]
    assert commands[1:] == [
        [sys.executable, '-m', 'pip', 'install', '--user', str(checkout)],
        [sys.executable, '-m', 'agent_engineering_kit.repository_env', str(checkout)],
        [sys.executable, '-m', 'agent_engineering_kit.cli', 'models', 'sync'],
        [sys.executable, '-m', 'agent_engineering_kit.cli', 'resync', '--no-update'],
    ]
    assert all(kwargs['env']['AGENT_KIT_REPOSITORY'] == str(checkout) for _, kwargs in calls)
    assert all(kwargs['cwd'] == checkout for _, kwargs in calls[1:])
    assert not list(pointer.parent.glob('repository-path.*.tmp'))
    output = capsys.readouterr().out
    assert 'agent-kit installed' in output
    assert 'python -m agent_engineering_kit.cli resync --no-update' in output
    assert 'user PATH' in output


@pytest.mark.parametrize('failed_stage', ['pip', 'repository_env', 'models', 'resync'])
def test_failed_stage_stops_installation_and_preserves_return_code(installer, checkout, tmp_path, failed_stage, capsys):
    data = tmp_path / 'data'
    pointer = data / 'state/repository-path'
    pointer.parent.mkdir(parents=True)
    pointer.write_text('previous checkout\n', encoding='utf-8')
    (checkout / 'kit-settings.env').touch()
    calls = []

    def run(command, **kwargs):
        calls.append(command)
        if command[0] == 'git':
            return SimpleNamespace(returncode=0, stdout=str(checkout), stderr='')
        stage = ('pip' if 'pip' in command else 'repository_env'
                 if 'agent_engineering_kit.repository_env' in command else command[3])
        return SimpleNamespace(returncode=23 if stage == failed_stage else 0)

    with pytest.raises(installer.InstallError) as error:
        installer.install(checkout, environment={'AGENT_KIT_DATA_HOME': str(data)}, runner=run)
    assert error.value.returncode == 23
    assert len(calls) == ['pip', 'repository_env', 'models', 'resync'].index(failed_stage) + 2
    assert pointer.read_text(encoding='utf-8') == ('previous checkout\n' if failed_stage == 'pip' else str(checkout) + '\n')
    assert 'agent-kit installed' not in capsys.readouterr().out


def test_main_reports_failure_and_returns_its_exit_code(installer, monkeypatch, capsys):
    def fail(_repository):
        raise installer.InstallError('Model sync failed', 23)

    monkeypatch.setattr(installer, 'install', fail)
    assert installer.main() == 23
    output = capsys.readouterr()
    assert 'Model sync failed' in output.err
    assert 'agent-kit installed' not in output.out


@pytest.mark.parametrize('nested', [False, True])
def test_zip_checkout_is_rejected_before_pip_or_pointer_write(installer, tmp_path, nested):
    root = tmp_path / 'archive'
    root.mkdir()
    if nested:
        subprocess.run(['git', 'init', '-q', str(tmp_path)], check=True)
    calls = []

    def run(command, **kwargs):
        calls.append(command)
        return subprocess.run(command, **kwargs)

    with pytest.raises(installer.InstallError, match='Git checkout'):
        installer.install(root, environment={**os.environ, 'AGENT_KIT_DATA_HOME': str(tmp_path / 'data')}, runner=run)
    assert len(calls) == 1 and calls[0][0] == 'git'
    assert not (tmp_path / 'data/state/repository-path').exists()


@pytest.mark.parametrize('settings', ['absent', 'data', 'repository'])
def test_resync_runs_only_when_settings_exist(installer, checkout, tmp_path, settings):
    data = tmp_path / 'data'
    data.mkdir()
    if settings != 'absent':
        ((data if settings == 'data' else checkout) / 'kit-settings.env').touch()
    calls = []

    def run(command, **kwargs):
        calls.append(command)
        return SimpleNamespace(returncode=0, stdout=str(checkout))

    installer.install(checkout, environment={'LOCALAPPDATA': str(tmp_path)}, runner=run)
    # Use the data-home variant as well, so LOCALAPPDATA and explicit override
    # both exercise the same installer steps.
    calls.clear()
    installer.install(checkout, environment={'AGENT_KIT_DATA_HOME': str(data)}, runner=run)
    assert any('resync' in command for command in calls) is (settings != 'absent')


@pytest.mark.skipif(sys.platform != 'win32', reason='Requires native cmd.exe')
@pytest.mark.parametrize('exit_code', [0, 37])
def test_native_cmd_launcher_handles_spaced_paths_and_exit_codes(tmp_path: Path, exit_code: int) -> None:
    bootstrap = tmp_path / 'kit with spaces (тест) & tools!' / 'bootstrap'
    bootstrap.mkdir(parents=True)
    shutil.copy2(REPOSITORY / 'bootstrap/install.bat', bootstrap / 'install.bat')
    shutil.copy2(REPOSITORY / 'bootstrap/install_windows.py', bootstrap / 'install_windows.py')
    checkout = bootstrap.parent
    subprocess.run(['git', 'init', '-q', str(checkout)], check=True)
    (checkout / 'kit-settings.env').touch()
    # Replace only the installed modules. CMD, the bootstrap helper, Git, path
    # registration and subprocess argument handling all execute for real.
    modules = tmp_path / 'fake modules'
    package = modules / 'agent_engineering_kit'
    package.mkdir(parents=True)
    (package / '__init__.py').touch()
    logger = (
        'import json, os, sys\n'
        'with open(os.environ["BOOTSTRAP_TEST_LOG"], "a", encoding="utf-8") as stream:\n'
        '    stream.write(json.dumps([LABEL, sys.argv[1:]]) + "\\n")\n'
    )
    (modules / 'pip.py').write_text(
        logger.replace('LABEL', '"pip"') + f'sys.exit({exit_code})\n', encoding='ascii',
    )
    (package / 'repository_env.py').write_text(
        logger.replace('LABEL', '"env"') + 'assert sys.argv[1] == os.environ["AGENT_KIT_REPOSITORY"]\n',
        encoding='ascii',
    )
    (package / 'cli.py').write_text(logger.replace('LABEL', '"cli"'), encoding='ascii')
    log = tmp_path / 'calls.jsonl'
    data = tmp_path / 'data with spaces'
    comspec = os.environ.get('COMSPEC', r'C:\Windows\System32\cmd.exe')
    command = f'"{comspec}" /d /c ""{bootstrap / "install.bat"}""'
    result = subprocess.run(command, cwd=tmp_path, env={
        **os.environ, 'PATH': str(Path(sys.executable).parent) + os.pathsep + os.environ.get('PATH', ''),
        'PYTHONPATH': str(modules), 'AGENT_KIT_DATA_HOME': str(data),
        'AGENT_KIT_REPOSITORY': str(tmp_path / 'previous checkout'), 'BOOTSTRAP_TEST_LOG': str(log),
    }, capture_output=True, text=True, encoding='utf-8')
    assert result.returncode == exit_code, result.stderr
    calls = [json.loads(line) for line in log.read_text(encoding='utf-8').splitlines()]
    assert calls[0] == ['pip', ['install', '--user', str(checkout)]]
    pointer = data / 'state/repository-path'
    if exit_code:
        assert len(calls) == 1
        assert not pointer.exists()
        assert 'agent-kit installed' not in result.stdout
    else:
        assert calls[1:] == [
            ['env', [str(checkout)]], ['cli', ['models', 'sync']], ['cli', ['resync', '--no-update']],
        ]
        assert pointer.read_bytes() == (str(checkout) + '\n').encode('utf-8')
        assert 'agent-kit installed' in result.stdout


@pytest.mark.skipif(sys.platform != 'win32', reason='Requires native Git for Windows')
def test_native_git_bash_accepts_windows_paths_without_using_wsl(tmp_path: Path) -> None:
    from agent_engineering_kit.executables import windows_git_bash
    script = tmp_path / 'script with spaces (тест) & tools!.sh'
    script.write_text(
        '#!/bin/bash\nset -eu\n'
        'case "$(uname -s)" in MINGW*|MSYS*) ;; *) exit 24;; esac\n'
        '[ "$1" = "--dir" ]\n[ "$3" = "--skip-config" ]\n'
        'mkdir -p "$2"\nprintf "ok" > "$2/marker"\n', encoding='utf-8', newline='\n',
    )
    target = tmp_path / 'managed bin (тест) & tools!'
    result = subprocess.run([
        str(windows_git_bash()), script.as_posix(), '--dir', target.as_posix(), '--skip-config',
    ], capture_output=True, text=True, encoding='utf-8')
    assert result.returncode == 0, result.stderr
    assert (target / 'marker').read_bytes() == b'ok'

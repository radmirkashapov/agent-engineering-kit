"""Executable lookup must agree with the PATH passed to Windows children."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from types import SimpleNamespace

import pytest

import agent_engineering_kit.process as process


@pytest.mark.parametrize('command', ['uv', 'go', 'git'])
def test_windows_resolves_bare_native_commands_before_spawn(tmp_path, monkeypatch, command):
    executable = tmp_path / 'tool bin' / (command + '.EXE')
    requested = [command, 'literal & argument', '%PATH%', '!value!']
    seen = []
    monkeypatch.setattr(process, '_WINDOWS', True, raising=False)
    monkeypatch.setattr(shutil, 'which', lambda value, *, path: str(executable))

    def run(args, **kwargs):
        seen.append((args, kwargs))
        if args[0] == command:
            raise FileNotFoundError(2, 'The system cannot find the file specified')
        return SimpleNamespace(returncode=0, stdout='ok', stderr='')

    monkeypatch.setattr(process.subprocess, 'run', run)
    result = process.run_command(requested, env={'Path': str(executable.parent)})
    assert result.ok
    assert seen[0][0] == [str(executable), *requested[1:]]
    assert seen[0][1]['env']['PATH'] == str(executable.parent)
    assert 'Path' not in seen[0][1]['env']
    assert seen[0][1].get('shell', False) is False
    assert result.args == tuple(requested)
    assert requested[0] == command


@pytest.mark.parametrize('command', [r'C:\tools\uv.exe', r'.\bin\go.exe'])
def test_windows_explicit_paths_are_not_replaced(command, monkeypatch):
    monkeypatch.setattr(process, '_WINDOWS', True, raising=False)
    monkeypatch.setattr(shutil, 'which', lambda *_args, **_kwargs: pytest.fail('Unexpected PATH lookup'))
    monkeypatch.setattr(process.subprocess, 'run', lambda args, **_: SimpleNamespace(returncode=0, stdout=args[0], stderr=''))
    assert process.run_command([command, '--version']).stdout == command


@pytest.mark.parametrize('extension', ['.cmd', '.bat'])
def test_bare_script_names_do_not_gain_implicit_shell_execution(tmp_path, monkeypatch, extension):
    monkeypatch.setattr(process, '_WINDOWS', True, raising=False)
    monkeypatch.setattr(shutil, 'which', lambda *_args, **_kwargs: str(tmp_path / ('fixture' + extension)))
    calls = []
    monkeypatch.setattr(process.subprocess, 'run', lambda args, **kwargs: (
        calls.append((args, kwargs)) or SimpleNamespace(returncode=0, stdout='', stderr='')
    ))
    result = process.run_command(['fixture', 'a & b'])
    assert result.returncode == 127
    assert calls == []


def test_missing_windows_command_does_not_fall_back_to_parent_path(monkeypatch):
    monkeypatch.setattr(process, '_WINDOWS', True, raising=False)
    monkeypatch.setattr(shutil, 'which', lambda *_args, **_kwargs: None)
    monkeypatch.setattr(process.subprocess, 'run', lambda *_args, **_kwargs: pytest.fail('Unexpected parent PATH lookup'))
    result = process.run_command(['fixture'], env={'Path': 'restricted path'})
    assert result.returncode == 127
    assert 'not found in PATH' in result.stderr


def test_spawn_failure_identifies_the_selected_program(tmp_path, monkeypatch):
    executable = tmp_path / 'tool bin/uv.EXE'
    monkeypatch.setattr(process, '_WINDOWS', True, raising=False)
    monkeypatch.setattr(shutil, 'which', lambda *_args, **_kwargs: str(executable))

    def fail(*_args, **_kwargs):
        raise FileNotFoundError(2, 'The system cannot find the file specified')

    monkeypatch.setattr(process.subprocess, 'run', fail)
    result = process.run_command(['uv', '--version'])
    assert result.returncode == 127
    assert str(executable) in result.stderr


def test_posix_retains_subprocess_lookup_and_case_sensitive_environment(monkeypatch):
    monkeypatch.setattr(process, '_WINDOWS', False, raising=False)
    monkeypatch.setattr(shutil, 'which', lambda *_args, **_kwargs: pytest.fail('Unexpected PATH lookup'))
    calls = []
    monkeypatch.setattr(process.subprocess, 'run', lambda args, **kwargs: (
        calls.append((args, kwargs)) or SimpleNamespace(returncode=0, stdout='', stderr='')
    ))
    process.run_command(['fixture'], env={'Path': 'case-sensitive value'})
    assert calls[0][0] == ['fixture']
    assert calls[0][1]['env']['Path'] == 'case-sensitive value'


@pytest.mark.skipif(sys.platform != 'win32', reason='Requires native Windows CreateProcess')
@pytest.mark.parametrize('extension', ['.EXE', '.exe'])
def test_native_windows_child_path_override_finds_binary(tmp_path, extension):
    tool_bin = tmp_path / 'tool bin with spaces (тест)'
    tool_bin.mkdir()
    executable = tool_bin / ('kit-process-fixture' + extension)
    shutil.copy2(sys.executable, executable)
    cwd = tmp_path / 'working directory'
    cwd.mkdir()
    name = 'kit-process-fixture'
    assert shutil.which(name) is None
    arguments = ['literal & text', '%PATH%', '!data!', 'quotes " and spaces']
    command = [name, '-c', 'import json,sys; print(json.dumps(sys.argv[1:]))', *arguments]
    environment = {
        **os.environ,
        'PATH': os.pathsep.join([str(tool_bin), sys.base_prefix, str(Path(sys.executable).parent), os.environ.get('PATH', '')]),
        'PYTHONHOME': sys.base_prefix,
    }
    # Native Windows does not use a supplied child PATH for this lookup.
    with pytest.raises(FileNotFoundError):
        subprocess.run(command, cwd=cwd, env=environment, check=False)
    result = process.run_command(command, cwd=cwd, env=environment)
    assert result.ok, result.stderr
    assert json.loads(result.stdout) == arguments

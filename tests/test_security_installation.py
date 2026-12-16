"""Installation errors must identify the failed stage without leaking credentials."""

import json
import os
from pathlib import Path
import sys

import pytest

from agent_engineering_kit.component_state import Lifecycle, read_state, write_state
from agent_engineering_kit.paths import KitPaths
from agent_engineering_kit.process import CommandResult
from agent_engineering_kit.security_tools import SecurityToolManager
from conftest import write_yaml


def manager_for(tmp_path, runner):
    repository = tmp_path / 'kit'
    write_yaml(repository / 'catalog/security.yaml', {'version': 1, 'security': [{
        'id': 'scanner', 'command': 'scanner', 'required': True,
        'platforms': ['windows', 'darwin', 'linux'],
        'installation': {'type': 'uv-tool', 'requirement': 'scanner==1.2.3'},
    }]})
    write_yaml(repository / 'locks/security.lock.yaml', {'version': 1, 'components': [{
        'id': 'scanner', 'version': 'v1.2.3', 'revision': 'a' * 40,
    }]})
    data = tmp_path / 'data with spaces'
    paths = KitPaths(repository, data, data / 'runtime', data / 'projects', data / 'overrides')
    return SecurityToolManager(repository, paths, runner=runner)


def add_binary(manager):
    binary = manager.tool_root('scanner') / 'bin/scanner'
    binary.parent.mkdir(parents=True, exist_ok=True)
    binary.write_bytes(b'installed binary')
    return binary


def test_install_failure_is_not_followed_by_version_check(tmp_path):
    calls = []

    def runner(args, **kwargs):
        calls.append(args)
        return CommandResult(tuple(args), 2, '', 'CERTIFICATE_VERIFY_FAILED: unknown issuer')

    manager = manager_for(tmp_path, runner)
    add_binary(manager)
    result = manager.install()
    assert not result.ok
    assert len(calls) == 1
    message = '\n'.join(item.message for item in result.diagnostics)
    assert 'CERTIFICATE_VERIFY_FAILED' in message
    assert 'uv' in message and '2' in message
    state = read_state(manager.paths, 'security', 'scanner')
    assert state['failure_stage'] == 'install'
    assert state['exit_code'] == 2


def test_successful_install_output_does_not_hide_version_failure(tmp_path):
    def runner(args, **kwargs):
        if args[0] == 'uv':
            add_binary(manager)
            return CommandResult(tuple(args), 0, 'Installed scanner successfully', '')
        return CommandResult(tuple(args), 127, '', '[WinError 577] Windows blocked this executable')

    manager = manager_for(tmp_path, runner)
    result = manager.install()
    message = '\n'.join(item.message for item in result.diagnostics)
    state = read_state(manager.paths, 'security', 'scanner')
    assert not result.ok
    assert 'WinError 577' in message
    assert 'WinError 577' in state['reason']
    assert state['failure_stage'] == 'version'
    assert state['exit_code'] == 127
    assert 'Installed scanner successfully' not in state['reason']


@pytest.mark.parametrize('creates_binary', [False, True])
def test_missing_binary_and_wrong_version_are_distinct(tmp_path, creates_binary):
    def runner(args, **kwargs):
        if args[0] == 'uv':
            if creates_binary:
                add_binary(manager)
            return CommandResult(tuple(args), 0, 'Installed package', '')
        return CommandResult(tuple(args), 0, 'scanner 9.9.9', '')

    manager = manager_for(tmp_path, runner)
    assert not manager.install().ok
    state = read_state(manager.paths, 'security', 'scanner')
    assert state['failure_stage'] == ('version' if creates_binary else 'executable')
    assert ('v1.2.3' in state['reason'] and '9.9.9' in state['reason']) if creates_binary else 'bin' in state['reason']


def test_install_diagnostics_and_legacy_status_redact_credentials(tmp_path, monkeypatch):
    fixture_value = 'fixture-sensitive-value'
    monkeypatch.setenv('GITLAB_TOKEN', fixture_value)
    text = ('certificate failed\n'
            'fetch https://fixture-user:fixture-password@example.invalid/repo?token=fixture-query\n'
            f'cached value: {fixture_value}\nAuthorization: Bearer fixture-bearer\n')
    manager = manager_for(tmp_path, lambda args, **kwargs: CommandResult(tuple(args), 1, '', text))
    result = manager.install()
    state = read_state(manager.paths, 'security', 'scanner')
    combined = json.dumps(state) + '\n'.join(item.message for item in result.diagnostics)
    for value in (fixture_value, 'fixture-user', 'fixture-password', 'fixture-query', 'fixture-bearer'):
        assert value not in combined
    assert 'certificate failed' in combined
    write_state(manager.paths, 'security', 'scanner', Lifecycle.ERROR, reason=text)
    assert fixture_value not in json.dumps(manager.status())
    assert 'fixture-password' not in json.dumps(manager.status())


def test_security_status_cli_exposes_reason_in_text_and_json(tmp_path, monkeypatch, capsys):
    from agent_engineering_kit.cli import run
    manager = manager_for(tmp_path, None)
    write_state(manager.paths, 'security', 'scanner', Lifecycle.ERROR,
                reason='CERTIFICATE_VERIFY_FAILED while fetching https://user:fixture-password@example.invalid/a')
    monkeypatch.setenv('AGENT_KIT_DATA_HOME', str(manager.paths.data))
    monkeypatch.setenv('AGENT_KIT_REPOSITORY', str(manager.repository))
    monkeypatch.chdir(tmp_path)
    assert run(['security', 'status']) == 0
    output = capsys.readouterr().out
    assert 'CERTIFICATE_VERIFY_FAILED' in output
    assert 'fixture-password' not in output
    assert run(['security', 'status', '--format', 'json']) == 0
    state = json.loads(capsys.readouterr().out)[0]
    assert 'CERTIFICATE_VERIFY_FAILED' in state['reason']
    assert 'fixture-password' not in state['reason']


@pytest.mark.skipif(sys.platform != 'win32' or os.environ.get('AGENT_KIT_TEST_WINDOWS_SECURITY') != '1',
                    reason='Opt-in native Windows installation with network and uv')
def test_real_windows_security_installation(tmp_path):
    repository = Path(__file__).resolve().parents[1]
    data = tmp_path / 'security data with spaces'
    paths = KitPaths(repository, data, data / 'runtime', data / 'projects', data / 'overrides')
    from agent_engineering_kit.process import run_command

    def without_go(args, **kwargs):
        assert Path(args[0]).name.lower() not in {'go', 'go.exe'}
        return run_command(args, **kwargs)

    manager = SecurityToolManager(repository, paths, runner=without_go)
    result = manager.install()
    assert result.ok, '\n'.join(item.render() for item in result.diagnostics)
    states = {item['id']: item for item in manager.status()}
    for identifier in ('skill-evaluator', 'skillspector', 'semgrep', 'gitleaks'):
        assert states[identifier]['status'] == 'ACTIVE', states[identifier]
        assert Path(states[identifier]['executable']).suffix == '.exe'
    assert states['bumblebee']['status'] == 'DISABLED'
    assert manager.install().ok

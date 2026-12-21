"""Повторное использование только проверенного неизменного состояния."""

import json
import subprocess
from dataclasses import replace
from pathlib import Path

import pytest

from agent_engineering_kit import resync as sync
from agent_engineering_kit.agent_kit_state import set_enabled
from agent_engineering_kit.paths import KitPaths
from agent_engineering_kit.projects import LogicalProject
from agent_engineering_kit.startup_check import StartupCheck
from conftest import write_yaml


@pytest.fixture
def startup(tmp_path, monkeypatch):
    root = tmp_path / 'kit'
    root.mkdir()
    subprocess.run(['git', 'init', '-q', str(root)], check=True)
    write_yaml(root / 'mcp/registry.yaml', {'servers': []})
    (root / 'kit-settings.env').write_text('KIT_MEMORY_AUTO_UPDATE=true\n')
    subprocess.run(['git', '-C', str(root), 'add', '.'], check=True)
    data = tmp_path / 'data'
    paths = KitPaths(root, data, data / 'runtime', data / 'projects', data / 'overrides')
    home = tmp_path / 'home'
    monkeypatch.setattr(Path, 'home', lambda: home)
    monkeypatch.setenv('CODEX_HOME', str(home / '.codex'))
    monkeypatch.setenv('XDG_CONFIG_HOME', str(home / '.config'))
    monkeypatch.setattr(sync, 'revision', lambda _: 'revision')
    calls = []
    def full(*_args, **kwargs):
        calls.append(kwargs)
        client = home / '.codex/config.toml'
        client.parent.mkdir(parents=True, exist_ok=True)
        if not client.exists():
            client.write_text('model="company/model"\n')
        return sync.ResyncReport('revision', [], [], [], [str(client)], True, [])
    monkeypatch.setattr(sync, '_resync', full)
    def run(**kwargs):
        return sync.resync(root, paths, update_kit=False, **kwargs)
    return root, paths, calls, run


def test_unchanged_startup_does_not_repeat_installation_or_publication(startup):
    root, paths, calls, run = startup
    assert run().changed
    assert not run().changed
    assert len(calls) == 1
    cache = next(paths.secrets.glob('startup-check-*.json'))
    if __import__('os').name != 'nt':
        assert cache.stat().st_mode & 0o777 == 0o600
    run(force=True)
    assert len(calls) == 2


@pytest.mark.parametrize('change', ['settings', 'env', 'credentials', 'override', 'client', 'component', 'binary', 'git-index'])
def test_changed_inputs_or_outputs_require_full_sync(startup, change):
    root, paths, calls, run = startup
    run()
    run()
    assert len(calls) == 1
    targets = {
        'settings': root / 'kit-settings.env', 'env': root / 'skills-creds.env',
        'credentials': paths.secrets / 'mcp-creds.env',
        'override': paths.overrides / 'global/selection.yaml',
        'client': Path.home() / '.codex/config.toml',
        'component': paths.state / 'components/mcp/codebase-memory.json',
        'binary': paths.installations / 'security/gitleaks/bin/gitleaks.exe',
        'git-index': root / '.git/index',
    }
    target = targets[change]
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(b'changed\n')
    run()
    assert len(calls) == 2


def test_environment_reference_is_hashed_without_persisting_value(startup, monkeypatch):
    root, paths, calls, run = startup
    write_yaml(root / 'mcp/registry.yaml', {'servers': [{'required_environment': ['CUSTOM_TOKEN']}]})
    monkeypatch.setenv('CUSTOM_TOKEN', 'private-test-value')
    run()
    assert not run().changed
    assert 'private-test-value' not in next(paths.secrets.glob('startup-check-*.json')).read_text()
    monkeypatch.setenv('CUSTOM_TOKEN', 'rotated-test-value')
    run()
    assert len(calls) == 2


@pytest.mark.parametrize('corruption', ['null', '[]', '{}', '{broken', 'expired'])
def test_invalid_or_expired_cache_falls_back_to_full_sync(startup, corruption):
    root, paths, calls, run = startup
    run()
    cache = next(paths.secrets.glob('startup-check-*.json'))
    if corruption == 'expired':
        value = json.loads(cache.read_text())
        value['checked_at'] = 0
        corruption = json.dumps(value)
    cache.write_text(corruption)
    run()
    assert len(calls) == 2


def test_warnings_do_not_mark_partial_installation_as_verified(startup, monkeypatch):
    root, paths, calls, run = startup
    full = sync._resync
    monkeypatch.setattr(sync, '_resync', lambda *a, **kw: replace(full(*a, **kw), warnings=['Unavailable scanner']))
    run()
    run()
    assert len(calls) == 2
    assert not list(paths.secrets.glob('startup-check-*.json'))


def test_project_code_changes_keep_fast_sync_but_still_check_memory(startup, tmp_path, monkeypatch):
    root, paths, calls, run = startup
    project_root = tmp_path / 'project'
    project_root.mkdir()
    subprocess.run(['git', 'init', '-q', str(project_root)], check=True)
    manifest = {'id': 'demo', 'repositories': [{'id': 'root', 'path': '.'}]}
    write_yaml(project_root / '.ai-team/project.yaml', manifest)
    project = LogicalProject(project_root, project_root / '.ai-team/project.yaml', manifest)
    queued = []
    from agent_engineering_kit import memory_events
    monkeypatch.setattr(memory_events, 'enqueue', lambda *a, **kw: queued.append(kw))
    run(project=project)
    (project_root / 'main.py').write_text('changed code\n')
    subprocess.run(['git', '-C', str(project_root), 'add', '.'], check=True)
    assert not run(project=project).changed
    assert len(calls) == 1
    assert queued == [{'check_changes': True}]
    project.manifest['description'] = 'updated requirements'
    run(project=project)
    assert len(calls) == 2


def test_remote_project_skills_are_checked_on_every_reuse(startup, monkeypatch):
    root, paths, calls, run = startup
    current = [True]
    monkeypatch.setattr(StartupCheck, '_remote_current', lambda *_: current[0])
    run()
    assert not run().changed
    current[0] = False
    run()
    assert len(calls) == 2


def test_disabled_kit_cannot_reuse_enabled_report(startup):
    root, paths, calls, run = startup
    run()
    set_enabled(paths, False)
    run()
    run()
    assert len(calls) == 3


def test_checkout_update_is_not_skipped_on_fast_path(startup, monkeypatch):
    root, paths, calls, run = startup
    updates = []
    monkeypatch.setattr(sync, 'update_repository', lambda root: updates.append(root))
    sync.resync(root, paths)
    assert not sync.resync(root, paths).changed
    assert updates == [root, root]
    assert len(calls) == 1


def test_docker_probe_inspects_image_without_starting_a_container(startup, monkeypatch):
    root, paths, calls, run = startup
    from agent_engineering_kit import mcp_manager, startup_check
    from agent_engineering_kit.process import CommandResult
    monkeypatch.setattr(mcp_manager.McpManager, 'available', lambda *_: [
        {'id': 'sonarqube', 'command': 'docker', 'installation': {'image': 'pinned@sha256:example'}}])
    original_which = startup_check.shutil.which
    monkeypatch.setattr(startup_check.shutil, 'which', lambda name: '/fake/docker' if name == 'docker' else original_which(name))
    # Only metadata is needed for system executables; the fake docker path is absent.
    invoked = []
    monkeypatch.setattr(startup_check, 'run_command', lambda args: invoked.append(args) or CommandResult(tuple(args), 0, 'image-id', ''))
    check = StartupCheck(root, paths, None, {})
    report = {'clients': [], 'mcp': [{'id': 'sonarqube', 'enabled': True}]}
    check._outputs(report)
    assert invoked == [['/fake/docker', 'image', 'inspect', 'pinned@sha256:example', '--format', '{{.Id}}']]


def test_remote_branch_update_is_detected_without_cloning_or_publishing(startup, tmp_path):
    root, paths, calls, run = startup
    remote = tmp_path / 'skills'
    subprocess.run(['git', 'init', '-q', '-b', 'main', str(remote)], check=True)
    def commit(content):
        (remote / 'skill.md').write_text(content)
        subprocess.run(['git', '-C', str(remote), 'add', '.'], check=True)
        subprocess.run(['git', '-C', str(remote), '-c', 'user.name=Test', '-c', 'user.email=test@example.com',
                        '-c', 'commit.gpgsign=false', 'commit', '-qm', 'test'], check=True)
        return subprocess.check_output(['git', '-C', str(remote), 'rev-parse', 'HEAD'], text=True).strip()
    original = commit('original')
    project = LogicalProject(tmp_path, tmp_path / 'manifest.yaml', {
        'id': 'demo', 'skills': {'repository': {'url': str(remote), 'default_branch': 'main'}}})
    check = StartupCheck(root, paths, project, {})
    report = {'project_skills': {'active_revision': original}}
    assert check._remote_current(report)
    commit('updated')
    assert not check._remote_current(report)
    assert not (paths.projects / 'demo/skills-repository/checkout').exists()

"""Обновление только из выбранного Git upstream с сохранением локальных коммитов."""

import subprocess

import pytest

from agent_engineering_kit.errors import AgentKitError
from agent_engineering_kit.sync import update_repository


def git(root, *args):
    return subprocess.check_output(['git', '-C', str(root), *args], text=True).strip()


def commit(root, name):
    (root / name).write_text(name, encoding='utf-8')
    git(root, 'add', '.')
    git(root, '-c', 'user.name=Test', '-c', 'user.email=test@example.com', '-c', 'commit.gpgsign=false', 'commit', '-qm', name)
    return git(root, 'rev-parse', 'HEAD')


@pytest.fixture
def checkout(tmp_path):
    remote = tmp_path / 'corporate'
    subprocess.run(['git', 'init', '-q', '-b', 'delivery', str(remote)], check=True)
    commit(remote, 'initial')
    local = tmp_path / 'kit'
    subprocess.run(['git', 'clone', '-q', '--origin', 'corporate', str(remote), str(local)], check=True)
    # An unrelated/unreachable origin must never be fetched.
    git(local, 'remote', 'add', 'origin', str(tmp_path / 'unreachable'))
    return remote, local


def test_update_uses_named_tracking_remote_and_its_branch(checkout):
    remote, local = checkout
    expected = commit(remote, 'corporate-update')
    update_repository(local)
    assert git(local, 'rev-parse', 'HEAD') == expected


def test_update_refuses_to_rebase_diverged_local_commits(checkout):
    remote, local = checkout
    own = commit(local, 'local-change')
    commit(remote, 'remote-change')
    git(local, 'config', 'pull.rebase', 'true')
    with pytest.raises(AgentKitError, match='ff-only'):
        update_repository(local)
    assert git(local, 'rev-parse', 'HEAD') == own
    assert not (local / '.git/rebase-merge').exists()


@pytest.mark.parametrize('state', ['detached', 'no-upstream', 'dirty'])
def test_ambiguous_or_dirty_checkout_is_not_changed(checkout, state):
    remote, local = checkout
    before = git(local, 'rev-parse', 'HEAD')
    if state == 'detached':
        git(local, 'checkout', '--detach', '-q')
    elif state == 'no-upstream':
        git(local, 'branch', '--unset-upstream')
    else:
        (local / 'local-only').write_text('keep')
    commit(remote, 'remote-update')
    with pytest.raises(AgentKitError):
        update_repository(local)
    assert git(local, 'rev-parse', 'HEAD') == before


def test_failed_pull_diagnostic_hides_remote_credentials(checkout, monkeypatch):
    import agent_engineering_kit.sync as sync
    _, local = checkout
    original = sync._git
    def run(root, *args):
        if args[0] == 'pull':
            return subprocess.CompletedProcess(args, 1, '', 'fatal: https://user:private-value@git.corp.example/kit unavailable')
        return original(root, *args)
    monkeypatch.setattr(sync, '_git', run)
    with pytest.raises(AgentKitError) as caught:
        update_repository(local)
    assert 'private-value' not in str(caught.value)
    assert 'user:' not in str(caught.value)


def test_corporate_file_overrides_upstream_even_without_tracking_configuration(checkout):
    from conftest import write_yaml
    remote, local = checkout
    write_yaml(remote / 'catalog/corporate/kit-update.yaml', {'version': 1, 'url': str(remote), 'branch': 'delivery'})
    commit(remote, 'corporate-source')
    git(local, 'pull', '--ff-only', 'corporate', 'delivery')
    git(local, 'branch', '--unset-upstream')
    expected = commit(remote, 'configured-update')
    update_repository(local)
    assert git(local, 'rev-parse', 'HEAD') == expected
    # The update must not rewrite the checkout's Git settings.
    assert git(local, 'config', '--get-regexp', '^remote.origin.url$').endswith('unreachable')


def test_empty_corporate_source_keeps_upstream_behavior(checkout):
    from conftest import write_yaml
    remote, local = checkout
    write_yaml(remote / 'catalog/corporate/kit-update.yaml', {'version': 1, 'url': None, 'branch': None})
    commit(remote, 'optional-source')
    git(local, 'pull', '--ff-only', 'corporate', 'delivery')
    expected = commit(remote, 'upstream-update')
    update_repository(local)
    assert git(local, 'rev-parse', 'HEAD') == expected


@pytest.mark.parametrize('config', [
    {'version': 1, 'url': 'https://git.corp.example/kit'},
    {'version': 1, 'branch': 'main'},
    {'version': 1, 'url': 'https://git.corp.example/kit', 'branch': 'main:another'},
    {'version': 1, 'url': 'https://git.corp.example/kit', 'branch': '../main'},
    {'version': 1, 'url': 'https://git.corp.example/kit', 'branch': 'main', 'typo': True},
    {'version': True},
    {'version': 2},
    {'version': 1, 'url': 'https://user:private-value@git.corp.example/kit', 'branch': 'main'},
    {'version': 1, 'url': 'https://git.corp.example/kit?token=private-value', 'branch': 'main'},
])
def test_invalid_corporate_source_fails_before_network_without_showing_values(checkout, config, monkeypatch):
    from conftest import write_yaml
    import agent_engineering_kit.sync as sync
    _, local = checkout
    write_yaml(local / 'catalog/corporate/kit-update.yaml', config)
    original = sync._git
    def no_network(root, *args):
        assert args[0] not in {'fetch', 'pull'}
        return original(root, *args)
    monkeypatch.setattr(sync, '_git', no_network)
    with pytest.raises(AgentKitError) as caught:
        sync.corporate_update_source(local)
    assert 'private-value' not in str(caught.value)


def test_repository_validation_checks_corporate_update_source(checkout):
    from conftest import write_yaml
    from agent_engineering_kit.schema import validate_repository_schemas
    _, local = checkout
    write_yaml(local / 'catalog/corporate/kit-update.yaml', {'version': 1, 'branch': 'main'})
    result = validate_repository_schemas(local)
    assert any('kit-update.yaml' in row.message and 'вместе' in row.message for row in result.diagnostics)

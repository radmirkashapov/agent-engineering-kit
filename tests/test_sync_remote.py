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

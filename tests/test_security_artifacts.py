from __future__ import annotations

import hashlib
import io
import os
from pathlib import Path
import tarfile
import zipfile

import pytest

from agent_engineering_kit.catalog import LockedComponent
from agent_engineering_kit.errors import AgentKitError
from agent_engineering_kit.paths import KitPaths
from agent_engineering_kit.process import CommandResult
from agent_engineering_kit.security_artifacts import install_release, platform_key
from agent_engineering_kit.security_python import resolve_python
from agent_engineering_kit.security_tools import SecurityToolManager


def release_fixture(tmp_path, monkeypatch, system='Windows', *, symlink=False):
    monkeypatch.setattr('agent_engineering_kit.security_artifacts.platform.system', lambda: system)
    monkeypatch.setattr('agent_engineering_kit.security_artifacts.platform.machine', lambda: 'AMD64')
    mirror = tmp_path / 'corporate mirror'
    directory = mirror / 'gitleaks/releases/v8.30.1'
    directory.mkdir(parents=True)
    name = 'gitleaks.exe' if system == 'Windows' else 'gitleaks'
    archive = directory / ('release.zip' if system == 'Windows' else 'release.tar.gz')
    if system == 'Windows':
        with zipfile.ZipFile(archive, 'w') as package:
            info = zipfile.ZipInfo(name)
            if symlink:
                info.external_attr = 0o120777 << 16
            package.writestr(info, b'verified binary')
            package.writestr('../outside', b'must not be extracted')
    else:
        with tarfile.open(archive, 'w:gz') as package:
            info = tarfile.TarInfo(name)
            info.size = len(b'verified binary')
            if symlink:
                info.type = tarfile.SYMTYPE
                info.linkname = '../outside'
            package.addfile(info, io.BytesIO(b'verified binary'))
    digest = hashlib.sha256(archive.read_bytes()).hexdigest()
    lock = LockedComponent('gitleaks', 'v8.30.1', 'a' * 40, {'artifacts': {
        platform_key(): {'filename': archive.name, 'sha256': digest},
    }})
    item = {'id': 'gitleaks', 'command': 'gitleaks', 'required': True,
            'platforms': ['windows', 'darwin', 'linux'],
            'installation': {'type': 'binary-release', 'release_path': 'gitleaks/releases/{version}', 'version_args': ['version']}}
    return mirror, archive, item, lock, name


@pytest.mark.parametrize('system', ['Windows', 'Linux', 'Darwin'])
def test_release_is_verified_then_reused_from_cache_without_mirror(tmp_path, monkeypatch, system):
    mirror, archive, item, lock, name = release_fixture(tmp_path, monkeypatch, system)
    root = tmp_path / 'managed'
    state = install_release(root, item, lock, mirror.as_uri())
    assert (root / 'bin' / name).read_bytes() == b'verified binary'
    assert state['artifact_sha256'] == hashlib.sha256(archive.read_bytes()).hexdigest()
    assert not (tmp_path / 'outside').exists()
    archive.unlink()
    assert install_release(root, item, lock, mirror.as_uri()) == state


def test_corrupt_mirror_is_rejected_without_overwriting_previous_binary(tmp_path, monkeypatch):
    mirror, archive, item, lock, name = release_fixture(tmp_path, monkeypatch)
    archive.write_bytes(b'wrong corporate artifact')
    root = tmp_path / 'managed'
    (root / 'bin').mkdir(parents=True)
    (root / 'bin' / name).write_bytes(b'previous verified binary')
    with pytest.raises(AgentKitError, match='SHA-256'):
        install_release(root, item, lock, mirror.as_uri())
    assert (root / 'bin' / name).read_bytes() == b'previous verified binary'
    assert not (root / 'downloads' / archive.name).exists()


@pytest.mark.parametrize('system', ['Windows', 'Linux'])
def test_release_rejects_symlink_executable(tmp_path, monkeypatch, system):
    mirror, _, item, lock, name = release_fixture(tmp_path, monkeypatch, system, symlink=True)
    with pytest.raises(AgentKitError, match='executable'):
        install_release(tmp_path / 'managed', item, lock, mirror.as_uri())
    assert not (tmp_path / 'managed/bin' / name).exists()


def test_manager_installs_release_without_go_and_checks_version(tmp_path, monkeypatch):
    mirror, _, item, lock, name = release_fixture(tmp_path, monkeypatch)
    repo = tmp_path / 'kit'
    repo.mkdir()
    (repo / 'kit-settings.env').write_text('KIT_SECURITY_GITHUB_BASE_URL=' + mirror.as_uri(), encoding='utf-8')
    paths = KitPaths(repo, tmp_path / 'data', tmp_path / 'runtime', tmp_path / 'projects', tmp_path / 'overrides')
    calls = []

    def runner(args, **kwargs):
        calls.append(args)
        assert Path(args[0]).name == name and args[1:] == ['version']
        return CommandResult(tuple(args), 0, '8.30.1', '')

    manager = SecurityToolManager(repo, paths, runner=runner)
    monkeypatch.setattr(manager, 'desired', lambda: [(item, lock)])
    assert manager.install().ok
    assert manager.status()[0]['status'] == 'ACTIVE'
    assert manager.status()[0]['artifact_platform'] == 'windows-x64'
    assert manager.install().ok
    assert len(calls) == 2


def test_python_reuses_installed_compatible_interpreter_once():
    calls = []

    def runner(args, **kwargs):
        calls.append(args)
        assert args[:3] == ['uv', 'python', 'find']
        assert '--no-python-downloads' in args
        return CommandResult(tuple(args), 0, 'C:/Python312/python.exe\n', '')

    cache = {}
    for _ in range(3):
        assert resolve_python('>=3.12,<3.14', runner, {}, cache) == 'C:/Python312/python.exe'
    assert len(calls) == 1


def test_python_download_failure_is_shared_instead_of_three_long_retries():
    calls = []

    def runner(args, **kwargs):
        calls.append(args)
        return CommandResult(tuple(args), 1, '', 'corporate timeout')

    cache = {}
    for _ in range(3):
        with pytest.raises(AgentKitError, match='corporate timeout'):
            resolve_python('>=3.12,<3.14', runner, {'UV_PYTHON_DOWNLOADS': 'automatic'}, cache)
    assert len(calls) == 2
    assert calls[-1] == ['uv', 'python', 'install', '3.13']


@pytest.mark.parametrize('policy', ['never', 'manual'])
def test_python_download_policy_is_respected(policy):
    calls = []

    def runner(args, **kwargs):
        calls.append(args)
        return CommandResult(tuple(args), 1, '', 'not found')

    with pytest.raises(AgentKitError, match='запрещены'):
        resolve_python('>=3.12,<3.14', runner, {'UV_PYTHON_DOWNLOADS': policy}, {})
    assert len(calls) == 1


def test_python_preparation_uses_configured_mirror_and_then_resolves_path():
    calls = []
    mirror = {'UV_PYTHON_INSTALL_MIRROR': 'https://nexus.example.test/python', 'UV_PYTHON_DOWNLOADS': 'automatic'}

    def runner(args, **kwargs):
        calls.append(args)
        assert kwargs['env'] == mirror
        return CommandResult(tuple(args), 1 if len(calls) == 1 else 0,
                             'C:/managed/python.exe' if len(calls) == 3 else '', '')

    assert resolve_python('>=3.12,<3.14', runner, mirror, {}) == 'C:/managed/python.exe'
    assert len(calls) == 3


def test_uv_source_archive_and_runtime_use_the_same_corporate_mirror(tmp_path, monkeypatch):
    monkeypatch.delenv('UV_PYTHON_INSTALL_MIRROR', raising=False)
    monkeypatch.delenv('UV_DEFAULT_INDEX', raising=False)
    repo = tmp_path / 'kit'
    repo.mkdir()
    (repo / 'kit-settings.env').write_text(
        'KIT_SECURITY_GITHUB_BASE_URL=https://nexus.example.test/github\n'
        'KIT_SECURITY_PYPI_INDEX_URL=https://nexus.example.test/pypi/simple\n')
    paths = KitPaths(repo, tmp_path / 'data', tmp_path / 'runtime', tmp_path / 'projects', tmp_path / 'overrides')
    item = {'id': 'evaluator', 'command': 'evaluator', 'required': True,
            'platforms': ['windows', 'darwin', 'linux'],
            'installation': {'type': 'uv-tool', 'python': '>=3.12,<3.14', 'requirement': 'evaluator @ {source}'}}
    lock = LockedComponent('evaluator', 'v0.3.0', 'a' * 40, {'source_archive': {
        'path': 'NVIDIA/Example/archive/' + 'a' * 40 + '.tar.gz', 'sha256': 'b' * 64,
    }})
    verified_archive = tmp_path / 'verified.tar.gz'
    verified_archive.write_bytes(b'fixture source')

    def download(url, target, sha):
        assert url == 'https://nexus.example.test/github/' + lock.metadata['source_archive']['path']
        assert sha == 'b' * 64
        return verified_archive

    monkeypatch.setattr('agent_engineering_kit.security_tools.cached_download', download)

    def runner(args, **kwargs):
        if args[:3] == ['uv', 'python', 'find']:
            return CommandResult(tuple(args), 0, 'C:/Python312/python.exe', '')
        if args[:3] == ['uv', 'tool', 'install']:
            assert args[args.index('--python') + 1] == 'C:/Python312/python.exe'
            assert args[-1] == 'evaluator @ ' + verified_archive.as_uri()
            assert kwargs['env']['UV_DEFAULT_INDEX'] == 'https://nexus.example.test/pypi/simple'
            assert kwargs['env']['UV_PYTHON_INSTALL_MIRROR'].endswith('/astral-sh/python-build-standalone/releases/download')
            binary = manager.tool_root('evaluator') / 'bin' / ('evaluator.exe' if os.name == 'nt' else 'evaluator')
            binary.write_bytes(b'fake scanner')
            return CommandResult(tuple(args), 0, '', '')
        return CommandResult(tuple(args), 0, 'evaluator 0.3.0', '')

    manager = SecurityToolManager(repo, paths, runner=runner)
    monkeypatch.setattr(manager, 'desired', lambda: [(item, lock)])
    assert manager.install().ok


def test_source_archive_hash_failure_stops_before_uv_tool_install(tmp_path, monkeypatch):
    root = tmp_path / 'mirror'
    archive = root / ('a' * 40 + '.tar.gz')
    root.mkdir()
    archive.write_bytes(b'wrong source archive')
    repo = tmp_path / 'kit'
    repo.mkdir()
    (repo / 'kit-settings.env').write_text('KIT_SECURITY_GITHUB_BASE_URL=' + root.as_uri())
    paths = KitPaths(repo, tmp_path / 'data', tmp_path / 'runtime', tmp_path / 'projects', tmp_path / 'overrides')
    item = {'id': 'evaluator', 'command': 'evaluator', 'platforms': ['windows', 'darwin', 'linux'],
            'installation': {'type': 'uv-tool', 'python': '3.13', 'requirement': 'evaluator @ {source}'}}
    lock = LockedComponent('evaluator', 'v0.3.0', 'a' * 40, {'source_archive': {'path': archive.name, 'sha256': 'b' * 64}})
    manager = SecurityToolManager(repo, paths, runner=lambda *_args, **_kwargs: pytest.fail('Unverified source must not reach uv'))
    monkeypatch.setattr(manager, 'desired', lambda: [(item, lock)])
    result = manager.install()
    assert not result.ok
    assert any('SHA-256' in row.message for row in result.diagnostics)

"""Проверенные release-архивы из GitHub, корпоративного зеркала или локального каталога."""

from __future__ import annotations

import hashlib
import os
import platform
import re
import shutil
import stat
import tarfile
import tempfile
from pathlib import Path, PurePosixPath
from urllib.error import URLError
from urllib.request import urlopen
import zipfile

from .errors import AgentKitError


MAX_BYTES = 128 * 1024 * 1024


def github_url(base: str, path: str) -> str:
    parts = PurePosixPath(path)
    if parts.is_absolute() or '..' in parts.parts or '\\' in path or '?' in path or '#' in path:
        raise AgentKitError('Некорректный путь release-артефакта в lock-файле')
    return base.rstrip('/') + '/' + path


def platform_key() -> str:
    architecture = platform.machine().lower()
    aliases = {'amd64': 'x64', 'x86_64': 'x64', 'aarch64': 'arm64', 'arm64': 'arm64',
               'x86': 'x32', 'i386': 'x32', 'i686': 'x32', 'armv7l': 'armv7', 'armv6l': 'armv6'}
    if architecture not in aliases:
        raise AgentKitError('Release security tool не поддерживает архитектуру этой машины')
    return platform.system().lower() + '-' + aliases[architecture]


def file_sha256(path: Path) -> str:
    with path.open('rb') as stream:
        digest = hashlib.sha256()
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(chunk)
    return digest.hexdigest()


def cached_download(url: str, target: Path, expected: str) -> Path:
    if not re.fullmatch('[0-9a-f]{64}', expected):
        raise AgentKitError('Release security tool требует SHA-256 в lock-файле')
    if target.is_file() and not target.is_symlink() and file_sha256(target) == expected:
        return target
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as stream:
            temporary = Path(stream.name)
            with urlopen(url, timeout=20) as response:
                total = 0
                while chunk := response.read(1024 * 1024):
                    total += len(chunk)
                    if total > MAX_BYTES:
                        raise AgentKitError('Release-архив превысил допустимый размер')
                    stream.write(chunk)
        if file_sha256(temporary) != expected:
            raise AgentKitError('SHA-256 release-архива не совпадает с lock; проверьте содержимое зеркала. '
                                'Архив не установлен, переход к непроверенному источнику не выполняется')
        os.replace(temporary, target)
        return target
    except (OSError, URLError) as error:
        raise AgentKitError('Не удалось получить release-архив; проверьте KIT_SECURITY_GITHUB_BASE_URL '
                            'и доступ к корпоративному зеркалу') from error
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def install_release(root: Path, item: dict, lock, base: str) -> dict:
    key = platform_key()
    artifact = lock.metadata.get('artifacts', {}).get(key)
    if not isinstance(artifact, dict):
        raise AgentKitError(f'В lock отсутствует release-артефакт для {key}')
    filename = artifact.get('filename', '')
    if not filename or Path(filename).name != filename or '/' in filename or '\\' in filename:
        raise AgentKitError('Некорректное имя release-архива в lock')
    prefix = item['installation']['release_path'].replace('{version}', lock.version)
    archive = cached_download(github_url(base, prefix + '/' + filename), root / 'downloads' / filename, artifact.get('sha256', ''))
    binary_name = item['command'] + ('.exe' if platform.system() == 'Windows' else '')
    destination = root / 'bin' / binary_name
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=destination.parent, delete=False) as stream:
            temporary = Path(stream.name)
            if filename.endswith('.zip'):
                with zipfile.ZipFile(archive) as package:
                    entry = package.getinfo(binary_name)
                    if entry.is_dir() or stat.S_ISLNK(entry.external_attr >> 16) or entry.file_size > MAX_BYTES:
                        raise AgentKitError('Некорректный executable в release-архиве')
                    with package.open(entry) as source:
                        shutil.copyfileobj(source, stream)
            else:
                with tarfile.open(archive, 'r:gz') as package:
                    entry = package.getmember(binary_name)
                    if not entry.isfile() or entry.size > MAX_BYTES:
                        raise AgentKitError('Некорректный executable в release-архиве')
                    with package.extractfile(entry) as source:
                        shutil.copyfileobj(source, stream)
        temporary.chmod(0o755)
        os.replace(temporary, destination)
    except (OSError, KeyError, tarfile.TarError, zipfile.BadZipFile) as error:
        raise AgentKitError('Не удалось извлечь executable из проверенного release-архива') from error
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
    return {'artifact_sha256': artifact['sha256'], 'artifact_platform': key}

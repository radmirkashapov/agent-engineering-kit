"""Общая подготовка совместимого Python для изолированных security tools."""

from __future__ import annotations

import os

from .errors import AgentKitError


def resolve_python(request: str, runner, environment: dict, cache: dict) -> str:
    if request in cache:
        value = cache[request]
        if isinstance(value, AgentKitError):
            raise value
        return value
    command = ['uv', 'python', 'find', '--system', '--no-python-downloads', request]
    try:
        found = runner(command, env=environment)
        if not found.ok:
            policy = environment.get('UV_PYTHON_DOWNLOADS', os.environ.get('UV_PYTHON_DOWNLOADS', 'automatic'))
            if policy in {'never', 'manual'}:
                raise AgentKitError('Совместимый Python 3.12–3.13 не найден; загрузки запрещены настройкой uv')
            installed = runner(['uv', 'python', 'install', '3.13'], env=environment)
            if not installed.ok:
                raise AgentKitError('Не удалось автоматически подготовить Python 3.13. '
                                    'Задайте KIT_SECURITY_GITHUB_BASE_URL для корпоративного зеркала.\n'
                                    + installed.stderr + installed.stdout)
            found = runner(command, env=environment)
        if not found.ok or not found.stdout.strip() or len(found.stdout.strip().splitlines()) != 1:
            raise AgentKitError('uv не нашёл совместимый Python после подготовки')
        cache[request] = found.stdout.strip()
        return cache[request]
    except AgentKitError as error:
        cache[request] = error
        raise

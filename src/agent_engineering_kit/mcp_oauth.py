"""Запуск нативной OAuth-переавторизации для remote MCP без доступа к токенам."""

from __future__ import annotations

import shutil
from collections.abc import Callable
from typing import Any

from .errors import AgentKitError
from .paths import KitPaths
from .process import CommandResult, run_command


_SUPPORTED_CLIENTS = ("codex", "opencode")


def reauthenticate_native_mcp(
    server: dict[str, Any],
    paths: KitPaths,
    *,
    clients: list[str] | None = None,
    runner: Callable[..., CommandResult] = run_command,
) -> list[dict[str, str]]:
    """Сбросить и заново получить OAuth только в нативном хранилище клиента."""
    installation = dict(server.get("installation", {}))
    if installation.get("type") != "remote" or installation.get("authentication") != "oauth":
        raise AgentKitError(f"MCP {server['id']} не использует remote OAuth")
    scopes = installation.get("oauth_scopes", [])
    if not isinstance(scopes, list) or not scopes or not all(isinstance(scope, str) and scope for scope in scopes):
        raise AgentKitError(f"MCP {server['id']} не объявляет OAuth scopes")

    selected = clients or list(_SUPPORTED_CLIENTS)
    unsupported = sorted(set(selected) - set(_SUPPORTED_CLIENTS))
    if unsupported:
        raise AgentKitError(f"Нативная OAuth-переавторизация не поддержана для: {', '.join(unsupported)}")

    name = str(server.get("registration_name", f"agent-kit-{server['id']}"))
    results: list[dict[str, str]] = []
    for client in selected:
        executable = shutil.which(client)
        if executable is None:
            if clients:
                raise AgentKitError(f"Клиент {client} не найден в PATH")
            continue
        runner([executable, "mcp", "logout", name], cwd=paths.state)
        if client == "codex":
            command = [executable, "mcp", "login", name, "--scopes", ",".join(scopes)]
        else:
            command = [executable, "mcp", "auth", name]
        result = runner(command, cwd=paths.state)
        if not result.ok:
            raise AgentKitError(f"OAuth-переавторизация {server['id']} в клиенте {client} не завершена")
        results.append({"client": client, "status": "AUTHENTICATED"})
    if not results:
        raise AgentKitError("Не найден поддерживаемый клиент для native OAuth-переавторизации")
    return results

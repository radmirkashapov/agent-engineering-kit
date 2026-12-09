"""Reconcile known local env sources from the canonical Kit checkout.

Validate the entire input set before writing; each destination is replaced
atomically. Filesystem failures across separate stores are not a transaction.
"""

from __future__ import annotations

import argparse
import os
import stat
from contextlib import nullcontext
from pathlib import Path
from typing import Callable

from .client_models import list_client_models
from .errors import AgentKitError
from .mcp_credentials import McpCredentialStore, credential_requirements, parse_credentials
from .mcp_manager import McpManager
from .model_credentials import ModelCredentialStore
from .paths import KitPaths, resolve_paths
from .settings_env import read_settings
from .skill_credentials import Credentials


def _read_source(path: Path) -> str | None:
    """Read an immutable in-memory input; no shell, symlinks or special files."""
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    except OSError:
        raise AgentKitError(f"Не удалось проверить env source: {path.name}") from None
    if not stat.S_ISREG(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
        raise AgentKitError(f"Env source должен быть обычным файлом: {path.name}")
    try:
        if os.name == "nt":
            from .managed_paths import _windows_pin
            pin = _windows_pin(path)
            flags = os.O_RDONLY | os.O_BINARY
        else:
            pin = nullcontext()
            flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
        with pin:
            fd = os.open(path, flags)
            with os.fdopen(fd, "r", encoding="utf-8") as stream:
                if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                    raise AgentKitError(f"Env source должен быть обычным файлом: {path.name}")
                return stream.read()
    except (OSError, UnicodeError):
        raise AgentKitError(f"Не удалось прочитать env source: {path.name}") from None


def sync_repository_env(repository: Path, paths: KitPaths, *, project=None) -> list[str]:
    """Replace present sources only; never discover sources from arbitrary cwd."""
    read_settings(repository, paths.overrides, project.identifier if project else None)
    pending: list[tuple[str, Callable[[], object]]] = []

    def prepare(path: Path, allowed: set[str] | None, apply: Callable[[str], object]) -> bool:
        text = _read_source(path)
        if text is None:
            return False
        try:
            parse_credentials(text, allowed=allowed)
        except AgentKitError as error:
            raise AgentKitError(f"{path.name}: {error}") from None
        pending.append((path.name, lambda: apply(text)))
        return True

    # Do not resolve optional catalogs when there is no corresponding input.
    mcp_source = repository / "mcp-creds.env"
    if not os.path.lexists(mcp_source):
        mcp_source = repository / ".env"
    if os.path.lexists(mcp_source):
        servers = McpManager(repository, paths).available(project)
        prepare(mcp_source, set(credential_requirements(servers)),
                lambda text: McpCredentialStore(paths).import_text(text, servers))

    model_source = repository / "model-creds.env"
    if os.path.lexists(model_source):
        providers = list_client_models(repository, paths)
        allowed = {str(item["api_key_env"]) for item in providers if item.get("api_key_env")}
        prepare(model_source, allowed, lambda text: ModelCredentialStore(paths).import_text(text, providers))

    prepare(repository / "skills-creds.env", None, Credentials().import_text)
    for path in sorted(repository.glob("skills-creds.*.env")):
        profile = path.name[len("skills-creds."):-len(".env")]
        if profile == "example":
            continue
        if profile == "default":
            raise AgentKitError("Для default профиля используйте только skills-creds.env")
        prepare(path, None, Credentials(profile=profile).import_text)

    for _name, apply in pending:
        apply()
    # Names only: no input content or secret metadata enters the report.
    return [name for name, _apply in pending]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repository", type=Path)
    args = parser.parse_args(argv)
    try:
        paths = resolve_paths()
        for name in sync_repository_env(args.repository.resolve(), paths):
            print(f"Env imported: {name}")
    except AgentKitError as error:
        parser.exit(1, f"{error}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

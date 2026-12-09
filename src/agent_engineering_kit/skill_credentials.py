"""Shared, user-owned skill credentials; no client or launcher contract required.

Scripts may read the documented file format themselves or use ``get``. Values
are never exported to os.environ and are re-read for each lookup (rotation).
"""

from __future__ import annotations

import os
import re
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

from .errors import AgentKitError
from .managed_paths import managed_directory
from .mcp_credentials import McpCredentialStore, parse_credentials


def _name(name: str) -> None:
    if not isinstance(name, str) or re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name) is None:
        raise AgentKitError("Некорректное имя переменной credentials skill")


def requirements(skills: Iterable[Mapping[str, Any]]) -> dict[str, dict[str, list[str]]]:
    """Aggregate optional frontmatter declarations, without granting access."""
    result: dict[str, dict[str, list[str]]] = {}
    for skill in skills:
        requires = skill.get("requires", {})
        declared = requires.get("credentials", {}) if isinstance(requires, Mapping) else {}
        if not isinstance(declared, Mapping):
            raise AgentKitError("requires.credentials должен быть object")
        for name, spec in declared.items():
            _name(name)
            if (not isinstance(spec, Mapping) or type(spec.get("required")) is not bool
                    or not isinstance(spec.get("description"), str) or not spec["description"].strip()):
                raise AgentKitError(f"Некорректное требование credentials: {name}")
            bucket = result.setdefault(name, {"required_by": [], "optional_for": []})
            bucket["required_by" if spec["required"] else "optional_for"].append(str(skill["name"]))
    return {name: {key: sorted(set(owners)) for key, owners in bucket.items()}
            for name, bucket in sorted(result.items())}


class Credentials:
    """ENV first, then ~/.agent-kit/skills[.<profile>].env; plaintext, private OS file.

    ``home`` is an explicit embedding/test override, independent of Kit data home.
    Every process running as the same OS user may be able to read this file.
    """

    def __init__(self, *, profile: str = "default", home: Path | None = None):
        if not isinstance(profile, str) or re.fullmatch(r"[a-z][a-z0-9_-]{0,63}", profile) is None:
            raise AgentKitError("Некорректное имя профиля credentials skill")
        self.home = (home or Path.home()).expanduser().absolute()
        filename = "skills.env" if profile == "default" else f"skills.{profile}.env"
        self.path = self.home / ".agent-kit" / filename

    def load(self) -> dict[str, str]:
        try:
            with managed_directory(self.home, self.path.parent) as directory:
                if directory is None:
                    return {}
                # Check the directory on reads as well as file mode in read().
                if os.name == "posix" and os.fstat(directory.descriptor).st_mode & 0o077:
                    raise AgentKitError("Небезопасные права ~/.agent-kit: требуется 0700")
                with directory.read(self.path.name) as stream:
                    return {} if stream is None else parse_credentials(stream.read(), allowed=None)
        except (OSError, UnicodeError):
            raise AgentKitError("Не удалось прочитать файл credentials skills") from None

    def get(self, name: str, default: str | None = None, *, required: bool = True) -> str | None:
        _name(name)
        # A nonempty explicit environment value does not require file access.
        value = os.environ.get(name) or self.load().get(name)
        if value:
            return value
        if required:
            raise AgentKitError(f"Не задана переменная credentials skill: {name}")
        return default

    def import_file(self, source: Path) -> Path:
        try:
            text = source.read_text(encoding="utf-8")
        except (OSError, UnicodeError):
            raise AgentKitError("Не удалось прочитать файл credentials skills") from None
        return self.import_text(text)

    def import_text(self, text: str) -> Path:
        values = parse_credentials(text, allowed=None)
        try:
            with managed_directory(self.home, self.path.parent, create=True, private=True) as directory:
                McpCredentialStore._atomic_write(
                    self.path, "".join(f"{name}={value}\n" for name, value in sorted(values.items())), directory,
                )
        except (OSError, UnicodeError):
            raise AgentKitError("Не удалось импортировать credentials skills") from None
        return self.path

    def status(self, skills: Iterable[Mapping[str, Any]] = ()) -> list[dict[str, Any]]:
        declared = requirements(skills)
        values = self.load()
        rows = []
        for name in sorted(set(declared) | set(values)):
            owners = declared.get(name, {"required_by": [], "optional_for": []})
            source = "ENV" if os.environ.get(name) else ("FILE" if values.get(name) else None)
            rows.append({"name": name, "status": "SET" if source else (
                "MISSING" if owners["required_by"] else "OPTIONAL"), "source": source, **owners})
        return rows

    def clear(self) -> bool:
        try:
            with managed_directory(self.home, self.path.parent) as directory:
                return directory.unlink(self.path.name) if directory is not None else False
        except OSError:
            raise AgentKitError("Не удалось удалить credentials skills") from None


def get(name: str, default: str | None = None, *, required: bool = True,
        profile: str = "default") -> str | None:
    """Read one credential without modifying the process environment."""
    return Credentials(profile=profile).get(name, default, required=required)

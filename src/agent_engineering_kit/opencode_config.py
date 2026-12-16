"""Выбор схемы OpenCode V1/V2 для всех адаптеров Kit."""

from __future__ import annotations

import re
import shutil
from functools import lru_cache
from pathlib import Path

from .errors import AgentKitError
from .process import run_command


@lru_cache(maxsize=8)
def _probe_major(executable: str, modified: int) -> int:
    completed = run_command([executable, "--version"])
    match = re.search(r"(?m)^(?:opencode\s+)?v?(\d+)\.\d+\.\d+(?:\S*)\s*$", completed.stdout.strip())
    if not completed.ok or not match or int(match[1]) not in {1, 2}:
        raise AgentKitError("Не удалось определить схему OpenCode через opencode --version; конфигурация не изменена")
    return int(match[1])


def installed_major() -> int | None:
    executable = shutil.which("opencode")
    if executable:
        return _probe_major(executable, Path(executable).stat().st_mtime_ns)
    return None


def config_major(document: dict) -> int:
    """Использовать установленный CLI, иначе сохранить схему существующего config."""
    installed = installed_major()
    if installed is not None:
        return installed
    if "provider" in document and "providers" not in document:
        return 1
    return 2

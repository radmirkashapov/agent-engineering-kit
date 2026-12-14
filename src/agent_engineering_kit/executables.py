"""Platform-aware lookup of Kit-managed binaries (without shell invocation)."""

import platform
import shutil
from pathlib import Path

from .errors import AgentKitError
from .process import run_command


def managed_executable(directory: Path, command: str) -> Path | None:
    candidate = directory / command
    # Append rather than replace suffix: scanner.v2 -> scanner.v2.exe.
    if platform.system() == "Windows" and not command.lower().endswith(".exe"):
        windows = candidate.with_name(candidate.name + ".exe")
        if windows.is_file():
            return windows
    return candidate if candidate.is_file() else None


def windows_git_bash(*, runner=run_command) -> Path:
    """Use Git for Windows' Bash, never the unrelated Windows/WSL launcher."""
    git = shutil.which('git')
    roots = list(Path(git).resolve().parents[:3]) if git else []

    def find(candidates):
        for root in candidates:
            for relative in ('bin/bash.exe', 'usr/bin/bash.exe'):
                path = root / relative
                if path.is_file():
                    return path
        return None

    if found := find(roots):
        return found
    if git:
        # Shim-based installations expose the real distribution via exec-path.
        result = runner([git, '--exec-path'], encoding='utf-8')
        if result.ok and result.stdout.strip():
            if found := find(Path(result.stdout.strip()).resolve().parents[:5]):
                return found
    raise AgentKitError('Для установки Codebase Memory без PowerShell нужен Git for Windows с Git Bash')

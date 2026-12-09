"""Platform-aware lookup of Kit-managed binaries (without shell invocation)."""

import platform
from pathlib import Path


def managed_executable(directory: Path, command: str) -> Path | None:
    candidate = directory / command
    # Append rather than replace suffix: scanner.v2 -> scanner.v2.exe.
    if platform.system() == "Windows" and not command.lower().endswith(".exe"):
        windows = candidate.with_name(candidate.name + ".exe")
        if windows.is_file():
            return windows
    return candidate if candidate.is_file() else None

"""Explicit opt-in bridge to an existing default WSL2 distribution."""

from __future__ import annotations

import shutil
from pathlib import Path

from .errors import AgentKitError


class WslBumblebee:
    def __init__(self, runner):
        self.runner = runner

    def command(self, *args: str) -> list[str]:
        executable = shutil.which("wsl.exe") or shutil.which("wsl")
        if executable is None:
            raise AgentKitError("Bumblebee включён: установите WSL2 вручную или задайте KIT_BUMBLEBEE_ENABLED=false")
        return [executable, "--exec", *args]

    def run(self, command: list[str]):
        try:
            # WSL tools emit UTF-8, independently of the Windows ANSI code page.
            return self.runner(command, encoding="utf-8")
        except (UnicodeError, OSError):
            raise AgentKitError("Bumblebee: не удалось выполнить команду WSL2; проверьте дистрибутив и его вывод") from None

    def path(self, path: Path) -> str:
        result = self.run(self.command("wslpath", "-a", "-u", str(path)))
        value = result.stdout.strip()
        if not result.ok or not value.startswith("/") or "\n" in value or "\x00" in value:
            raise AgentKitError("Bumblebee: не удалось преобразовать путь через WSL2; проверьте default-дистрибутив и его доступ к файлам")
        return value

    def check(self) -> None:
        kernel = self.run(self.command("uname", "-r"))
        if not kernel.ok or "wsl2" not in kernel.stdout.lower():
            raise AgentKitError("Bumblebee требует default-дистрибутив WSL2; настройте его вручную или отключите KIT_BUMBLEBEE_ENABLED")
        go = self.run(self.command("go", "version"))
        if not go.ok:
            raise AgentKitError("Bumblebee: установите Go внутри default-дистрибутива WSL2; Windows Go его не заменяет")

    def install_command(self, directory: Path, module: str) -> list[str]:
        return self.command("env", f"GOBIN={self.path(directory)}", "go", "install", module)

    def version_command(self, executable: Path) -> list[str]:
        return self.command("go", "version", "-m", self.path(executable))

    def scan_command(self, executable: Path, target: Path) -> list[str]:
        return self.command(self.path(executable), "scan", "--profile", "project", "--root", self.path(target))

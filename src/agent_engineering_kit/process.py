"""Запуск дочерних процессов без подстановки командной оболочки и утечки окружения."""

from __future__ import annotations

import os
import ntpath
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path


_WINDOWS = os.name == 'nt'


@dataclass(frozen=True)
class CommandResult:
    args: tuple[str, ...]
    returncode: int
    stdout: str
    stderr: str

    @property
    def ok(self) -> bool:
        return self.returncode == 0


def run_command(args: list[str], *, cwd: Path | None = None, env: dict[str, str] | None = None,
                encoding: str | None = None) -> CommandResult:
    effective_env = dict(os.environ)
    if _WINDOWS:
        # Windows environment names are case-insensitive. Avoid two PATH/Path
        # entries when a caller overrides the inherited search path.
        effective_env = {key.upper(): value for key, value in effective_env.items()}
    if env:
        effective_env.update({key.upper(): value for key, value in env.items()} if _WINDOWS else env)
    launch_args = list(args)
    if _WINDOWS and launch_args and not ntpath.dirname(launch_args[0]):
        # CreateProcess does not search a PATH supplied through env=, and does
        # not implement Python's PATHEXT lookup. Select a native binary first.
        found = shutil.which(launch_args[0], path=effective_env.get('PATH', ''))
        if not found:
            return CommandResult(tuple(args), 127, '', f'{launch_args[0]}: executable not found in PATH')
        if ntpath.splitext(found)[1].lower() not in {'.exe', '.com'}:
            # Do not turn a bare .cmd/.bat match into implicit shell execution.
            return CommandResult(tuple(args), 127, '', f'{launch_args[0]}: PATH resolved to a script, not a native executable: {found}')
        launch_args[0] = os.path.abspath(found)
    try:
        completed = subprocess.run(
            launch_args,
            cwd=cwd,
            env=effective_env,
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            check=False,
            **({"encoding": encoding} if encoding is not None else {}),
        )
    except OSError as error:
        program = launch_args[0] if launch_args else '<empty command>'
        return CommandResult(tuple(args), 127, "", f'{program}: {error}')
    return CommandResult(tuple(args), completed.returncode, completed.stdout, completed.stderr)

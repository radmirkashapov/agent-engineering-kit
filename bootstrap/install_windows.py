"""Windows bootstrap for CMD. Uses only Python's standard library."""

from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys
import sysconfig
import tempfile


class InstallError(Exception):
    def __init__(self, message: str, returncode: int = 1):
        super().__init__(message)
        self.returncode = returncode


def _register_repository(repository: Path, data: Path) -> None:
    state = data / 'state'
    state.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(
            mode='w', encoding='utf-8', newline='\n', dir=state,
            prefix='repository-path.', suffix='.tmp', delete=False,
        ) as stream:
            temporary = Path(stream.name)
            stream.write(str(repository) + '\n')
        os.replace(temporary, state / 'repository-path')
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def install(repository: Path, *, environment=None, runner=None) -> None:
    repository = repository.resolve()
    environment = dict(os.environ if environment is None else environment)
    # This invocation installs the selected checkout, even if a different Kit
    # repository was temporarily configured in the calling terminal.
    environment['AGENT_KIT_REPOSITORY'] = str(repository)
    runner = runner or subprocess.run
    git = runner(['git', '-C', str(repository), 'rev-parse', '--show-toplevel'],
                 env=environment, capture_output=True, text=True, encoding='utf-8', check=False)
    if git.returncode or not git.stdout.strip() or Path(git.stdout.strip()).resolve() != repository:
        raise InstallError('Run bootstrap/install.bat from a complete Git checkout, not a ZIP archive or nested copy.')

    def run(arguments: list[str], stage: str, *, optional: bool = False) -> None:
        if arguments[0] == 'pip':
            command = [sys.executable, '-m', *arguments]
        else:
            module = arguments[0].removeprefix('agent_engineering_kit.')
            command = [sys.executable, str(repository / 'bootstrap/agent_kit.py'),
                       *(['--module', module] if module != 'cli' else []), *arguments[1:]]
        result = runner(command, env=environment, cwd=repository, check=False)
        if result.returncode:
            if optional:
                print(f'WARNING: {stage} failed (exit {result.returncode}); continuing Kit installation.', file=sys.stderr)
                return
            hint = (' Run: python bootstrap/agent_kit.py security status'
                    if arguments == ['agent_engineering_kit.cli', 'resync', '--no-update'] else '')
            raise InstallError(f'{stage} failed; installation stopped.{hint}', result.returncode)

    # Never replace the registered checkout when package installation fails.
    print(f'Bootstrap checkout: {repository}; Python: {sys.executable}', flush=True)
    run(['pip', 'install', '--user', str(repository)], 'Python package installation')
    data = Path(environment.get('AGENT_KIT_DATA_HOME') or (
        Path(environment['LOCALAPPDATA']) / 'agent-engineering-kit'
        if environment.get('LOCALAPPDATA') else Path.home() / 'AppData/Local/agent-engineering-kit'
    )).expanduser().resolve()
    _register_repository(repository, data)

    run(['agent_engineering_kit.repository_env', str(repository)], 'Kit env synchronization')
    run(['agent_engineering_kit.cli', 'models', 'sync'], 'Client model synchronization', optional=True)
    if (repository / 'kit-settings.env').is_file() or (data / 'kit-settings.env').is_file():
        run(['agent_engineering_kit.cli', 'resync', '--no-update'], 'Kit settings synchronization')

    print(f'agent-kit installed. Canonical repository: {repository}')
    print('If you move the checkout, run bootstrap/install.bat again.')
    print('Run (works without agent-kit in PATH):')
    for arguments in ('resync --no-update', 'validate --ci', 'doctor'):
        print(f'python bootstrap/agent_kit.py {arguments}')
    scripts = sysconfig.get_path('scripts', scheme=sysconfig.get_preferred_scheme('user'))
    print(f'To use the agent-kit command, add this directory to your user PATH: {scripts}')
    print('Then restart the terminal and AI clients so they inherit the updated PATH.')


def main() -> int:
    if sys.version_info < (3, 10):
        print('ERROR: agent-kit requires Python 3.10 or newer.', file=sys.stderr)
        return 1
    try:
        install(Path(__file__).resolve().parent.parent)
    except InstallError as error:
        print(f'ERROR: {error}', file=sys.stderr)
        return error.returncode
    except (OSError, UnicodeError) as error:
        print(f'ERROR: Windows bootstrap could not access a required program or file: {error}', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

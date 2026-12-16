"""Run Kit from this checkout, independently of other installed copies."""

from __future__ import annotations

import os
from pathlib import Path
import runpy
import sys


def main() -> int:
    repository = Path(__file__).resolve().parent.parent
    source = repository / 'src'
    if not (source / 'agent_engineering_kit/cli.py').is_file():
        print('ERROR: Kit source is missing; update the complete checkout before running bootstrap.', file=sys.stderr)
        return 1
    arguments = sys.argv[1:]
    module = 'cli'
    if arguments[:1] == ['--module']:
        if arguments[1:2] != ['repository_env']:
            print('ERROR: bootstrap supports only the repository_env helper module.', file=sys.stderr)
            return 2
        module = 'repository_env'
        arguments = arguments[2:]
    # Select this checkout for this process and any Python child processes.
    # The parent terminal's environment remains unchanged.
    sys.path.insert(0, str(source))
    inherited = os.environ.get('PYTHONPATH')
    os.environ['PYTHONPATH'] = str(source) + (os.pathsep + inherited if inherited else '')
    os.environ['AGENT_KIT_REPOSITORY'] = str(repository)
    sys.argv = ['agent-kit', *arguments]
    runpy.run_module('agent_engineering_kit.' + module, run_name='__main__', alter_sys=True)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

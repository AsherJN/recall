#!/usr/bin/env python3
"""Guided controller check in your own terminal: names one input at a time and shows what a game
reading XInput gets for it.

    python3 tests/controllers/guide.py                 # the test runtime (phase2-20261122.1-dev)
    python3 tests/controllers/guide.py <runtime folder or name under the app's runtimes/>

Runs tests/controllers/guide.c under Wine in the scratch prefix of run.py (runtime/controllers/prefix),
never in the app's environment. Quit Recall first. Ctrl-C stops it.
"""
import os
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import run  # noqa: E402  (prefix, toolchain and Wine environment)

RUNTIMES = Path.home() / 'Library/Application Support/Overwatch2Mac/runtimes'
DEFAULT = 'phase2-20261122.1-dev'


def main():
    name = sys.argv[1] if len(sys.argv) > 1 else DEFAULT
    engine = (Path(name) if '/' in name else RUNTIMES / name).resolve()
    if not (engine / 'bin/wine').exists():
        sys.exit(f'no runtime at {engine}')
    exe = run.LOGS / 'guide.exe'
    run.LOGS.mkdir(parents=True, exist_ok=True)
    subprocess.run([str(run.MINGW_CLANG), '-O2', '-Wall', str(HERE / 'guide.c'), '-lxinput1_4', '-o', str(exe)],
                   check=True)
    env = run.wine_env(engine, run.PREFIX, debug='-all')
    if not (run.PREFIX / 'system.reg').exists():
        print('Making the scratch prefix (once)…', flush=True)
        run.PREFIX.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run([str(engine / 'bin/wine'), 'wineboot', '-i'], env=env, capture_output=True, check=True)
        subprocess.run([str(engine / 'bin/wineserver'), '-w'], env=env, check=True)
    print(f'Runtime: {engine.name}\nStarting Wine (a few seconds)…', flush=True)
    try:
        # Wine's services find the controller on the first start; the check itself waits for it.
        code = subprocess.run([str(engine / 'bin/wine'), str(exe)], env=env).returncode
    except KeyboardInterrupt:
        code = 130
        print('\nstopped')
    finally:
        subprocess.run([str(engine / 'bin/wineserver'), '-k'], env=env, capture_output=True)
        subprocess.run([str(engine / 'bin/wineserver'), '-w'], env=env, capture_output=True)
    sys.exit(code)


if __name__ == '__main__':
    main()

#!/usr/bin/env python3
"""Key message times on a FEX engine: a late release is never stamped before the repeat ahead of it.

    python3 tests/engines/key_times.py <archive> [<archive> ...]

Wine 12's Mac driver turns on the server's own key repeat. The server stamps a repeat with the time
it makes it; a key event from the driver carries the time the key moved. A release that took a few
milliseconds to arrive was queued after a repeat made in that gap but stamped earlier than it, and
Overwatch, which orders its input by message time, kept the key held (REC-168, December 2026).

key_times.c holds S into the repeats 40 times and lets go with a time 8 ms in the past, as a release
arriving late does, then counts the releases whose time is earlier than the key-down before them.
fex-20261215.4 is the control: it must show the fault, or the test is not looking at it. Every other
FEX engine must show none.

The same HEADLESS_WINE worker as run.py, one disposable prefix per engine. No Battle.net, game,
visible windows, pointer or real input. Takes about a minute per engine.
"""
import argparse
from pathlib import Path
import re
import subprocess
import sys
import tempfile

from run import Check, MINGW, ROOT, engine_of

# The engine that shipped the fault, by archive hash.
CONTROL = {'fex-20261215.4': '62d4921b9ab2c758b95413c85e85eaabf25942c1e53275ea864787e6a78ed774'}


def exercise(archive):
    engine = engine_of(archive.resolve())
    if engine['kind'] != 'fex':
        raise ValueError("Only the FEX engine's Wine makes its own key repeats: give a FEX engine archive")
    control = engine['version'] in CONTROL
    if control and engine['sha256'] != CONTROL[engine['version']]:
        raise ValueError('The control engine is not the archive this test was checked on')
    print(engine['version'], engine['sha256'], '(control: must show the fault)' if control else '', flush=True)
    with tempfile.TemporaryDirectory(dir=ROOT / 'runtime', prefix='key-times-test-') as folder:
        check = Check(Path(folder))
        probe = check.programs / 'key_times.exe'
        subprocess.run([MINGW / 'x86_64-w64-mingw32-clang', '-O2', '-Wall', '-Wextra', '-Werror',
                        Path(__file__).with_suffix('.c'), '-luser32', '-o', probe], check=True)
        code, events = check.setup('install-runtime', '--archive', engine['archive'], '--sha256', engine['sha256'],
                                   '--version', engine['version'])
        if code or not events or events[-1].get('stage') != 'runtime_ready':
            raise RuntimeError('Could not install the test engine')
        env, path = check.environment(engine, {'RECALL_SCRATCH_INPUT_TEST': '1'})
        if (not env['WINEDLLOVERRIDES'].endswith(';winemac.drv=d') or
                not Path(env['WINEPREFIX']).resolve().is_relative_to(check.output) or
                not path.resolve().is_relative_to(check.output)):
            raise RuntimeError('Expected the headless test environment')
        try:
            code, events = check.setup('prepare')
            if code or not events or events[-1].get('stage') != 'environment_ready':
                raise RuntimeError('Could not prepare the test environment')
            r = subprocess.run([path / 'bin/wine', probe], env=env, cwd=folder, stdin=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL, stdout=subprocess.PIPE, text=True, timeout=150)
        finally:
            check.stop(engine)
    line = r.stdout.strip().splitlines()[-1] if r.stdout.strip() else ''
    print(' ', line or f'no result (exit {r.returncode})', flush=True)
    found = re.search(r'releases_stamped_before_their_repeat=(\d+)', line)
    if r.returncode or not found:
        return False
    early = int(found.group(1))
    return early > 0 if control else early == 0


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('archives', type=Path, nargs='+')
    args = parser.parse_args()
    results = [exercise(item) for item in args.archives]
    print('PASS' if all(results) else 'FAIL')
    sys.exit(0 if all(results) else 1)

#!/usr/bin/env python3
"""Quitting while the game uploads textures does not abort the process.

    python3 tests/engines/quit_uploading.py <archive> [<archive> ...] [--kills N]

A Metal encoder belongs to the autorelease pool of the thread that makes it. Wine ends the threads of a
process that is being terminated one by one, and a thread that ends drains its pool: if the graphics
layer's upload path had a blit encoder open on it, Metal aborted the process ("Command encoder released
without endEncoding") and macOS reported that Overwatch quit unexpectedly (December 18, 2026, once in
about forty stops of the game). patches/dxmt-encoder-hold.patch holds every encoder from its creation to
its endEncoding.

quit_uploading.c makes textures with initial data in a loop; this script starts it, kills it with the
engine's `wineserver -k` (what Recall's Quit does) after a random moment, and counts the runs in which
Metal's assertion appeared. fex-20261218.4 is the control: it must show the fault at least once, or the
test is not looking at it. Every other FEX engine must show none.

The same HEADLESS_WINE worker as run.py, one disposable prefix per engine. No Battle.net, game, visible
windows, pointer or real input. About four minutes per engine with the default 40 kills.
"""
import argparse
from pathlib import Path
import random
import subprocess
import sys
import tempfile
import time

from run import Check, MINGW, ROOT, engine_of

# The last engine that shipped the fault, by archive hash.
CONTROL = {'fex-20261218.4': '910c7e20a78c250b74cf14c27c2459c06467f2f2b2f6be00faf7d87b97d4cb11'}
ASSERTION = 'released without endEncoding'


def exercise(archive, kills):
    engine = engine_of(archive.resolve())
    if engine['kind'] != 'fex':
        raise ValueError('Give a FEX engine archive')
    control = engine['version'] in CONTROL
    if control and engine['sha256'] != CONTROL[engine['version']]:
        raise ValueError('The control engine is not the archive this test was checked on')
    print(engine['version'], engine['sha256'], '(control: must show the fault)' if control else '', flush=True)
    with tempfile.TemporaryDirectory(dir=ROOT / 'runtime', prefix='quit-uploading-test-') as folder:
        check = Check(Path(folder))
        probe = check.programs / 'quit_uploading.exe'
        subprocess.run([MINGW / 'x86_64-w64-mingw32-clang', '-O2', '-Wall', '-Wextra', '-Werror',
                        Path(__file__).with_suffix('.c'), '-ld3d11', '-o', probe], check=True)
        code, events = check.setup('install-runtime', '--archive', engine['archive'], '--sha256', engine['sha256'],
                                   '--version', engine['version'])
        if code or not events or events[-1].get('stage') != 'runtime_ready':
            raise RuntimeError('Could not install the test engine')
        env, path = check.environment(engine)
        if (not env['WINEDLLOVERRIDES'].endswith(';winemac.drv=d') or
                not Path(env['WINEPREFIX']).resolve().is_relative_to(check.output) or
                not path.resolve().is_relative_to(check.output)):
            raise RuntimeError('Expected the headless test environment')
        aborted = started = 0
        try:
            code, events = check.setup('prepare')
            if code or not events or events[-1].get('stage') != 'environment_ready':
                raise RuntimeError('Could not prepare the test environment')
            rng = random.Random(20261219)
            for n in range(kills):
                p = subprocess.Popen([path / 'bin/wine', probe], env=env, cwd=folder, stdin=subprocess.DEVNULL,
                                     stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
                line = p.stdout.readline().strip()
                if line != 'ready':
                    p.kill()
                    raise RuntimeError(f'The test program did not start: {line or p.stderr.read()[-300:]}')
                started += 1
                time.sleep(0.25 + rng.random() * 0.75)
                subprocess.run([path / 'bin/wineserver', '-k'], env=env, capture_output=True, timeout=60)
                try:
                    _, err = p.communicate(timeout=60)
                except subprocess.TimeoutExpired:
                    p.kill()
                    _, err = p.communicate()
                aborted += ASSERTION in err
                # the control has shown the fault: no need to make more crash reports
                if control and aborted:
                    break
                time.sleep(0.5)
        finally:
            check.stop(engine)
    print(f'  quits={started} aborted_by_metal={aborted}', flush=True)
    return aborted > 0 if control else (aborted == 0 and started == kills)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('archives', type=Path, nargs='+')
    parser.add_argument('--kills', type=int, default=40)
    args = parser.parse_args()
    results = [exercise(item, args.kills) for item in args.archives]
    print('PASS' if all(results) else 'FAIL')
    sys.exit(0 if all(results) else 1)

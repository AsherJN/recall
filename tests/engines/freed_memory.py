#!/usr/bin/env python3
"""Memory the Mac's allocator frees in a FEX engine's processes goes back to macOS.

    python3 tests/engines/freed_memory.py <archive> [<archive> ...]

Wine's processes in the FEX engine run with 4 KB pages (the cross-architecture support Windows
programs need) on a kernel that uses 16 KB ones. There, madvise(MADV_FREE_REUSABLE), the one call
the Mac's allocator uses to give freed memory back, answers success and releases nothing (macOS
26.7.3, December 18, 2026). Whatever the Mac side of the game had ever freed stayed charged to it:
about 300 MB in Overwatch, from loading its shaders at start. The engine's loader now links a small
library that maps fresh memory over what the allocator gives back (loader/reuse_mac.c in the Wine
patch), and Wine sets MallocLargeCache=0 so that the allocator gives it back at all.

The test runs the engine's own loader, which is what gets 4 KB pages, with freed_memory.c in the
place of Wine's ntdll.so: it allocates 300 MiB in blocks of one size from one or several threads,
frees every block, and reports what is still charged. fex-20261218.1 is the control: it must keep
nearly all of it, or the test is not looking at the fault. Every other FEX engine must keep next to
nothing, and its ntdll.so must set the allocator's variable.

No Wine session, prefix, window or input. A few seconds per engine.
"""
import argparse
import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile

ROOT = Path(__file__).resolve().parents[2]
NATIVE = 'lib/wine/aarch64-unix'
# The engine that shipped the fault, by archive hash.
CONTROL = {'fex-20261218.1': 'f8b7931bf25e4741615b0b630197f3f6b7d5bcb7d92aeaf6270f2b2442011f31'}
# (block size, threads, mixed sizes): small, page-sized, and large blocks; one thread and many.
CASES = [(256, 1, False), (4096, 1, False), (2000, 12, True), (40000, 12, True), (300000, 4, True)]
TOTAL = 300
KEPT_AT_MOST, CONTROL_KEEPS_AT_LEAST = 30, 200


def sha(path):
    digest = hashlib.sha256()
    with open(path, 'rb') as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b''):
            digest.update(chunk)
    return digest.hexdigest()


def exercise(archive):
    archive = archive.resolve()
    digest = sha(archive)
    with tarfile.open(archive) as tar:
        # An engine archive holds the engine's files at its top (bin, lib, runtime.json), with or without './'.
        names = tar.getnames()
        top = './' if './runtime.json' in names else ''
        manifest = json.load(tar.extractfile(top + 'runtime.json'))
        if manifest.get('engine') != 'fex':
            raise ValueError('Only the FEX engine runs Wine with 4 KB pages: give a FEX engine archive')
        version = manifest['version']
        control = version in CONTROL
        if control and digest != CONTROL[version]:
            raise ValueError('The control engine is not the archive this test was checked on')
        print(version, digest, '(control: must show the fault)' if control else '', flush=True)
        problems = []
        with tempfile.TemporaryDirectory(dir=ROOT / 'runtime', prefix='freed-memory-test-') as folder:
            folder = Path(folder)
            wanted = [m for m in tar.getmembers()
                      if m.name.startswith(f'{top}{NATIVE}/wine.app/') or m.name in (f'{top}{NATIVE}/libwinereuse.dylib', f'{top}{NATIVE}/ntdll.so')]
            tar.extractall(folder, members=wanted, filter='data')
            native = folder / NATIVE
            real = (native / 'ntdll.so').read_bytes()
            (native / 'ntdll.so').unlink()
            if not control and b'MallocLargeCache' not in real:
                problems.append("ntdll.so does not set MallocLargeCache: the allocator would keep what it frees")
            # The loader loads <its folder>/ntdll.so and calls its __wine_main.
            subprocess.run(['/usr/bin/clang', '-O1', '-Wall', '-Werror', '-dynamiclib', '-o', str(native / 'ntdll.so'),
                            str(Path(__file__).with_name('freed_memory.c'))], check=True)
            loader = native / 'wine.app/Contents/MacOS/wine'
            for block, threads, mixed in CASES:
                arguments = [str(loader), str(block), str(threads), str(TOTAL)] + (['m'] if mixed else [])
                # What Wine's own ntdll puts in the environment of every process it starts.
                env = {'PATH': '/usr/bin:/bin', 'MallocLargeCache': '0'}
                done = subprocess.run(arguments, env=env, capture_output=True, text=True, timeout=120)
                found = re.search(r'page (\d+) left (-?\d+) of (\d+)', done.stdout)
                if done.returncode or not found:
                    problems.append(f'{block} x{threads}: the loader did not run the test ({done.returncode}): {(done.stderr or done.stdout).strip()[:200]}')
                    continue
                page, left = int(found.group(1)), int(found.group(2))
                print(f'  blocks of {block}{"~" if mixed else ""} from {threads} thread(s): {left} MiB of {TOTAL} still charged (pages of {page})', flush=True)
                if page != 4096:
                    problems.append(f'{block} x{threads}: the loader ran with {page}-byte pages, not 4096')
                elif control and left < CONTROL_KEEPS_AT_LEAST:
                    problems.append(f'{block} x{threads}: the control kept only {left} MiB: the test is not looking at the fault')
                elif not control and left > KEPT_AT_MOST:
                    problems.append(f'{block} x{threads}: {left} MiB of {TOTAL} freed MiB still charged')
    for problem in problems:
        print('  FAILED:', problem, flush=True)
    return not problems


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('archive', nargs='+', type=Path)
    args = parser.parse_args()
    if shutil.which('clang', path='/usr/bin') is None:
        raise SystemExit('freed_memory.py needs /usr/bin/clang')
    results = [exercise(archive) for archive in args.archive]
    print('passed' if all(results) else 'FAILED')
    return 0 if all(results) else 1


if __name__ == '__main__':
    sys.exit(main())

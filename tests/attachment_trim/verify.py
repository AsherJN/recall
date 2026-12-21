#!/usr/bin/env python3
"""Check both pixel values and the targets that DXMT omits."""
import argparse
from collections import Counter
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[2]
TRACE = re.compile(r'DXMT trim \d+x\d+ targets=(\d+) omit=(0x[0-9a-f]+) binds=\d+ visibility=([01])')


def check_masks(args, mode, report, diagnostics, hits):
    repetitions, depth, draws = int(args[1]), args[2] == 'depth', int(args[3])
    expected = dict(mode='masks', ok=True, depth=int(depth), draws=draws, repetitions=repetitions,
                    checked_pixels=37 * 23 * 8 * 256 * repetitions)
    if report != expected:
        raise RuntimeError(f'Incomplete mask checks: {report}')
    allowed = {(8, mask, 0) for mask in range(1, 255 + int(depth))}
    sections = diagnostics.split('BEGIN MASK SWEEP ')[1:]
    if len(sections) != repetitions or set(hits) - allowed:
        raise RuntimeError(f'Unexpected mask sweep trace: {hits}')
    # Complementary masks write every color. No cached layout can omit a slot.
    if draws == 2 and any(TRACE.search(log) for log in sections[1::2]):
        raise RuntimeError('Trimmed a pass with complementary write masks')
    if mode and draws == 1 and allowed.difference(hits):
        return f'Missing {len(allowed.difference(hits))} eligible eight-slot reductions'
    if mode and draws == 2 and not hits:
        return 'No eligible two-draw mask reductions observed'
    return None


def check_layouts(order, mode, report, diagnostics):
    if report != dict(mode='layouts', ok=True, checked_pixels=89 * 53 * 6 * 128):
        raise RuntimeError(f'Incomplete layout checks: {report}')
    before, *sections = diagnostics.split('BEGIN LAYOUT ')
    if len(sections) != 128 or TRACE.search(before):
        raise RuntimeError('Incomplete layout trace')
    exact = set()
    for i, section in enumerate(sections):
        wide = order == 'wide' if i < 48 else bool(i % 2)
        hits = TRACE.findall(section)
        if section.splitlines()[0].strip() != str(i) or len(hits) > 1:
            raise RuntimeError(f'Unexpected layout trace at pass {i}')
        if not hits:
            continue
        count, bits, queries = hits[0]
        mask = int(bits, 16)
        if not mode or count != '5' or queries != '0' or mask not in (0x16, 0x1e) or (wide and mask & 8):
            raise RuntimeError(f'Unsafe layout at pass {i}: {hits}')
        # A safe subset can cover a pass while the exact layout compiles.
        if i >= 64 and mask == (0x16 if wide else 0x1e):
            exact.add(mask)
    if mode and exact != {0x16, 0x1e}:
        return f'Missing exact layouts after warmup ({order} first): {sorted(exact)}'
    return None


def check(wine, probe, cwd, mode, *args, retry=True):
    env = dict(os.environ, DXMT_BENCH='1', DXMT_CONFIG_FILE='dxmt.conf',
               DXMT_TRIM_TRACE='1', DXMT_CONFIG='')
    profile = '' if mode is None else f'd3d11.trimUnusedRenderTargets = {mode}\n'
    (cwd / 'dxmt.conf').write_text(profile)
    # Wine can leave a pipe open in a background process after the probe exits.
    with tempfile.TemporaryFile(dir=cwd) as log:
        result = subprocess.run([wine, probe, *args], env=env, cwd=cwd, text=True,
                                stdout=subprocess.PIPE, stderr=log, timeout=240)
        log.seek(0)
        diagnostics = log.read().decode(errors='replace')
    if result.returncode:
        raise RuntimeError(result.stdout + diagnostics[-3000:])
    if re.search(r'failed assertion|Metal API Validation Failed|Command buffer execution failed|GPU hang|GPU fault',
                 diagnostics, re.I):
        raise RuntimeError(diagnostics[-3000:])
    report = json.loads(result.stdout.splitlines()[-1])
    hits = Counter((int(n), int(mask, 16), int(vis)) for n, mask, vis in TRACE.findall(diagnostics))
    if hits and (not mode or args[0] == 'guards'):
        raise RuntimeError(f'Unexpected trimming in {args[0]}, mode {mode}: {hits}')
    if report.get('mode') != args[0] or not report.get('ok') or not report.get('checked_pixels'):
        raise RuntimeError(f'Incomplete pixel checks: {report}')
    if args[0] == 'default-dsv' and report.get('flags') != 0:
        raise RuntimeError(f'Unexpected default view flags: {report}')
    if args[0] == 'indirect' and report['checked_pixels'] != 127 * 71 * 6 * 48:
        raise RuntimeError(f'Incomplete indirect draw checks: {report}')
    if args[0] == 'deferred' and report['checked_pixels'] != 19 * 13 * 6 * 26:
        raise RuntimeError(f'Incomplete command list checks: {report}')
    if args[0] == 'shutdown' and (report.get('devices') != 24 or report['checked_pixels'] != 24 * 6 * 73 * 49):
        raise RuntimeError(f'Incomplete device release test: {report}')
    missing = None
    if args[0] == 'layouts':
        missing = check_layouts(args[1], mode, report, diagnostics)
    if args[0] == 'masks':
        missing = check_masks(args, mode, report, diagnostics, hits)
    if mode and args[0] == 'deferred' and not re.search(r'omit=0x30 binds=16384 ', diagnostics):
        missing = 'The multi-chunk command list never used a reduced pipeline'
    if mode and args[0] == 'indirect':
        # In eight of the 24 passes, a late draw writes all six slots.
        required = {(6, 0x35, 0), (6, 0x1f, 0)}
        if set(hits) - required or any(n > 16 for n in hits.values()):
            raise RuntimeError(f'Unexpected indirect draw reductions: {hits}')
        if required.difference(hits):
            missing = f'Missing indirect draw reductions: {sorted(required.difference(hits))}'
    if mode and args[0] == 'verify':
        # The original pipelines also produce correct pixels. Trace entries prove that the test exercised trimming.
        required = {(6, 0x30, 0), (6, 0x30, 1), (6, 0x36, 0), (2, 3, 0), (1, 1, 1)}
        if required.difference(hits):
            missing = f'Fast paths not observed: {sorted(required.difference(hits))}. Observed {hits}'
    if missing:
        # A short test can finish before the compiler produces a replacement.
        if not retry:
            raise RuntimeError(missing)
        if args[0] == 'indirect':
            print(missing, 'Repeating once with extra time between indirect passes.')
            args = ('indirect', 'paced')
        else:
            print(missing, 'Repeating once with warm caches.')
        return check(wine, probe, cwd, mode, *args, retry=False)
    print('default' if mode is None else mode, report, 'trimmed passes', sum(hits.values()))


def check_worker_release(wine, probe, cwd):
    worker = probe.with_name('worker-release.exe').resolve(strict=True)
    for enabled in (False, True):
        env = dict(os.environ, DXMT_CONFIG='', DXMT_CONFIG_FILE='dxmt.conf')
        (cwd / 'dxmt.conf').write_text(f'd3d11.trimUnusedRenderTargets = {enabled}\n')
        for case, args in [('control', ['control']), ('final', [])]:
            with tempfile.TemporaryFile(dir=cwd) as log:
                run = subprocess.run([wine, worker, *args], cwd=cwd, env=env, stdout=log, stderr=log, timeout=45)
                log.seek(0)
                result = log.read().decode(errors='replace')
            if (run.returncode or f'worker-release PASS mode={case} ' not in result or
                    re.search('failed assertion|Metal API Validation Failed|Command buffer execution failed|GPU hang|GPU fault',
                              result, re.I)):
                raise RuntimeError(result[-3000:])
            print(enabled, 'worker-release passed', case)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--wine', default='wine', help='Wine loader for the renderer under test')
    parser.add_argument('--probe', type=Path, default=ROOT / 'runtime/attachment-trim/trim-probe.exe')
    parser.add_argument('--worker-release', action='store_true', help='Test final release from a query callback')
    parser.add_argument('--all-masks', action='store_true', help='Also test all 256 writable subsets of eight slots')
    opts = parser.parse_args()
    wine = str(Path(opts.wine).resolve()) if '/' in opts.wine else opts.wine
    probe = opts.probe.resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix='dxmt-trim-') as tmp:
        check(wine, probe, Path(tmp), None, 'default-dsv')
        for enabled in (False, True):
            check(wine, probe, Path(tmp), enabled, 'guards')
            check(wine, probe, Path(tmp), enabled, 'deferred')
            check(wine, probe, Path(tmp), enabled, 'shutdown')
            check(wine, probe, Path(tmp), enabled, 'indirect')
            for order in ('wide', 'narrow'):
                check(wine, probe, Path(tmp), enabled, 'layouts', order)
        for enabled in (None, False, True):
            check(wine, probe, Path(tmp), enabled, 'verify', '257', '131', '12')
        if opts.worker_release:
            check_worker_release(wine, probe, Path(tmp))
        if opts.all_masks:
            for enabled in (False, True):
                for layout in ('depth', 'no-depth'):
                    for draws, sweeps in [('1', '24'), ('2', '8')]:
                        check(wine, probe, Path(tmp), enabled, 'masks', sweeps if enabled else '2', layout, draws)

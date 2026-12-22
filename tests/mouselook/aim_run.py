#!/usr/bin/env python3
"""Aim delivery on an engine: a game must get the mouse while it aims, as it moves.

tests/mouselook/run.py checks that mouselook engages and that re-centring is fast. It never moves
anything, so it cannot see whether motion reaches the game. This does: tests/mouselook/aim_probe.c
aims like a shooter (cursor hidden, confined, re-centred every frame, raw input) on the given engine
while aim_post.swift posts pointer motion, then one click, then more motion. The probe reports what
has arrived every 100 ms.

It fails when motion does not arrive while the pointer moves, or arrives in one piece at the click:
Wine 12 keeps plain motion back until an input says to send it (win32u accum_mouse_motion), and the
FEX engine's driver once delivered a game's aim without saying so (December 14, 2026: the camera
stood still, then jumped at the next click).

Pointer events stand in for the mouse here, which is what a trackpad gives a game. With --stats the
driver's input statistics run too (WINEMAC_INPUT_STATS, Recall's mouse logging), which the same
engine once crashed on at the first pointer event over a window.

Takes the foreground and the pointer for about ten seconds: ask the owner before each run.
Uses a scratch Windows environment under runtime/mouselook/aim, never the Overwatch one.
"""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
WORK = ROOT / 'runtime/mouselook/aim'
MINGW = ROOT / 'runtime/toolchains/llvm-mingw-20251216-ucrt-macos-universal/bin/x86_64-w64-mingw32-clang'
CONTRACT = json.loads((ROOT / 'docs/candidate-parity-contract.json').read_text())
EXE = WORK / 'aim_probe.exe'
POST = WORK / 'aim_post'
# The probe's window, in the Windows coordinates it asks for (a new environment has no Retina mode,
# so they are also the Mac's points).
WINDOW = (200, 150, 900, 600)


def newer(target, source):
    return target.exists() and target.stat().st_mtime >= source.stat().st_mtime


def build():
    WORK.mkdir(parents=True, exist_ok=True)
    if not newer(EXE, HERE / 'aim_probe.c'):
        subprocess.run([str(MINGW), '-O2', '-Wall', '-o', str(EXE), str(HERE / 'aim_probe.c'), '-luser32', '-lgdi32'], check=True)
    if not newer(POST, HERE / 'aim_post.swift'):
        subprocess.run(['swiftc', '-O', '-o', str(POST), str(HERE / 'aim_post.swift')], check=True)


def environment(engine, kind, root, extra=None, display=True):
    env = dict(CONTRACT['environment'], PATH='/usr/bin:/bin:/usr/sbin:/sbin', HOME=str(root / 'home'), TMPDIR=str(root / 'tmp'),
               WINEPREFIX=str(root / 'environment'), WINEARCH='win64', WINESERVER=str(engine / 'bin/wineserver'),
               WINELOADER=str(engine / 'bin/wine'), WINEDEBUG='-all', USER='player')
    if kind == 'fex':
        for name in ('WINEESYNC', 'ROSETTA_ADVERTISE_AVX', 'CX_ACTIVE_GRAPHICS_BACKEND', 'CX_GRAPHICS_BACKEND'):
            env.pop(name, None)
        env.update(USER='crossover', FEX_HARDWARE_TSO_STAY_ON='1', FEX_DISKCACHE='1')
    else:
        env['CX_APPLEGPTK_LIBD3DSHARED_PATH'] = str(engine / 'lib/external/libd3dshared.dylib')
    env.update(extra or {})
    if not display:
        env['WINEDLLOVERRIDES'] = 'winemac.drv=d;mscoree=d;mshtml=d'
    return env


def prepare(engine, kind, root):
    """A Windows environment of this engine's own, made without a window."""
    for name in ('home', 'tmp'):
        (root / name).mkdir(parents=True, exist_ok=True)
    if (root / 'environment/system.reg').exists():
        return
    env = environment(engine, kind, root, display=False)
    subprocess.run([str(engine / 'bin/wine'), 'wineboot', '-i'], env=env, capture_output=True, timeout=600, stdin=subprocess.DEVNULL)
    subprocess.run([str(engine / 'bin/wineserver'), '-w'], env=env, capture_output=True, timeout=300)
    if not (root / 'environment/system.reg').exists():
        sys.exit('the Windows environment was not created')


def post(*args):
    r = subprocess.run([str(POST), *map(str, args)], capture_output=True, text=True, timeout=30)
    return r.stdout.strip()


def pointer():
    x, y = post('where').split()
    return int(x), int(y)


def over_window(point):
    left, top, width, height = WINDOW
    return left + 20 <= point[0] <= left + width - 20 and top + 20 <= point[1] <= top + height - 20


def run(engine, kind, root, seconds, stats, shot):
    samples, lines = [], []
    with tempfile.TemporaryDirectory() as tmp:
        extra = {'WINEMAC_MOUSELOOK': EXE.name}
        if stats:
            extra['WINEMAC_INPUT_STATS'] = os.path.join(tmp, 'input')
        env = environment(engine, kind, root, extra)
        before = pointer()
        process = subprocess.Popen([str(engine / 'bin/wine'), str(EXE), str(seconds)], env=env, stdout=subprocess.PIPE,
                                   stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL, text=True)

        def read():
            for line in process.stdout:
                if line.startswith('{'):
                    samples.append((time.monotonic(), json.loads(line)))

        reader = threading.Thread(target=read, daemon=True)
        reader.start()
        deadline = time.monotonic() + 90
        while not samples and process.poll() is None and time.monotonic() < deadline:
            time.sleep(0.02)
        events = {}
        if samples:
            start = samples[0][0]

            def at(offset):
                time.sleep(max(0, start + offset - time.monotonic()))

            at(1.5)
            events['move_x_from'] = time.monotonic() - start
            post('move', 200, 4, 0, 5000)
            events['move_x_to'] = time.monotonic() - start
            at(3.5)
            where = pointer()
            events['pointer_while_aiming'] = where
            if shot:
                subprocess.run(['screencapture', '-x', '-C', f'-R{where[0] - 80},{where[1] - 80},160,160', str(shot)],
                               capture_output=True, timeout=20)
            at(4.5)
            if over_window(pointer()):
                events['click'] = time.monotonic() - start
                post('click')
            else:
                events['click_skipped'] = 'the pointer was not over the probe window'
            at(6.0)
            events['move_y_from'] = time.monotonic() - start
            post('move', 100, 0, 3, 5000)
            events['move_y_to'] = time.monotonic() - start
        try:
            process.wait(timeout=seconds + 30)
        except subprocess.TimeoutExpired:
            process.kill()
        reader.join(timeout=5)
        subprocess.run([str(engine / 'bin/wineserver'), '-k'], env=env, capture_output=True, timeout=60)
        post('warp', *before)
        for path in Path(tmp).glob('input-*.jsonl'):
            lines += [json.loads(line) for line in path.read_text().splitlines() if line.startswith('{')]
    start = samples[0][0] if samples else 0
    timeline = [dict(sample, host_s=round(when - start, 3)) for when, sample in samples]
    return {'exit_status': process.returncode, 'events': events, 'timeline': timeline,
            'driver': [line for line in lines if line.get('exe', '').lower() == EXE.name]}


def value_at(timeline, key, when):
    """The latest sample's value at or before `when` seconds."""
    value = 0
    for sample in timeline:
        if 't_ms' in sample and sample['host_s'] <= when:
            value = sample[key]
    return value


def judge(result, stats):
    timeline, events, failures = result['timeline'], result['events'], []
    done = next((sample for sample in timeline if sample.get('done')), None)
    if not done:
        return [f'the probe did not finish (exit status {result["exit_status"]})'], {}
    if not all(sample['foreground'] for sample in timeline if 't_ms' in sample):
        failures.append('the probe window was not in front for the whole run; rerun without touching the Mac')
    during = [value_at(timeline, 'raw_x', events['move_x_from'] + step * 0.2) for step in range(1, 6)]
    before_click = value_at(timeline, 'raw_x', events.get('click', events['move_y_from']) - 0.15)
    numbers = {'raw_x_while_moving': during, 'raw_x_before_the_click': before_click, 'raw_x_at_the_end': done['raw_x'],
               'raw_y_at_the_end': done['raw_y'], 'raw_reports': done['raw_reports'], 'moves': done['moves'], 'presses': done['presses'],
               'cursor_showing_to_windows': any(sample.get('cursor_showing') for sample in timeline if 't_ms' in sample)}
    if done['raw_x'] <= 0:
        failures.append('no sideways motion reached the probe at all')
    elif before_click < done['raw_x']:
        failures.append(f'motion was kept back: {before_click} of {done["raw_x"]} counts had arrived before the click, the rest with it')
    elif len({value for value in during if value > 0}) < 3:
        failures.append(f'motion did not arrive as it was made (counts each 0.2 s while moving: {during})')
    if 'click' in events and done['presses'] != 1:
        failures.append(f'the click arrived {done["presses"]} times')
    if done['raw_y'] <= 0:
        failures.append('no motion reached the probe after the click')
    if stats:
        driver = result['driver']
        modes = sorted({line['mode'] for line in driver})
        numbers['driver_modes'] = modes
        numbers['driver_hidden'] = sorted({str(line.get('hidden')) for line in driver if line['mode'] != 'legacy'})
        numbers['driver_transparent'] = sorted({str(line.get('transparent')) for line in driver if line['mode'] != 'legacy'})
        numbers['mouselook_posted'] = sum(line.get('mouselook_posted', 0) for line in driver)
        if not driver:
            failures.append('the driver wrote no input statistics')
        elif not set(modes) & {'mouselook', 'raw'}:
            failures.append(f'mouselook did not engage (modes seen: {modes})')
    return failures, numbers


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--engine', type=Path, required=True, help='an unpacked engine folder (the one holding runtime.json)')
    parser.add_argument('--seconds', type=int, default=8)
    parser.add_argument('--stats', action='store_true', help="also run the driver's input statistics (Recall's mouse logging)")
    parser.add_argument('--shot', type=Path, help='save a small picture around the pointer while the probe aims (with the pointer drawn)')
    parser.add_argument('--output', type=Path, help='write the full result as JSON')
    parser.add_argument('--prepare-only', action='store_true', help='build the probe and the Windows environment, then stop (no window)')
    args = parser.parse_args()
    engine = args.engine.resolve()
    manifest = json.loads((engine / 'runtime.json').read_text())
    kind = manifest.get('engine', 'rosetta')
    root = WORK / manifest['version']
    build()
    prepare(engine, kind, root)
    if args.prepare_only:
        print(f'ready: {engine.name} ({kind}), environment {root}')
        return
    result = run(engine, kind, root, args.seconds, args.stats, args.shot)
    failures, numbers = judge(result, args.stats)
    result.update(engine=engine.name, version=manifest['version'], kind=kind, failures=failures, numbers=numbers)
    if args.output:
        args.output.write_text(json.dumps(result, indent=2) + '\n')
    print(f'{engine.name} ({kind}){", statistics on" if args.stats else ""}')
    for key, value in numbers.items():
        print(f'  {key}: {value}')
    print('\n'.join('FAIL: ' + failure for failure in failures) if failures else 'PASS')
    sys.exit(1 if failures else 0)


if __name__ == '__main__':
    main()

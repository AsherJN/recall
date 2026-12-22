#!/usr/bin/env python3
"""Compile pinned driver methods with stand-ins for the OS and Windows endpoints.

Read only from the local source checkouts. This creates no app, Mac event,
visible window, HID device or Wine prefix. No game or network is involved.

Each Preview driver is compiled twice: as its engine shipped before the keyboard
changes (the control: fex-20261214.1, phase2-20261213.2), and as the revision
that carries them (fex-20261215.1, phase2-20261215.1), taken from the source
tree as it is, with no patch applied on top. The control must still show each
fault and the integrated revision none. The integrated revisions are also held
against the control plus the two supplemental patches: the same bytes, so the
fixes went in once and whole. The 1.6.7 driver stays a historical comparison:
it has no integrated revision, so its second build is the control plus
patches/wine-key-release.patch.
"""
import argparse
import os
from pathlib import Path
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[2]
FEX = 'f44c86febb1aa500b0f893f9fdcffaf5410b6ebc'
PREVIEW = '96727f1aadbd502f74e969c9e9d4e11a4df71be4'
BASELINE = '6a8f63b4f15e014d335183396ad5fa2132ff62dc'
# The revisions with both fixes and the key counters, by the control each replaces. The
# commit before each holds the two fixes alone.
INTEGRATED = {FEX: 'a233e35a0902e4af890e8d45dbfcf46e8d056a32', PREVIEW: '3a2b9d32d97ca074d57c9434190f2edc68782426'}
DRIVER = 'dlls/winemac.drv/'
FIXES = ('patches/wine-key-release.patch', 'patches/wine-hid-key-order.patch')


def extract(source, signature):
    start = source.index(signature)
    depth = 1
    end = source.index('{', start) + 1
    while depth:
        depth += (source[end] == '{') - (source[end] == '}')
        end += 1
    return source[start:end]


def show(checkout, revision, name):
    return subprocess.check_output(['git', '-C', checkout, 'show', revision + ':' + DRIVER + name])


def changed(checkout, before, after):
    names = subprocess.check_output(['git', '-C', checkout, 'diff', '--name-only', before, after], text=True).split()
    return sorted(name.removeprefix(DRIVER) for name in names)


def fixes_went_in_once(checkout, revision):
    """The integrated revision's parent is the control plus the two supplemental patches, byte
    for byte, and the commit on top adds only the key counters."""
    integrated = INTEGRATED[revision]
    if changed(checkout, revision, integrated + '~1') != ['cocoa_app.m', 'cocoa_window.m']:
        raise ValueError('The fixes touch other files than the two the supplemental patches change')
    if changed(checkout, integrated + '~1', integrated) != ['cocoa_app.m', 'cocoa_window.m', 'keyboard.c', 'macdrv_cocoa.h']:
        raise ValueError('The commit with the key counters touches other files')
    with tempfile.TemporaryDirectory() as tmp:
        drv = Path(tmp) / DRIVER
        drv.mkdir(parents=True)
        for name in ('cocoa_app.m', 'cocoa_window.m'):
            (drv / name).write_bytes(show(checkout, revision, name))
        for patch in FIXES:
            subprocess.run(['git', 'apply', ROOT / patch], cwd=tmp, check=True)
        for name in ('cocoa_app.m', 'cocoa_window.m'):
            if (drv / name).read_bytes() != show(checkout, integrated + '~1', name):
                raise ValueError(f'{name} at {integrated}~1 is not the control plus the two supplemental patches')
        # Applied once: a second application has nothing left to change.
        for patch in FIXES:
            if not subprocess.run(['git', 'apply', '--check', ROOT / patch], cwd=tmp, capture_output=True).returncode:
                raise ValueError(f'{patch} applies a second time')


def fixture(checkout, revision, tmp, corrected):
    drv = Path(tmp) / 'dlls/winemac.drv'
    drv.mkdir(parents=True, exist_ok=True)
    integrated = corrected and revision in INTEGRATED
    for name in ('cocoa_window.m', 'cocoa_app.m', 'keyboard.c', 'cocoa_event.m'):
        (drv / name).write_bytes(show(checkout, INTEGRATED[revision] if integrated else revision, name))
    if corrected and not integrated:
        subprocess.run(['git', 'apply', ROOT / 'patches/wine-key-release.patch'], cwd=tmp, check=True)
    contents = (drv / 'cocoa_window.m').read_text()

    def methods(filename, *names):
        source = (drv / filename).read_text()
        return '\n'.join(extract(source, name) for name in names)

    assembly = Path(__file__).with_suffix('.m.in').read_text()
    assembly = assembly.replace('/* APPLICATION */', methods('cocoa_app.m', '- (BOOL) isKeyPressed:', '- (void) noteKey:',
                                                           '- (void) releasePressedKeys', '- (WineWindow*) mouselookTarget',
                                                           '- (BOOL) handleEvent:'))
    assembly = assembly.replace('/* QUEUE */', methods('cocoa_event.m', '- (void) signalEventAvailable',
                                                     '- (void) postEventObject:', '- (void) postEvent:',
                                                     '- (MacDrvEvent*) getEventMatchingMask:'))
    assembly = assembly.replace('/* WINDOW */', methods('cocoa_window.m', 'static inline void fix_device_modifiers_by_generic(',
                                                      'static inline void fix_generic_modifiers_by_device(',
                                                      'static inline NSUInteger adjusted_modifiers_for_settings(',
                                                      '- (void) postKey:', '- (void) postKeyEvent:', '- (void) keyDown:',
                                                      '- (void) flagsChanged:'))
    # The integrated drivers hand win32u's status back, to count a refused key.
    sender = 'static int macdrv_send_keyboard_input(' if integrated else 'static void macdrv_send_keyboard_input('
    assembly = assembly.replace('/* INPUT */', methods('keyboard.c', sender, 'void macdrv_key_event('))
    if revision != BASELINE:
        begin = contents.index('/* hid-key matching: begin')
        end = contents.index('/* hid-key matching: end', begin)
        matching = contents[begin:end]
        if corrected:
            a = contents.index('static os_unfair_lock hid_key_post_lock')
            matching += contents[a:contents.index('static void hid_key_value(', a)]
        assembly = assembly.replace('/* MATCHING */', matching)
        assembly = assembly.replace('/* CALLBACK */', extract(contents, 'static void hid_key_value('))
    return assembly


def exercise(checkout, revision, replay=False):
    """Compile both versions. Optionally return paired synthetic streams for Wine."""
    streams = []
    with tempfile.TemporaryDirectory() as tmp:
        src = Path(tmp) / 'route.m'
        out = Path(tmp) / 'route'
        for corrected in (False, True):
            src.write_text(fixture(checkout, revision, tmp, corrected))
            defines = [f'-DFEX={int(revision == FEX)}', f'-DDIRECT={int(revision != BASELINE)}',
                       f'-DCORRECTED={int(corrected)}', f'-DINTEGRATED={int(corrected and revision in INTEGRATED)}']
            subprocess.run(['/usr/bin/clang', '-Wall', '-Werror', '-fblocks', '-framework', 'Foundation',
                            '-framework', 'CoreGraphics', '-arch', 'arm64' if revision == FEX else 'x86_64',
                            *defines, src, '-o', out], check=True)
            if not replay:
                subprocess.run([out], check=True, timeout=30)
                continue
            result = subprocess.run([out], check=True, timeout=30, text=True, stdout=subprocess.PIPE,
                                    env=dict(os.environ, RECALL_SYNTHETIC_REPLAY='1'))
            streams.append(dict(line.split()[1:] for line in result.stdout.splitlines() if line.startswith('case ')))
    if replay:
        original, corrected = streams
        if original.keys() != corrected.keys() or len(original) != (2 if revision == BASELINE else 9):
            raise ValueError('Missing synthetic test cases')
        return {name: (before, corrected[name]) for name, before in original.items() if before != corrected[name]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--fex-source', type=Path, default=ROOT / 'runtime/rosetta-free/int/wine-source')
    parser.add_argument('--rosetta-source', type=Path, default=ROOT / 'runtime/source/wine-winemac')
    args = parser.parse_args()
    for name, checkout, revision in [('FEX', args.fex_source, FEX), ('Preview Rosetta', args.rosetta_source, PREVIEW),
                                     ('1.6.7', args.rosetta_source, BASELINE)]:
        print(name, revision, 'and', INTEGRATED.get(revision, 'the control plus patches/wine-key-release.patch'), flush=True)
        if revision in INTEGRATED:
            fixes_went_in_once(checkout, revision)
            print('PASS the integrated revision is the control plus both fixes, once, and the key counters', flush=True)
        exercise(checkout, revision)


if __name__ == '__main__':
    main()

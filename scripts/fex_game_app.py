#!/usr/bin/env python3
"""The game app that lets macOS turn Game Mode on for Overwatch, for the FEX engine (REC-146; Recall 2.0 Preview).

Today's Recall (scripts/game_mode_app.py, 1.1 and later) carries lib/wine/game-mode/Overwatch.app:
a copy of Wine's loader whose Info.plist declares a game. ntdll starts the programs listed in
WINE_GAME_MODE from it (the engine's dlls/ntdll/unix/loader.c, game_mode_exec).

On the new engine the loader already lives in a bundle, lib/wine/aarch64-unix/wine.app, signed with
Apple's cross-architecture entitlement and the "Recall Engine" provisioning profile (4K pages and
per-thread x86 memory ordering for FEX). The game app is made from that bundle:
- Info.plist: wine.app's, plus the same game keys as today's game app (identifier
  org.overwatch2mac.overwatch, so Recall's Discord status and the player's microphone permission
  carry over), and the loader's minimum macOS;
- Contents/MacOS/wine: the loader with today's game app's LC_UUID (macOS keys Local Network privacy by
  the main executable's UUID: a new one would ask players again; one shared with wine.app would tie
  Battle.net's processes to the game's choice). Today's has been 5DDC66FA-... since 1.1 (it is made from
  the x86-64 loader's UUID, which derive_runtime.py never changed);
- Contents/embedded.provisionprofile and PkgInfo: wine.app's;
- signed like wine.app: same identity, same entitlements, the hardened runtime only if wine.app has
  it. Tested 2026-12-11: a bundle with another identifier but the engine's entitlements and profile
  gets 4K pages and x86 memory ordering (scratch gamemode-probe).

  fex_game_app.py ENGINE [--identity ID]   (scripts/assemble_fex_runtime.py calls make)
"""
import argparse
import plistlib
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import uuid

LOADER_APP = 'lib/wine/aarch64-unix/wine.app'
LOADER = LOADER_APP + '/Contents/MacOS/wine'
BUNDLE = 'lib/wine/game-mode/Overwatch.app'
EXECUTABLE = BUNDLE + '/Contents/MacOS/wine'
IDENTIFIER = 'org.overwatch2mac.overwatch'
IDENTITY = 'Developer ID Application: Joshua Nelson (NC3HTYU4R5)'
GAME_KEYS = {  # as in today's scripts/game_mode_app.py
    'CFBundleIdentifier': IDENTIFIER,
    'CFBundleName': 'Overwatch',
    'CFBundleExecutable': 'wine',
    'LSApplicationCategoryType': 'public.app-category.action-games',
    'LSSupportsGameMode': True,
    'GCSupportsGameMode': True,
    'NSLocalNetworkUsageDescription': "Overwatch looks up your Mac's address on your local network when it starts.",
    'NSMicrophoneUsageDescription': 'Overwatch uses the microphone for voice chat.',
}
FILES = sorted(BUNDLE + '/Contents/' + f for f in
               ('Info.plist', 'PkgInfo', 'embedded.provisionprofile', 'MacOS/wine', '_CodeSignature/CodeResources'))
LC_UUID, LC_BUILD_VERSION = 0x1b, 0x32
TODAY_UUID = uuid.UUID('5DDC66FA-4C77-56E7-ACDF-6E4632BF6335')  # today's game app (phase2-20261119.2, 20261122.1)


def run(*args, **kwargs):
    return subprocess.run([str(a) for a in args], check=True, **kwargs)


def load_commands(data):
    if data[:4] != b'\xcf\xfa\xed\xfe':
        raise ValueError('Not a 64-bit little-endian Mach-O file')
    offset = 32
    for _ in range(int.from_bytes(data[16:20], 'little')):
        cmd, size = (int.from_bytes(data[offset + i:offset + i + 4], 'little') for i in (0, 4))
        yield cmd, offset, size
        offset += size


def uuid_offset(data):
    for cmd, offset, _ in load_commands(data):
        if cmd == LC_UUID:
            return offset + 8
    raise ValueError('No LC_UUID')


def minimum_macos(data):
    for cmd, offset, _ in load_commands(data):
        if cmd == LC_BUILD_VERSION:
            minos = int.from_bytes(data[offset + 12:offset + 16], 'little')
            major, minor = minos >> 16, (minos >> 8) & 0xff
            return f'{major}.{minor}'
    raise ValueError('No LC_BUILD_VERSION')


def entitlements_of(path):
    xml = subprocess.run(['codesign', '-d', '--xml', '--entitlements', '-', str(path)], capture_output=True).stdout
    return plistlib.loads(xml) if xml.strip() else None


def has_runtime(path):
    info = subprocess.run(['codesign', '-dvv', str(path)], capture_output=True, text=True).stderr
    return bool(re.search(r'^CodeDirectory .*flags=0x[0-9a-f]+\([^)]*\bruntime\b', info, re.M))


def unsigned(path, folder):
    copy = Path(folder) / ('unsigned-' + str(abs(hash(str(path)))))
    shutil.copy2(path, copy)
    run('codesign', '--remove-signature', copy)
    return copy.read_bytes()


def make(engine, identity=IDENTITY, timestamp=None):
    """TIMESTAMP is codesign's --timestamp value (None: its default; 'none' for a build that is never notarized)."""
    engine = Path(engine)
    loader_app, bundle = engine / LOADER_APP, engine / BUNDLE
    if bundle.exists():
        raise ValueError(f'{BUNDLE} already exists')
    run('codesign', '--verify', '--strict', loader_app)
    data = (engine / LOADER).read_bytes()
    info = plistlib.loads((loader_app / 'Contents/Info.plist').read_bytes())
    info.update(GAME_KEYS, LSMinimumSystemVersion=minimum_macos(data))
    (bundle / 'Contents/MacOS').mkdir(parents=True)
    (bundle / 'Contents/Info.plist').write_bytes(plistlib.dumps(info))
    for name in ('PkgInfo', 'embedded.provisionprofile'):
        shutil.copy2(loader_app / 'Contents' / name, bundle / 'Contents' / name)
    with tempfile.TemporaryDirectory() as folder:
        plain = bytearray(unsigned(engine / LOADER, folder))
    at = uuid_offset(plain)
    plain[at:at + 16] = TODAY_UUID.bytes
    target = engine / EXECUTABLE
    target.write_bytes(bytes(plain))
    target.chmod((engine / LOADER).stat().st_mode & 0o777)
    with tempfile.TemporaryDirectory() as folder:
        args = ['codesign', '--force', '--sign', identity]
        if timestamp is not None:
            args.append('--timestamp' if timestamp == '' else '--timestamp=' + timestamp)
        if has_runtime(loader_app):
            args += ['--options', 'runtime']
        entitlements = entitlements_of(loader_app)
        if entitlements is not None:
            plist = Path(folder) / 'entitlements.plist'
            plist.write_bytes(plistlib.dumps(entitlements))
            args += ['--entitlements', plist]
        run(*args, bundle, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    # Wine starts the game through this link: Discord knows Overwatch only as overwatch.exe, Game Mode needs the .app.
    bundle.with_suffix('.exe').symlink_to(bundle.name)
    check(engine)
    added = sorted(str(p.relative_to(engine)) for p in bundle.rglob('*') if p.is_file())
    if added != FILES:
        raise ValueError('Unexpected game app files: ' + ', '.join(added))
    return added


def check(engine):
    """Sealed and signed like wine.app; the executable is the loader apart from LC_UUID."""
    engine = Path(engine)
    loader_app, bundle = engine / LOADER_APP, engine / BUNDLE
    run('codesign', '--verify', '--strict', '--deep', bundle)
    if not bundle.with_suffix('.exe').samefile(bundle):
        raise ValueError('Overwatch.exe is not a link to the game app')
    info = subprocess.run(['codesign', '-dvv', str(bundle)], capture_output=True, text=True).stderr
    if not re.search(r'^Identifier=' + re.escape(IDENTIFIER) + '$', info, re.M):
        raise ValueError('The game app is not signed with its identifier')
    if not re.search(r'^Info\.plist entries=\d+', info, re.M):
        raise ValueError("The game app's signature does not cover its Info.plist")
    if has_runtime(bundle) != has_runtime(loader_app):
        raise ValueError('The game app and wine.app differ in the hardened runtime')
    if entitlements_of(bundle) != entitlements_of(loader_app):
        raise ValueError('The game app is entitled differently from wine.app')
    if (bundle / 'Contents/embedded.provisionprofile').read_bytes() != (loader_app / 'Contents/embedded.provisionprofile').read_bytes():
        raise ValueError("The game app's provisioning profile differs from wine.app's")
    with tempfile.TemporaryDirectory() as folder:
        a, b = unsigned(engine / LOADER, folder), unsigned(engine / EXECUTABLE, folder)
    at = uuid_offset(a)
    if len(a) != len(b) or a[:at] != b[:at] or a[at + 16:] != b[at + 16:] or b[at:at + 16] != TODAY_UUID.bytes:
        raise ValueError("The game app's executable differs from the loader beyond its UUID, or has another UUID")
    if plistlib.loads((bundle / 'Contents/Info.plist').read_bytes()).get('CFBundleIdentifier') != IDENTIFIER:
        raise ValueError("The game app's Info.plist names another bundle")


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('engine', type=Path)
    parser.add_argument('--identity', default=IDENTITY)
    parser.add_argument('--check', action='store_true', help='only check an existing game app')
    args = parser.parse_args()
    if args.check:
        check(args.engine)
        print('game app OK')
    else:
        print('\n'.join(make(args.engine, args.identity)))

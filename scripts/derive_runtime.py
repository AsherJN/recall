#!/usr/bin/env python3
"""Derive a runtime version from an assembled one by replacing only its window driver.

Developer tool. assemble_portable_runtime.py assembles from the Phase 2 install
tree, which is not kept, and recreating it means a full Wine build. When only
winemac.so changes, this gives the same result:
- an APFS clone of the base artifact with the new driver, signed the way the
  assembler signs native components;
- a manifest that records the replacement;
- a new archive and proof beside the base archive.

The driver must come from scripts/build_mouselook_driver.py, which builds it
with the Phase 2 toolchain and packages it as the assembler does (its --base
mode reproduces the shipped driver byte for byte). Every other file stays
byte-identical to the base, which this script verifies.

--components DXMT_WORKSPACE (v1.0) replaces the Wine server, ntdll, win32u and window driver
built by scripts/build_wine_native.py, the DXMT build of scripts/build_portable_dxmt.py
in that workspace and config/dxmt.conf (the contract's renderer profile), after checking
each build against its manifest, patch and base file; native files are signed as the
assembler signs them.

--native winemac (1.0 and later) replaces only the named build_wine_native.py
components in a runtime that already ships earlier builds of the same experiments,
after checking that each was built against the file the derivation chain started from.

--repackage copies the base under a new version without replacing anything.
Archives hold only runtime.json and the files it lists, so a folder that
Finder or anything else added files to still packages exactly the manifest.

--native ntdll --game-mode (1.1 and later) also adds the game app that lets macOS turn
Game Mode on for Overwatch (scripts/game_mode_app.py), made from the base's loader.

--minimum-macos 15.0 (1.1 and later) lowers the minimum macOS stamped in every
Mach-O file that requires a newer one, re-signs it with its original identifier and
entitlements, and checks that, unsigned, it differs from the base only in that
field. The other modes stamp the files they replace with the base's minimum.

--relicense (1.1) replaces the project's MIT license in licenses/ with the Apache 2.0
license and NOTICE from this tree; text files only, so it needs no signing identity.

--controllers (1.2) replaces the controller bus with build_wine_native.py's winebus,
built with SDL2, and adds that SDL2 library (build_portable_dependencies.py --only sdl2,
packaged and signed as the assembler packages a dependency) and its license.

--microphone (1.3) re-signs the Wine loader and server with the microphone entitlement
and makes the game app again from that loader; unsigned, every file stays byte-identical.

--metalfx DXMT_WORKSPACE (1.3) replaces the base's DXMT with the build_portable_dxmt.py build
in that workspace (MetalFX upscaling: dxmt-metalfx-upscaling.patch), replaces Wine's d3d12.dll
with DXMT's stand-in and adds DXMT's signed DLSS stand-in (nvngx.dll), its NVAPI stand-in
(nvapi64.dll) and NVAPI's MIT license. Launches disable all three unless upscaling is on.

--shader-pack DXMT_WORKSPACE (1.4) replaces the base's winemetal.so with the build_portable_dxmt.py
build in that workspace (dxmt-shader-pack.patch: the shader pack holds every learned pipeline).

--gpu-errors DXMT_WORKSPACE (1.6.3) replaces the base's five DXMT files and its d3d12.dll stand-in with
the build_portable_dxmt.py build in that workspace (dxmt-gpu-errors.patch: GPU hangs are sorted and
recorded, MetalFX recovers after one, and a game whose GPU access macOS revoked is ended).
The patch changes only the pipeline cache, which only winemetal.so contains, so DXMT's other files
stay as the base ships them.

--stream-output DXMT_WORKSPACE (1.6.4) replaces the base's d3d11.dll and winemetal.so with the
build_portable_dxmt.py build in that workspace (dxmt-stream-output.patch: stream output through a
point pass-through geometry shader, which Overwatch's particle effects use, is no longer dropped).

--attachment-trim DXMT_WORKSPACE updates d3d11.dll and winemetal.so. Trimming is optional.
The fixes for default depth/stencil views and queue shutdown apply with trimming on or off.

--native winebus and the ten XInput DLLs (1.7, PR #89): winebus from
wine-winebus-xinput-any-pad.patch follows the SDL2 build of unmodified sources that --controllers
put in and keeps the SDL2 library the runtime ships; the XInput DLLs (xinput1_1, xinput1_2,
xinput1_3, xinput1_4, xinputuap and each with -32), all from one build of
wine-xinput-hotplug-check.patch, replace the base's own files and must be named together.

--audio (1.6) replaces Wine's mmdevapi.dll and Mac sound driver (winecoreaudio.so) with their
build_wine_native.py builds (wine-audio-devices.patch): audio devices connected or removed while a
program runs, and changes of the Mac's default devices, reach it as on Windows. Later builds of
the same patch replace them with --native mmdevapi,winecoreaudio.

--media (1.6.4) lets programs save MP4 files through Media Foundation (Overwatch's highlights,
REC-53): build_wine_native.py media's five files, all from wine-media-foundation.patch, go in.
mfreadwrite.dll (the sink writer: encoders inserted, samples encoded, Finalize), mfh264enc.dll (the
RGB input the macOS encoder takes, registered) and share/wine/wine.inf (registers winemacmf.dll)
replace the base's; winemacmf.dll and its Unix library winemacmf.so (H.264 on VideoToolbox, AAC on
AudioToolbox, MPEG-4 files through its own writer; AVFoundation's until 1.6.6) are added, the library packaged and signed
as the assembler treats Wine's Unix libraries. Every other file stays byte-identical. Later builds
of the patch go in the same way, replacing all five.

--speech (2.0) gives programs the Mac's voices (Overwatch's text to speech, REC-178):
build_wine_native.py speech's five files go in. winmm.dll (wine-speech-status.patch, later Wine's own
fixes that speech needs, sapi's among them), sapi.dll and msttsengine.dll (wine-text-to-speech.patch)
replace the base's; the engine's Unix library msttsengine.so and recall-speech, the program that speaks
for it, are added and signed as the assembler signs native components. Every other file stays
byte-identical. Later builds of the patches go in the same way.

--services (1.6) replaces Wine's service manager (services.exe) and its client sechost.dll, in both
architectures, with their build_wine_native.py builds (wine-service-security.patch): a service keeps
the security descriptor programs give it, Windows' default until then, and a program path given with
forward slashes reads back with backslashes, so Battle.net's update agent stops reinstalling itself
on every other start. Later builds go through --native services,sechost,sechost32.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import plistlib
import re
import shutil
import subprocess
import tarfile
import tempfile

import game_mode_app
import sign_pe
import speech_helper

ROOT = Path(__file__).resolve().parents[1]
ARTIFACTS = ROOT / 'runtime/phase-2/artifacts'
DRIVER = 'lib/wine/x86_64-unix/winemac.so'
BUILD = ROOT / 'runtime/build/winemac-mouselook/current'
PATCH = ROOT / 'patches/wine-mouselook.patch'


def sha(path):
    with Path(path).open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def run(*args, **kwargs):
    return subprocess.run([str(a) for a in args], check=True, **kwargs)


LC_VERSION_MIN_MACOSX, LC_BUILD_VERSION, PLATFORM_MACOS = 0x24, 0x32, 1


def parse_macos(text):
    """'15.0' -> the Mach-O encoding of a version (xxxx.yy.zz in nibbles)."""
    if not re.fullmatch(r'\d{1,4}(\.\d{1,3}){0,2}', text):
        raise ValueError('Invalid macOS version: ' + text)
    major, minor, patch = ([int(p) for p in text.split('.')] + [0, 0])[:3]
    if minor > 255 or patch > 255:
        raise ValueError('Invalid macOS version: ' + text)
    return major << 16 | minor << 8 | patch


def format_macos(value):
    text = f'{value >> 16}.{value >> 8 & 0xff}'
    return text + (f'.{value & 0xff}' if value & 0xff else '')


def minimum_field(read):
    """(offset, version) of the minimum-macOS field of a 64-bit Mach-O, or None for any other
    file. READ(n) returns the next n bytes of the file from its start."""
    header = read(32)
    if header[:4] == b'\xca\xfe\xba\xbe' and int.from_bytes(header[4:8], 'big') < 20:
        raise ValueError('Universal Mach-O files are not supported')
    if header[:4] in (b'\xce\xfa\xed\xfe', b'\xfe\xed\xfa\xce', b'\xfe\xed\xfa\xcf'):
        raise ValueError('Only 64-bit little-endian Mach-O files are supported')
    if header[:4] != b'\xcf\xfa\xed\xfe':
        return None
    commands = header + read(int.from_bytes(header[20:24], 'little'))
    offset = 32
    for _ in range(int.from_bytes(header[16:20], 'little')):
        cmd, size = (int.from_bytes(commands[offset + i:offset + i + 4], 'little') for i in (0, 4))
        if cmd == LC_BUILD_VERSION:  # cmd, cmdsize, platform, minos, sdk, ntools
            if int.from_bytes(commands[offset + 8:offset + 12], 'little') != PLATFORM_MACOS:
                raise ValueError('Mach-O file built for another platform')
            return offset + 12, int.from_bytes(commands[offset + 12:offset + 16], 'little')
        if cmd == LC_VERSION_MIN_MACOSX:  # cmd, cmdsize, version, sdk
            return offset + 8, int.from_bytes(commands[offset + 8:offset + 12], 'little')
        offset += size
    raise ValueError('Mach-O file without a minimum macOS')


def file_minimum(path):
    with Path(path).open('rb') as f:
        return minimum_field(f.read)


def restamp(path, minimum):
    """Lower a Mach-O file's minimum macOS to MINIMUM in place (it must be re-signed);
    return the version it required before, or None when nothing changed."""
    field = file_minimum(path)
    if not field or field[1] <= minimum:
        return None
    with Path(path).open('r+b') as f:
        f.seek(field[0])
        f.write(minimum.to_bytes(4, 'little'))
    return field[1]


def signing_of(path):
    """Identifier and entitlements of a native file signed as the assembler signs them."""
    info = subprocess.run(['codesign', '-dvv', str(path)], capture_output=True, text=True).stderr
    identifier = re.search(r'^Identifier=(.+)$', info, re.M)
    if not identifier or 'Authority=Developer ID Application' not in info or '(runtime)' not in info:
        raise ValueError(f'{Path(path).name} is not signed with Developer ID and the hardened runtime')
    xml = subprocess.run(['codesign', '-d', '--xml', '--entitlements', '-', str(path)], capture_output=True).stdout
    return identifier.group(1), plistlib.loads(xml) if xml.strip() else None


def sign_like(target, original, identity):
    """Sign TARGET as ORIGINAL is signed: same identifier, entitlements and hardened runtime."""
    identifier, entitlements = signing_of(original)
    args = ['codesign', '--force', '--options', 'runtime', '--timestamp', '--sign', identity, '--identifier', identifier]
    with tempfile.TemporaryDirectory() as folder:
        if entitlements is not None:
            plist = Path(folder) / 'entitlements.plist'
            plist.write_bytes(plistlib.dumps(entitlements))
            args += ['--entitlements', plist]
        run(*args, target, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    run('codesign', '--verify', '--strict', target)
    if signing_of(target) != (identifier, entitlements):
        raise ValueError(f'{Path(target).name} is signed differently from the base file')


def same_apart_from_minimum(original, restamped):
    """True when the two files, unsigned, differ only in the minimum-macOS field."""
    with tempfile.TemporaryDirectory() as folder:
        copies = [Path(folder) / 'a', Path(folder) / 'b']
        for source, copy in zip((original, restamped), copies):
            shutil.copy2(source, copy)
            run('codesign', '--remove-signature', copy)
        a, b = (c.read_bytes() for c in copies)
    offset = file_minimum(original)[0]
    return len(a) == len(b) and a[:offset] == b[:offset] and a[offset + 4:] == b[offset + 4:]


def archive_minimum(archive):
    """The newest minimum macOS any Mach-O file in a runtime archive requires, and the
    minimum its manifest declares."""
    newest, declared = 0, None
    with tarfile.open(archive, 'r|gz') as tar:
        for member in tar:
            if not member.isfile():
                continue
            f = tar.extractfile(member)
            if member.name == 'runtime.json':
                declared = json.load(f).get('minimum_macos')
                continue
            field = minimum_field(f.read)
            if field:
                newest = max(newest, field[1])
    return newest, declared


def check_driver(path):
    """Linkage and payload rules of assemble_portable_runtime.py for a lib/wine module."""
    links = subprocess.check_output(['otool', '-L', str(path)], text=True).splitlines()[1:]
    for dep in (line.strip().split(' (')[0] for line in links):
        if not dep.startswith(('/usr/lib/', '/System/Library/', '@rpath/', '@loader_path/')):
            raise ValueError('Unexpected dependency in driver: ' + dep)
    rpaths = re.findall(r'cmd LC_RPATH\n\s+cmdsize \d+\n\s+path (.*?) \(offset',
                        subprocess.check_output(['otool', '-l', str(path)], text=True))
    if rpaths != ['@loader_path', '@loader_path/../..']:
        raise ValueError('Driver rpaths differ from the assembler: ' + ', '.join(rpaths))
    data = path.read_bytes()
    for value in (str(ROOT), '/opt/homebrew/', '/Users/'):
        for encoding in ('utf-8', 'utf-16-le'):
            if value.encode(encoding) in data:
                raise ValueError('Development path in driver: ' + value)


def tree(root):
    entries = {}
    for p in sorted(root.rglob('*')):
        if p.name == '.DS_Store':
            continue  # Finder writes these into open folders at any time; archives never hold them
        key = str(p.relative_to(root))
        if p.is_symlink():
            entries[key] = ('link', os.readlink(p))
        elif p.is_file():
            entries[key] = ('file', sha(p))
    return entries


def check_archive(archive):
    """Refuse an archive whose files are not exactly runtime.json and what it lists; return the manifest."""
    with tarfile.open(archive) as tar:
        members = tar.getmembers()
        manifest = json.load(tar.extractfile('runtime.json'))
    present = {m.name for m in members if not m.isdir()}
    listed = set(manifest['files'])
    unlisted, missing = sorted(present - listed - {'runtime.json'}), sorted(listed - present)
    if unlisted or missing:
        raise ValueError(f'{archive}: files not in its manifest {unlisted}, listed files missing {missing}')
    return manifest


def write_archive(runtime):
    """Archive every folder (some upstream ones are empty), runtime.json and the files it lists."""
    names = ['runtime.json', *json.loads((runtime / 'runtime.json').read_text())['files']]
    folders = {str(p.relative_to(runtime)) for p in runtime.rglob('*') if p.is_dir() and not p.is_symlink()}
    archive = Path(str(runtime) + '.tar.gz')
    with tarfile.open(archive, 'w:gz', compresslevel=3) as tar:
        for name in sorted(folders | set(names)):  # a folder sorts before its contents
            tar.add(runtime / name, arcname=name, recursive=False)
    check_archive(archive)
    return archive


def repackage(base_version, version):
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]{0,63}', version):
        raise ValueError('Invalid runtime version')
    base, dest = ARTIFACTS / base_version, ARTIFACTS / version
    if dest.exists() or Path(str(dest) + '.tar.gz').exists():
        raise ValueError('Use a new version; existing artifact is never overwritten')
    manifest = json.loads((base / 'runtime.json').read_text())
    if manifest['version'] != base_version:
        raise ValueError('The base artifact names a different version')

    run('/bin/cp', '-Rc', base, dest)
    manifest['version'] = version
    manifest['repackaged_from'] = {'version': base_version, 'archive_sha256': sha(str(base) + '.tar.gz')}
    (dest / 'runtime.json').write_text(json.dumps(manifest, indent=2) + '\n')

    before, after = tree(base), tree(dest)
    changed = sorted(k for k in manifest['files'] if k not in after or before.get(k) != after.get(k))
    if changed:
        raise ValueError('Listed files differ from the base runtime: ' + ', '.join(changed))
    for extra in sorted(set(after) - set(manifest['files']) - {'runtime.json'}):
        print('Not archived (not in the manifest): ' + extra)

    archive = write_archive(dest)
    base_proof = json.loads(Path(str(base) + '.tar.json').read_text())
    proof = dict(base_proof, version=version, archive_sha256=sha(archive), archive_bytes=archive.stat().st_size,
                 repackaged_from=base_version)
    archive.with_suffix('.json').write_text(json.dumps(proof, indent=2) + '\n')
    print(json.dumps(proof, indent=2))


def derive(base_version, version, identity):
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]{0,63}', version):
        raise ValueError('Invalid runtime version')
    base, dest = ARTIFACTS / base_version, ARTIFACTS / version
    if dest.exists() or Path(str(dest) + '.tar.gz').exists():
        raise ValueError('Use a new version; existing artifact is never overwritten')
    build = json.loads((BUILD / 'manifest.json').read_text())
    driver = BUILD / 'winemac.so'
    if build['driver_sha256'] != sha(driver) or build['patch_sha256'] != sha(PATCH):
        raise ValueError('Rebuild the driver: its build manifest does not match the driver or the patch')
    manifest = json.loads((base / 'runtime.json').read_text())
    if manifest['version'] != base_version or manifest['files'][DRIVER]['sha256'] != build['base_driver_sha256']:
        raise ValueError('The driver was built against a different base runtime')

    run('/bin/cp', '-Rc', base, dest)  # APFS clone: only replaced files take space
    target = dest / DRIVER
    target.unlink()
    shutil.copy2(driver, target)
    check_driver(target)
    restamp(target, parse_macos(manifest.get('minimum_macos', '26.0')))
    run('codesign', '--force', '--options', 'runtime', '--timestamp', '--sign', identity, target,
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    run('codesign', '--verify', '--strict', target)

    manifest['version'] = version
    manifest['files'][DRIVER] = {'sha256': sha(target), 'bytes': target.stat().st_size}
    manifest['derived_from'] = {
        'version': base_version, 'archive_sha256': sha(str(base) + '.tar.gz'),
        'replaced': {DRIVER: {'build_sha256': build['driver_sha256'], 'built_by': 'scripts/build_mouselook_driver.py',
                              'patch': 'patches/wine-mouselook.patch', 'patch_sha256': build['patch_sha256'],
                              'base_sources': build['base_sources']}}}
    (dest / 'runtime.json').write_text(json.dumps(manifest, indent=2) + '\n')

    before, after = tree(base), tree(dest)
    changed = sorted(k for k in before.keys() | after.keys() if before.get(k) != after.get(k))
    if changed != sorted([DRIVER, 'runtime.json']):
        raise ValueError('Unexpected differences from the base runtime: ' + ', '.join(changed))

    archive = write_archive(dest)
    base_proof = json.loads(Path(str(base) + '.tar.json').read_text())
    proof = dict(base_proof, version=version, archive_sha256=sha(archive), archive_bytes=archive.stat().st_size,
                 unpacked_file_bytes=sum(v.get('bytes', 0) for v in manifest['files'].values()),
                 files=len(manifest['files']), derived_from=base_version, replaced=[DRIVER])
    archive.with_suffix('.json').write_text(json.dumps(proof, indent=2) + '\n')
    print(json.dumps(proof, indent=2))


NATIVE = ROOT / 'runtime/build/wine-native'
NATIVE_FILES = {'wineserver': 'bin/wineserver', 'ntdll': 'lib/wine/x86_64-unix/ntdll.so',
                'win32u': 'lib/wine/x86_64-unix/win32u.so', 'winemac': 'lib/wine/x86_64-unix/winemac.so'}
# 1.6: one experiment, two files; not among the v1.0 components that --components replaces.
AUDIO_FILES = {'mmdevapi': 'lib/wine/x86_64-windows/mmdevapi.dll', 'winecoreaudio': 'lib/wine/x86_64-unix/winecoreaudio.so'}
# 1.6 (REC-39): the service manager and both architectures of its client, one experiment.
SERVICE_FILES = {'services': 'lib/wine/x86_64-windows/services.exe', 'sechost': 'lib/wine/x86_64-windows/sechost.dll',
                 'sechost32': 'lib/wine/i386-windows/sechost.dll'}
# 1.7 (PR #89): the five XInput DLLs that compile dlls/xinput1_3/main.c, in both architectures;
# one patch, so they go in together.
XINPUT_FILES = {module + suffix: f'lib/wine/{arch}-windows/{module}.dll'
                for module in ('xinput1_1', 'xinput1_2', 'xinput1_3', 'xinput1_4', 'xinputuap')
                for arch, suffix in (('x86_64', ''), ('i386', '-32'))}
EXPERIMENT_FILES = {**AUDIO_FILES, **SERVICE_FILES}
DXMT_FILES = {'lib/wine/x86_64-windows/d3d11.dll': 'x86_64-windows/d3d11.dll',
              'lib/wine/x86_64-windows/dxgi.dll': 'x86_64-windows/dxgi.dll',
              'lib/wine/x86_64-windows/d3d10core.dll': 'x86_64-windows/d3d10core.dll',
              'lib/wine/x86_64-windows/winemetal.dll': 'x86_64-windows/winemetal.dll',
              'lib/wine/x86_64-unix/winemetal.so': 'x86_64-unix/winemetal.so'}
PROFILE = 'config/dxmt.conf'
MICROPHONE = 'com.apple.security.device.audio-input'
ENTITLEMENTS = ['com.apple.security.cs.allow-jit', 'com.apple.security.cs.allow-unsigned-executable-memory',
                'com.apple.security.cs.disable-executable-page-protection', 'com.apple.security.cs.disable-library-validation',
                MICROPHONE]


def check_native(path, shipped):
    """A replacement Mach-O keeps the shipped file's rpaths and links only system or runtime libraries."""
    def rpaths_of(p):
        return re.findall(r'cmd LC_RPATH\n\s+cmdsize \d+\n\s+path (.*?) \(offset',
                          subprocess.check_output(['otool', '-l', str(p)], text=True))
    links = subprocess.check_output(['otool', '-L', str(path)], text=True).splitlines()[1:]
    for dep in (line.strip().split(' (')[0] for line in links):
        if not dep.startswith(('/usr/lib/', '/System/Library/', '@rpath/', '@loader_path/')):
            raise ValueError(f'Unexpected dependency in {path.name}: {dep}')
    if rpaths_of(path) != rpaths_of(shipped):
        raise ValueError(f'{path.name} rpaths differ from the shipped file')


def package_like_assembler(path):
    """assemble_portable_runtime.py's treatment of a built DXMT module: debug info
    stripped, and for the Unix library the assembler's rpaths."""
    if path.suffix == '.dll':
        run(ROOT / 'runtime/toolchains/llvm-mingw-20251216-ucrt-macos-universal/bin/llvm-strip', '--strip-debug', path,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return
    run('/usr/bin/strip', '-S', '-x', path, stderr=subprocess.DEVNULL)
    old = re.findall(r'cmd LC_RPATH\n\s+cmdsize \d+\n\s+path (.*?) \(offset',
                     subprocess.check_output(['otool', '-l', str(path)], text=True))
    desired = ['@loader_path', '@loader_path/../..']
    for entry in old:
        if entry not in desired:
            run('install_name_tool', '-delete_rpath', entry, path, stderr=subprocess.DEVNULL)
    for entry in desired:
        if entry not in old:
            run('install_name_tool', '-add_rpath', entry, path, stderr=subprocess.DEVNULL)


def check_paths(path):
    """No development or account paths; the pinned LLVM-MinGW CI path is public (as in the assembler)."""
    data = path.read_bytes()
    for value in (str(ROOT), str(Path.home()), '/opt/homebrew/'):
        for encoding in ('utf-8', 'utf-16-le'):
            if value.encode(encoding) in data:
                raise ValueError(f'Development path in {path.name}: {value}')
    for encoding in ('utf-8', 'utf-16-le'):
        needle, upstream, start = '/Users/'.encode(encoding), '/Users/runner/work/llvm-mingw/'.encode(encoding), 0
        while (start := data.find(needle, start)) >= 0:
            if not data.startswith(upstream, start):
                raise ValueError(f'Unrecognized home path in {path.name}')
            start += len(needle)


def derive_components(base_version, version, identity, dxmt_workspace):
    """v1.0: the play-tested Wine components, DXMT build and renderer profile replace the base's."""
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]{0,63}', version):
        raise ValueError('Invalid runtime version')
    base, dest = ARTIFACTS / base_version, ARTIFACTS / version
    if dest.exists() or Path(str(dest) + '.tar.gz').exists():
        raise ValueError('Use a new version; existing artifact is never overwritten')
    manifest = json.loads((base / 'runtime.json').read_text())
    if manifest['version'] != base_version:
        raise ValueError('The base artifact names a different version')
    sources, replaced = {}, {}
    for component, relative in NATIVE_FILES.items():
        build = json.loads((NATIVE / component / 'current/manifest.json').read_text())
        built = NATIVE / component / 'current' / Path(relative).name
        if build['sha256'] != sha(built) or build['patch_sha256'] != sha(ROOT / build['patch']):
            raise ValueError(f'Rebuild {component}: its build manifest does not match the file or the patch')
        if build['base_sha256'] != manifest['files'][relative]['sha256']:
            raise ValueError(f'{component} was built against a different base runtime')
        sources[relative] = built
        replaced[relative] = {'build_sha256': build['sha256'], 'built_by': f'scripts/build_wine_native.py {component}',
                              'patch': build['patch'], 'patch_sha256': build['patch_sha256']}
    proof = json.loads((dxmt_workspace / 'dxmt-build-proof.json').read_text())
    install = dxmt_workspace / 'dxmt-install'
    for relative, built in DXMT_FILES.items():
        if proof['files'][built] != sha(install / built):
            raise ValueError(f'DXMT build proof does not match {built}')
        sources[relative] = install / built
        replaced[relative] = {'build_sha256': proof['files'][built], 'built_by': 'scripts/build_portable_dxmt.py',
                              'patches': {name: proof[key] for name, key in (
                                  ('patches/dxmt-v1-private.patch', 'patch_sha256'),
                                  ('patches/dxmt-v1-performance.patch', 'performance_patch_sha256'),
                                  ('patches/dxmt-portable-metal.patch', 'portable_metal_patch_sha256'))}}
    for name, key in (('dxmt-v1-private.patch', 'patch_sha256'), ('dxmt-v1-performance.patch', 'performance_patch_sha256'),
                      ('dxmt-portable-metal.patch', 'portable_metal_patch_sha256')):
        if proof[key] != sha(ROOT / 'patches' / name):
            raise ValueError(f'Rebuild DXMT: patches/{name} changed since the build')
    contract = json.loads((ROOT / 'docs/candidate-parity-contract.json').read_text())
    profile = ROOT / contract['renderer_profile']
    if sha(profile) != contract['renderer_profile_sha256']:
        raise ValueError('The renderer profile differs from the candidate contract')
    sources[PROFILE] = profile
    replaced[PROFILE] = {'sha256': sha(profile), 'from': contract['renderer_profile']}

    replace_files(base, dest, base_version, version, identity, manifest, sources, replaced)


def package_dependency(path):
    """assemble_portable_runtime.py's treatment of a native library it copies into lib/: symbols
    stripped, identified as @rpath/<name>, rpath @loader_path, system dependencies only."""
    run('/usr/bin/strip', '-S', '-x', path, stderr=subprocess.DEVNULL)
    links = subprocess.check_output(['otool', '-L', str(path)], text=True).splitlines()[2:]  # [1] is its own id
    for dep in (line.strip().split(' (')[0] for line in links):
        if not dep.startswith(('/usr/lib/', '/System/Library/')):
            raise ValueError(f'Unexpected dependency in {path.name}: {dep}')
    run('install_name_tool', '-id', '@rpath/' + path.name, path, stderr=subprocess.DEVNULL)
    old = re.findall(r'cmd LC_RPATH\n\s+cmdsize \d+\n\s+path (.*?) \(offset',
                     subprocess.check_output(['otool', '-l', str(path)], text=True))
    for entry in old:
        if entry != '@loader_path':
            run('install_name_tool', '-delete_rpath', entry, path, stderr=subprocess.DEVNULL)
    if '@loader_path' not in old:
        run('install_name_tool', '-add_rpath', '@loader_path', path, stderr=subprocess.DEVNULL)


def replace_files(base, dest, base_version, version, identity, manifest, sources, replaced, game_mode=False,
                  additions=None):
    """Clone the base, put each source at its relative path (native files signed as the
    assembler signs them), add the game app if asked and each of ADDITIONS ({relative:
    (source, record)}: a library packaged as the assembler packages a dependency, a Wine
    library, a Mac program, or a text file), record the changes and archive; nothing else
    may differ."""
    additions = additions or {}
    if game_mode and game_mode_app.BUNDLE in {str(Path(f).parent.parent.parent) for f in manifest['files']}:
        raise ValueError(f'{base_version} already has the game app')
    if any(relative in manifest['files'] for relative in additions):
        raise ValueError(f'{base_version} already has ' + ', '.join(r for r in additions if r in manifest['files']))
    run('/bin/cp', '-Rc', base, dest)  # APFS clone: only replaced files take space
    entitlements = dest.parent / f'{version}-entitlements.plist'
    entitlements.write_bytes(plistlib.dumps({name: True for name in ENTITLEMENTS}))
    try:
        for relative, source in sources.items():
            target = dest / relative
            target.unlink()
            shutil.copy2(source, target)
            if relative in DXMT_FILES:
                package_like_assembler(target)
            if relative == PROFILE or target.suffix in ('.dll', '.inf'):
                check_paths(target)
                continue
            check_native(target, base / relative)
            check_paths(target)
            restamp(target, parse_macos(manifest.get('minimum_macos', '26.0')))
            args = ['codesign', '--force', '--options', 'runtime', '--timestamp', '--sign', identity]
            if target.name in ('wine', 'wineserver'):
                args += ['--entitlements', entitlements]
            run(*args, target, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            run('codesign', '--verify', '--strict', target)
    finally:
        entitlements.unlink(missing_ok=True)
    for relative, (source, _) in additions.items():
        target = dest / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)
        if target.suffix != '.dylib' and file_minimum(source):
            # A new Wine Unix library: the rpaths its siblings ship with, signed as they are. A
            # program of its own (recall-speech) loads nothing but macOS's libraries.
            target.chmod(0o755)
            check_native(target, base / UNIX_LIBRARY_REFERENCE if target.suffix == '.so' else Path(source))
            check_paths(target)
            restamp(target, parse_macos(manifest.get('minimum_macos', '26.0')))
            run('codesign', '--force', '--options', 'runtime', '--timestamp', '--sign', identity, target,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            run('codesign', '--verify', '--strict', target)
            continue
        if target.suffix != '.dylib':
            target.chmod(0o644)
            if target.suffix == '.dll':
                check_paths(target)
            continue
        target.chmod(0o755)
        package_dependency(target)
        check_paths(target)
        restamp(target, parse_macos(manifest.get('minimum_macos', '26.0')))
        run('codesign', '--force', '--options', 'runtime', '--timestamp', '--sign', identity, target,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        run('codesign', '--verify', '--strict', target)
    # Made after the replacements, from the loader the runtime ships (signed as it is).
    added = game_mode_app.make(dest, manifest.get('minimum_macos', '26.0'), identity) if game_mode else []

    manifest['version'] = version
    for relative in [*sources, *added, *additions]:
        manifest['files'][relative] = {'sha256': sha(dest / relative), 'bytes': (dest / relative).stat().st_size}
    manifest['derived_from'] = {'version': base_version, 'archive_sha256': sha(str(base) + '.tar.gz'), 'replaced': replaced}
    if added:
        manifest['derived_from']['added'] = {relative: {'built_by': 'scripts/game_mode_app.py',
                                                        'from': game_mode_app.LOADER} for relative in added}
    if additions:
        manifest['derived_from'].setdefault('added', {}).update({r: record for r, (_, record) in additions.items()})
    added = [*added, *additions]
    (dest / 'runtime.json').write_text(json.dumps(manifest, indent=2) + '\n')

    before, after = tree(base), tree(dest)
    changed = sorted(k for k in before.keys() | after.keys() if before.get(k) != after.get(k))
    if changed != sorted([*sources, *added, 'runtime.json']):
        raise ValueError('Unexpected differences from the base runtime: ' + ', '.join(changed))

    archive = write_archive(dest)
    base_proof = json.loads(Path(str(base) + '.tar.json').read_text())
    for key in ('restamped', 'removed', 'added', 'repackaged_from', 'resigned', 'entitlement_added'):
        base_proof.pop(key, None)  # the base's own records, not this derivation's
    result = dict(base_proof, version=version, archive_sha256=sha(archive), archive_bytes=archive.stat().st_size,
                  unpacked_file_bytes=sum(v.get('bytes', 0) for v in manifest['files'].values()),
                  files=len(manifest['files']), derived_from=base_version, replaced=sorted(sources))
    if added:
        result['added'] = added
    libraries = [Path(r).name for r in additions if r.endswith('.dylib')]
    if libraries and 'dependency_names' in result:
        result['dependency_names'] = sorted({*result['dependency_names'], *libraries})
        result['signed_native_components'] = result.get('signed_native_components', 0) + len(libraries)
    others = [r for r, (source, _) in additions.items() if not r.endswith('.dylib') and file_minimum(source)]
    if others and 'signed_native_components' in result:
        result['signed_native_components'] += len(others)
    archive.with_suffix('.json').write_text(json.dumps(result, indent=2) + '\n')
    print(json.dumps(result, indent=2))


OLD_PROJECT_LICENSE = 'licenses/PROJECT-MIT'
PROJECT_LICENSES = ('licenses/PROJECT-APACHE-2.0', 'licenses/PROJECT-NOTICE')


def relicense(base_version, version):
    """1.1: the project's own license in licenses/ becomes Apache 2.0 with its NOTICE, taken
    from this tree. Text files only, so nothing is signed; nothing else may differ."""
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]{0,63}', version):
        raise ValueError('Invalid runtime version')
    base, dest = ARTIFACTS / base_version, ARTIFACTS / version
    if dest.exists() or Path(str(dest) + '.tar.gz').exists():
        raise ValueError('Use a new version; existing artifact is never overwritten')
    manifest = json.loads((base / 'runtime.json').read_text())
    if manifest['version'] != base_version:
        raise ValueError('The base artifact names a different version')
    if OLD_PROJECT_LICENSE not in manifest['files'] or any(f in manifest['files'] for f in PROJECT_LICENSES):
        raise ValueError(f'{base_version} does not carry the MIT project license alone')

    run('/bin/cp', '-Rc', base, dest)  # APFS clone: only the license files take space
    (dest / OLD_PROJECT_LICENSE).unlink()
    for relative in PROJECT_LICENSES:
        shutil.copyfile(ROOT / relative, dest / relative)
        (dest / relative).chmod(0o644)

    manifest['version'] = version
    removed = {OLD_PROJECT_LICENSE: manifest['files'].pop(OLD_PROJECT_LICENSE)}
    for relative in PROJECT_LICENSES:
        manifest['files'][relative] = {'sha256': sha(dest / relative), 'bytes': (dest / relative).stat().st_size}
    manifest['derived_from'] = {'version': base_version, 'archive_sha256': sha(str(base) + '.tar.gz'),
                                'removed': removed, 'added': {r: {'from': r} for r in PROJECT_LICENSES}}
    (dest / 'runtime.json').write_text(json.dumps(manifest, indent=2) + '\n')

    before, after = tree(base), tree(dest)
    changed = sorted(k for k in before.keys() | after.keys() if before.get(k) != after.get(k))
    if changed != sorted([OLD_PROJECT_LICENSE, *PROJECT_LICENSES, 'runtime.json']):
        raise ValueError('Unexpected differences from the base runtime: ' + ', '.join(changed))

    archive = write_archive(dest)
    base_proof = json.loads(Path(str(base) + '.tar.json').read_text())
    for key in ('replaced', 'added', 'restamped', 'repackaged_from'):
        base_proof.pop(key, None)
    result = dict(base_proof, version=version, archive_sha256=sha(archive), archive_bytes=archive.stat().st_size,
                  unpacked_file_bytes=sum(v.get('bytes', 0) for v in manifest['files'].values()),
                  files=len(manifest['files']), derived_from=base_version,
                  removed=[OLD_PROJECT_LICENSE], added=list(PROJECT_LICENSES))
    archive.with_suffix('.json').write_text(json.dumps(result, indent=2) + '\n')
    print(json.dumps(result, indent=2))


def chain(version):
    """The manifest of VERSION and of each runtime it was derived from, newest first. A runtime
    whose folder was removed is read from the record beside its archive (<version>.tar.json):
    that says what it was derived from and which files the derivation touched, not how, so it
    can be looked through for any other file (record_only). Where the record also says how a file
    was replaced ("replacements", as in runtime.json), it answers for that file too."""
    while version:
        path = ARTIFACTS / version / 'runtime.json'
        if path.exists():
            manifest = json.loads(path.read_text())
        else:
            record = json.loads((ARTIFACTS / (version + '.tar.json')).read_text())
            if record.get('version') != version:
                raise ValueError(f'The archive record of {version} names a different version')
            told = record.get('replacements') or {}
            manifest = {'version': version, 'files': {},
                        'record_only': sorted({name for kind in ('replaced', 'added') for name in record.get(kind) or []} - set(told))}
            if record.get('derived_from'):
                manifest['derived_from'] = {'version': record['derived_from'], 'replaced': told}
                if record.get('restamped'):
                    manifest['derived_from']['restamped'] = {name: {} for name in record['restamped']}
        yield manifest
        version = manifest.get('derived_from', {}).get('version')


def needs_folder(manifest, relative):
    """Stop where an answer about RELATIVE needs a runtime of which only the archive record is left."""
    record = manifest.get('record_only')
    if record is not None and (relative in record or not manifest.get('derived_from')):
        raise ValueError(f"{manifest['version']} holds the answer for {relative} and only its archive record is left: "
                         'unpack its archive into the artifacts folder')


def chain_original(version, relative, patch, unpatched_builds=False):
    """SHA-256 of the file that builds of this patch start from: RELATIVE in the newest runtime
    of the derivation chain that did not get it from its base unchanged (derivations that left
    it alone, and re-stamps, which change no code, are looked through) or from a build of PATCH.
    UNPATCHED_BUILDS also looks through builds made without any patch (winebus with SDL2,
    1.2 to 1.6), which started from the same shipped file as the patched builds do."""
    for manifest in chain(version):
        needs_folder(manifest, relative)
        derived = manifest.get('derived_from', {})
        replacement = derived.get('replaced', {}).get(relative)
        if 'restamped' in derived or (derived and replacement is None) or (replacement or {}).get('patch') == patch:
            continue
        if unpatched_builds and replacement is not None and 'patch' not in replacement:
            continue
        return manifest['files'][relative]['sha256']
    raise ValueError(f'No original of {relative} in the chain of {version}')


def chain_added(version, relative):
    """How the derivation in the chain that added RELATIVE recorded it ({} if none did)."""
    for manifest in chain(version):
        needs_folder(manifest, relative)
        addition = manifest.get('derived_from', {}).get('added', {}).get(relative)
        if addition is not None:
            return addition
    return {}


def chain_replacement(version, relative):
    """How the newest derivation in the chain that replaced RELATIVE did it ({} if none did)."""
    for manifest in chain(version):
        needs_folder(manifest, relative)
        replacement = manifest.get('derived_from', {}).get('replaced', {}).get(relative)
        if replacement is not None:
            return replacement
    return {}


def restamp_runtime(base_version, version, identity, minimum_text):
    """Lower the minimum macOS of every Mach-O file in the base that requires a newer one.
    Each is re-signed as before and, unsigned, differs from the base only in that field."""
    minimum = parse_macos(minimum_text)
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]{0,63}', version):
        raise ValueError('Invalid runtime version')
    base, dest = ARTIFACTS / base_version, ARTIFACTS / version
    if dest.exists() or Path(str(dest) + '.tar.gz').exists():
        raise ValueError('Use a new version; existing artifact is never overwritten')
    manifest = json.loads((base / 'runtime.json').read_text())
    if manifest['version'] != base_version:
        raise ValueError('The base artifact names a different version')

    run('/bin/cp', '-Rc', base, dest)  # APFS clone: only re-stamped files take space
    restamped = {}
    game_app = [f for f in manifest['files'] if f.startswith(game_mode_app.BUNDLE + '/')]
    for relative in sorted(manifest['files']):
        target = dest / relative
        if target.is_symlink() or not target.is_file() or relative in game_app:
            continue
        required = restamp(target, minimum)
        if required is None:
            continue
        sign_like(target, base / relative, identity)
        if not same_apart_from_minimum(base / relative, target):
            raise ValueError(f'{relative} differs from the base beyond its minimum macOS')
        restamped[relative] = {'base_sha256': manifest['files'][relative]['sha256'], 'minimum_macos': format_macos(required)}
        manifest['files'][relative] = {'sha256': sha(target), 'bytes': target.stat().st_size}
    if game_app:
        # The game app is made again from the re-stamped loader: signing its executable
        # alone would break the bundle's seal, and its Info.plist names the minimum too.
        shutil.rmtree(dest / game_mode_app.BUNDLE)
        if sorted(game_mode_app.make(dest, minimum_text, identity)) != sorted(game_app):
            raise ValueError('The game app was made with other files than the base has')
        for relative in game_app:
            restamped[relative] = {'base_sha256': manifest['files'][relative]['sha256'], 'remade_by': 'scripts/game_mode_app.py'}
            manifest['files'][relative] = {'sha256': sha(dest / relative), 'bytes': (dest / relative).stat().st_size}
    if not restamped:
        raise ValueError(f'Nothing in {base_version} requires a macOS newer than {minimum_text}')

    manifest['version'] = version
    manifest['minimum_macos'] = minimum_text
    manifest['derived_from'] = {'version': base_version, 'archive_sha256': sha(str(base) + '.tar.gz'),
                                'minimum_macos': minimum_text, 'restamped': restamped}
    (dest / 'runtime.json').write_text(json.dumps(manifest, indent=2) + '\n')

    before, after = tree(base), tree(dest)
    changed = sorted(k for k in before.keys() | after.keys() if before.get(k) != after.get(k))
    if changed != sorted([*restamped, 'runtime.json']):
        raise ValueError('Unexpected differences from the base runtime: ' + ', '.join(changed))

    archive = write_archive(dest)
    newest, declared = archive_minimum(archive)
    if newest > minimum or declared != minimum_text:
        raise ValueError(f'{archive.name} still requires macOS {format_macos(newest)}')
    base_proof = json.loads(Path(str(base) + '.tar.json').read_text())
    for key in ('replaced', 'repackaged_from'):
        base_proof.pop(key, None)
    result = dict(base_proof, version=version, archive_sha256=sha(archive), archive_bytes=archive.stat().st_size,
                  unpacked_file_bytes=sum(v.get('bytes', 0) for v in manifest['files'].values()),
                  files=len(manifest['files']), derived_from=base_version, minimum_macos=minimum_text,
                  restamped=sorted(restamped))
    archive.with_suffix('.json').write_text(json.dumps(result, indent=2) + '\n')
    print(json.dumps(result, indent=2))


def derive_native(base_version, version, identity, components, game_mode=False):
    """Replace only these build_wine_native.py components in a runtime that already ships
    earlier builds of the same experiments (phase2-20260930.1 and later); with GAME_MODE,
    also add the game app (needs ntdll's game_mode_exec, so ntdll must be among them)."""
    if game_mode and 'ntdll' not in components:
        raise ValueError('--game-mode needs --native ntdll: ntdll starts the game from the game app')
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]{0,63}', version):
        raise ValueError('Invalid runtime version')
    base, dest = ARTIFACTS / base_version, ARTIFACTS / version
    if dest.exists() or Path(str(dest) + '.tar.gz').exists():
        raise ValueError('Use a new version; existing artifact is never overwritten')
    manifest = json.loads((base / 'runtime.json').read_text())
    if manifest['version'] != base_version:
        raise ValueError('The base artifact names a different version')
    sources, replaced = {}, {}
    files = {**NATIVE_FILES, **EXPERIMENT_FILES, **XINPUT_FILES, 'winebus': WINEBUS}
    xinput = [component for component in components if component in XINPUT_FILES]
    if xinput and sorted(xinput) != sorted(XINPUT_FILES):
        raise ValueError('The XInput DLLs are one patch: name all of ' + ','.join(XINPUT_FILES))
    for component in components:
        if component not in files:
            raise ValueError('Unknown native component: ' + component)
        relative = files[component]
        build = json.loads((NATIVE / component / 'current/manifest.json').read_text())
        built = NATIVE / component / 'current' / Path(relative).name
        if build['sha256'] != sha(built) or build['patch_sha256'] != sha(ROOT / build['patch']):
            raise ValueError(f'Rebuild {component}: its build manifest does not match the file or the patch')
        earlier = chain_replacement(base_version, relative)
        record = {'build_sha256': build['sha256'], 'built_by': f'scripts/build_wine_native.py {component}',
                  'patch': build['patch'], 'patch_sha256': build['patch_sha256']}
        if component == 'winebus':
            # 1.7: the first patched builds follow the SDL2 builds of unmodified sources that
            # --controllers put in (1.2); the runtime keeps the SDL2 library that derivation added.
            if 'sdl2' not in earlier or earlier.get('patch', build['patch']) != build['patch']:
                raise ValueError(f'{base_version} does not ship winebus built with SDL2 (--controllers)')
            if 'sdl2' not in build or build['sdl2']['library_sha256'] != chain_added(base_version, SDL2_LIBRARY).get('build_sha256'):
                raise ValueError('winebus was built against another SDL2 build than the runtime ships')
            if build['base_sha256'] != chain_original(base_version, relative, build['patch'], unpatched_builds=True):
                raise ValueError('winebus was built against a different base runtime')
            record['sdl2'] = build['sdl2']
        else:
            # The XInput DLLs have no derivation of their own: their first builds replace the
            # base's files here, all ten from one build of the patch.
            if earlier.get('patch') != build['patch'] and (earlier or component not in XINPUT_FILES):
                raise ValueError(f'{base_version} does not ship an earlier build of the {component} experiment')
            if build['base_sha256'] != chain_original(base_version, relative, build['patch']):
                raise ValueError(f'{component} was built against a different base runtime')
        sources[relative] = built
        replaced[relative] = record
    if len({replaced[XINPUT_FILES[component]]['patch_sha256'] for component in xinput}) > 1:
        raise ValueError('The XInput DLLs were built from different patches: rebuild them all')
    replace_files(base, dest, base_version, version, identity, manifest, sources, replaced, game_mode)


def derive_audio(base_version, version, identity):
    """1.6: mmdevapi.dll and winecoreaudio.so from build_wine_native.py replace the base's, so audio
    devices that come and go while a program runs reach it; built from the base's own files."""
    derive_experiment(base_version, version, identity, AUDIO_FILES)


def derive_services(base_version, version, identity):
    """1.6: services.exe and sechost.dll (both architectures) from build_wine_native.py replace the
    base's, so services keep their security descriptors and programs read back their program
    paths in Windows' form (Battle.net's update agent no longer reinstalls itself)."""
    derive_experiment(base_version, version, identity, SERVICE_FILES)


def derive_experiment(base_version, version, identity, files):
    """The first derivation with these build_wine_native.py components, all built from one patch
    against the base's own files; later builds of the patch replace them with --native."""
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]{0,63}', version):
        raise ValueError('Invalid runtime version')
    base, dest = ARTIFACTS / base_version, ARTIFACTS / version
    if dest.exists() or Path(str(dest) + '.tar.gz').exists():
        raise ValueError('Use a new version; existing artifact is never overwritten')
    manifest = json.loads((base / 'runtime.json').read_text())
    if manifest['version'] != base_version:
        raise ValueError('The base artifact names a different version')
    sources, replaced, patches = {}, {}, set()
    for component, relative in files.items():
        build = json.loads((NATIVE / component / 'current/manifest.json').read_text())
        built = NATIVE / component / 'current' / Path(relative).name
        if build['sha256'] != sha(built) or build['patch_sha256'] != sha(ROOT / build['patch']):
            raise ValueError(f'Rebuild {component}: its build manifest does not match the file or the patch')
        if chain_replacement(base_version, relative):
            raise ValueError(f'{base_version} already replaces {relative}; use --native {component}')
        if build['base_sha256'] != chain_original(base_version, relative, build['patch']):
            raise ValueError(f'{component} was built against a different base runtime')
        patches.add((build['patch'], build['patch_sha256']))
        sources[relative] = built
        replaced[relative] = {'build_sha256': build['sha256'], 'built_by': f'scripts/build_wine_native.py {component}',
                              'patch': build['patch'], 'patch_sha256': build['patch_sha256']}
    if len(patches) != 1:
        raise ValueError(', '.join(files) + ' were built from different patches: rebuild them all')
    replace_files(base, dest, base_version, version, identity, manifest, sources, replaced)


MEDIA_REPLACED = {'mfreadwrite': 'lib/wine/x86_64-windows/mfreadwrite.dll',
                  'mfh264enc': 'lib/wine/x86_64-windows/mfh264enc.dll',
                  'wine-inf': 'share/wine/wine.inf'}
MEDIA_ADDED = {'winemacmf': 'lib/wine/x86_64-windows/winemacmf.dll',
               'winemacmf-unix': 'lib/wine/x86_64-unix/winemacmf.so'}
SPEECH_REPLACED = {'winmm': 'lib/wine/x86_64-windows/winmm.dll',
                   'sapi': 'lib/wine/x86_64-windows/sapi.dll',
                   'msttsengine': 'lib/wine/x86_64-windows/msttsengine.dll'}
SPEECH_ADDED = {'msttsengine-unix': 'lib/wine/x86_64-unix/msttsengine.so',
                'recall-speech': 'lib/wine/x86_64-unix/' + speech_helper.NAME}
# A new Wine Unix library gets the rpaths this one ships with.
UNIX_LIBRARY_REFERENCE = 'lib/wine/x86_64-unix/winedmo.so'


def chain_record(version, relative):
    """How the newest derivation in the chain that replaced or added RELATIVE did it ({} if none did)."""
    for manifest in chain(version):
        derived = manifest.get('derived_from', {})
        record = derived.get('replaced', {}).get(relative, derived.get('added', {}).get(relative))
        if record is not None:
            return record
    return {}


def derive_media(base_version, version, identity):
    """1.6.4 (REC-53): MP4 saving through Media Foundation, the five files of build_wine_native.py
    media from one patch: winemacmf.dll and winemacmf.so are new."""
    derive_group(base_version, version, identity, MEDIA_REPLACED, MEDIA_ADDED)


def derive_speech(base_version, version, identity):
    """2.0 (REC-178): the Mac's voices for Windows programs, the five files of build_wine_native.py
    speech from its two patches: msttsengine.so and recall-speech are new."""
    derive_group(base_version, version, identity, SPEECH_REPLACED, SPEECH_ADDED)


def derive_group(base_version, version, identity, replacing, adding):
    """Files that build_wine_native.py builds as one group. The first derivation puts those of
    REPLACING in the base's place and adds those of ADDING; later builds of their patches replace
    those that changed."""
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]{0,63}', version):
        raise ValueError('Invalid runtime version')
    base, dest = ARTIFACTS / base_version, ARTIFACTS / version
    if dest.exists() or Path(str(dest) + '.tar.gz').exists():
        raise ValueError('Use a new version; existing artifact is never overwritten')
    manifest = json.loads((base / 'runtime.json').read_text())
    if manifest['version'] != base_version:
        raise ValueError('The base artifact names a different version')
    present = [relative in manifest['files'] for relative in adding.values()]
    if any(present) and not all(present):
        raise ValueError(f'{base_version} has only part of ' + ', '.join(Path(relative).name for relative in adding.values()))
    sources, replaced, additions, patches = {}, {}, {}, set()
    for component, relative in {**replacing, **adding}.items():
        build = json.loads((NATIVE / component / 'current/manifest.json').read_text())
        built = NATIVE / component / 'current' / Path(relative).name
        if build['sha256'] != sha(built) or build['patch_sha256'] != sha(ROOT / build['patch']):
            raise ValueError(f'Rebuild {component}: its build manifest does not match the file or the patch')
        patches.add((build['patch'], build['patch_sha256']))
        record = {'build_sha256': build['sha256'], 'built_by': f'scripts/build_wine_native.py {component}',
                  'patch': build['patch'], 'patch_sha256': build['patch_sha256']}
        if relative not in manifest['files']:
            additions[relative] = (built, record)
            continue
        if (build['sha256'] == manifest['files'][relative]['sha256']
                or build['sha256'] == chain_record(base_version, relative).get('build_sha256')):
            continue  # the build the base already ships
        if component in adding or chain_replacement(base_version, relative):
            # Already from this experiment: only a later build of the same patch replaces it.
            if chain_record(base_version, relative).get('patch') != build['patch']:
                raise ValueError(f'{base_version} has {relative} from elsewhere')
        if component in replacing and build['base_sha256'] != chain_original(base_version, relative, build['patch']):
            raise ValueError(f'{component} was built against a different base runtime')
        sources[relative] = built
        replaced[relative] = record
    if len(patches) != len({patch for patch, _ in patches}):
        raise ValueError(', '.join({**replacing, **adding}) + ' were built from different versions of a patch: rebuild them all')
    replace_files(base, dest, base_version, version, identity, manifest, sources, replaced, additions=additions)


WINEBUS = 'lib/wine/x86_64-unix/winebus.so'
SDL2_LIBRARY = 'lib/libSDL2-2.0.0.dylib'
SDL2_LICENSE = 'licenses/native/sdl2/LICENSE.txt'
CLEAN_DEPS = ROOT / 'runtime/phase-2/clean-deps'


def derive_controllers(base_version, version, identity):
    """1.2: winebus built with SDL2 replaces the base's, and that SDL2 library and its license
    are added, so Wine reads Xbox (and every other non-PlayStation) controller."""
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]{0,63}', version):
        raise ValueError('Invalid runtime version')
    base, dest = ARTIFACTS / base_version, ARTIFACTS / version
    if dest.exists() or Path(str(dest) + '.tar.gz').exists():
        raise ValueError('Use a new version; existing artifact is never overwritten')
    manifest = json.loads((base / 'runtime.json').read_text())
    if manifest['version'] != base_version:
        raise ValueError('The base artifact names a different version')
    build = json.loads((NATIVE / 'winebus/current/manifest.json').read_text())
    built = NATIVE / 'winebus/current/winebus.so'
    library, license_text = CLEAN_DEPS / 'lib/libSDL2-2.0.0.dylib', CLEAN_DEPS / 'licenses/sdl2/LICENSE.txt'
    if build['sha256'] != sha(built) or 'sdl2' not in build:
        raise ValueError('Rebuild winebus: its build manifest does not match the file or lacks SDL2')
    if build['sdl2']['library_sha256'] != sha(library):
        raise ValueError('winebus was built against another SDL2 build than ' + str(library))
    # Builds without a patch start from the shipped file: the chain's original winebus.
    if build['base_sha256'] != chain_original(base_version, WINEBUS, 'sdl2'):
        raise ValueError('winebus was built against a different base runtime')
    replaced = {WINEBUS: {'build_sha256': build['sha256'], 'built_by': 'scripts/build_wine_native.py winebus',
                          'sdl2': build['sdl2']}}
    additions = {SDL2_LIBRARY: (library, {'built_by': 'scripts/build_portable_dependencies.py --only sdl2',
                                          'build_sha256': build['sdl2']['library_sha256'],
                                          'version': build['sdl2']['version']}),
                 SDL2_LICENSE: (license_text, {'from': 'SDL2-' + build['sdl2']['version'] + '/LICENSE.txt'})}
    replace_files(base, dest, base_version, version, identity, manifest, {WINEBUS: built}, replaced,
                  additions=additions)


# MetalFX upscaling (1.3): DXMT's d3d12.dll stand-in replaces Wine's (which launches disable),
# and the DLSS and NVAPI stand-ins are new. NVAPI's headers are a submodule of the DXMT source.
METALFX_REPLACED = {**DXMT_FILES, 'lib/wine/x86_64-windows/d3d12.dll': 'x86_64-windows/d3d12.dll'}
METALFX_NVNGX = 'lib/wine/x86_64-windows/nvngx.dll'
METALFX_ADDED = {METALFX_NVNGX: 'x86_64-windows/nvngx.dll',
                 'lib/wine/x86_64-windows/nvapi64.dll': 'x86_64-windows/nvapi64.dll'}
NVAPI_LICENSE = 'licenses/NVAPI-MIT'
DXMT_PATCHES = {'patches/dxmt-v1-private.patch': 'patch_sha256',
                'patches/dxmt-v1-performance.patch': 'performance_patch_sha256',
                'patches/dxmt-portable-metal.patch': 'portable_metal_patch_sha256',
                'patches/dxmt-metalfx-upscaling.patch': 'metalfx_patch_sha256'}


def derive_metalfx(base_version, version, identity, dxmt_workspace):
    """1.3: MetalFX upscaling. The DXMT build with the MetalFX patch replaces the base's five DXMT
    files, and its d3d12.dll stand-in replaces Wine's; its DLSS and NVAPI stand-ins and NVAPI's
    license are added. DLLs are packaged as the assembler packages DXMT's, except nvngx.dll: its
    Authenticode signature (Recall's certificate, which NVIDIA's loader checks) covers its bytes,
    so it is copied as built and its signature checked."""
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]{0,63}', version):
        raise ValueError('Invalid runtime version')
    base, dest = ARTIFACTS / base_version, ARTIFACTS / version
    if dest.exists() or Path(str(dest) + '.tar.gz').exists():
        raise ValueError('Use a new version; existing artifact is never overwritten')
    manifest = json.loads((base / 'runtime.json').read_text())
    if manifest['version'] != base_version:
        raise ValueError('The base artifact names a different version')
    proof = json.loads((dxmt_workspace / 'dxmt-build-proof.json').read_text())
    install = dxmt_workspace / 'dxmt-install'
    for patch, key in DXMT_PATCHES.items():
        if proof.get(key) != sha(ROOT / patch):
            raise ValueError(f'Rebuild DXMT: {patch} changed since the build')
    for built in [*METALFX_REPLACED.values(), *METALFX_ADDED.values()]:
        if proof['files'].get(built) != sha(install / built):
            raise ValueError(f'DXMT build proof does not match {built}')
    if not sign_pe.check(install / METALFX_ADDED[METALFX_NVNGX]):
        raise ValueError('nvngx.dll is not signed (build_portable_dxmt.py signs it)')
    license_text = dxmt_workspace / 'dxmt-source/external/nvapi/License.txt'
    if 'SPDX-License-Identifier: MIT' not in license_text.read_text():
        raise ValueError('NVAPI license not found in the DXMT source')
    record = {'built_by': 'scripts/build_portable_dxmt.py', 'patches': {patch: proof[key] for patch, key in DXMT_PATCHES.items()}}
    with tempfile.TemporaryDirectory() as folder:
        sources, replaced, additions = {}, {}, {}
        for relative, built in METALFX_REPLACED.items():
            source = install / built
            if relative not in DXMT_FILES:  # replace_files packages DXMT's own five
                source = Path(folder) / Path(built).name
                shutil.copy2(install / built, source)
                package_like_assembler(source)
            sources[relative] = source
            replaced[relative] = dict(record, build_sha256=proof['files'][built])
        for relative, built in METALFX_ADDED.items():
            source = install / built
            if relative != METALFX_NVNGX:
                source = Path(folder) / Path(built).name
                shutil.copy2(install / built, source)
                package_like_assembler(source)
            check_paths(source)
            additions[relative] = (source, dict(record, build_sha256=proof['files'][built]))
        additions[NVAPI_LICENSE] = (license_text, {'from': 'NVIDIA NVAPI ' + proof['nvapi'] + '/License.txt'})
        replace_files(base, dest, base_version, version, identity, manifest, sources, replaced, additions=additions)
    if sha(dest / METALFX_NVNGX) != proof['files'][METALFX_ADDED[METALFX_NVNGX]] or not sign_pe.check(dest / METALFX_NVNGX):
        raise ValueError('nvngx.dll changed on its way into the runtime')


# The shader pack (1.4): every learned pipeline is prepared, in batches, with no limit on the
# pack's size (pipeline_cache.c, which only winemetal.so contains).
SHADER_PACK_PATCHES = {**DXMT_PATCHES, 'patches/dxmt-shader-pack.patch': 'shader_pack_patch_sha256'}
SHADER_PACK_REPLACED = {'lib/wine/x86_64-unix/winemetal.so': 'x86_64-unix/winemetal.so'}


def derive_shader_pack(base_version, version, identity, dxmt_workspace):
    """1.4: the shader pack. The DXMT build with the shader pack patch on top of the MetalFX
    build's patches gives the base a new winemetal.so, packaged as the assembler packages DXMT's
    and signed; every other file stays byte-identical."""
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]{0,63}', version):
        raise ValueError('Invalid runtime version')
    base, dest = ARTIFACTS / base_version, ARTIFACTS / version
    if dest.exists() or Path(str(dest) + '.tar.gz').exists():
        raise ValueError('Use a new version; existing artifact is never overwritten')
    manifest = json.loads((base / 'runtime.json').read_text())
    if manifest['version'] != base_version:
        raise ValueError('The base artifact names a different version')
    proof = json.loads((dxmt_workspace / 'dxmt-build-proof.json').read_text())
    install = dxmt_workspace / 'dxmt-install'
    for patch, key in SHADER_PACK_PATCHES.items():
        if proof.get(key) != sha(ROOT / patch):
            raise ValueError(f'Rebuild DXMT: {patch} changed since the build')
    record = {'built_by': 'scripts/build_portable_dxmt.py',
              'patches': {patch: proof[key] for patch, key in SHADER_PACK_PATCHES.items()}}
    sources, replaced = {}, {}
    for relative, built in SHADER_PACK_REPLACED.items():
        if proof['files'].get(built) != sha(install / built):
            raise ValueError(f'DXMT build proof does not match {built}')
        sources[relative] = install / built
        replaced[relative] = dict(record, build_sha256=proof['files'][built])
    replace_files(base, dest, base_version, version, identity, manifest, sources, replaced)


# GPU errors (1.6.3, REC-76): the command queue sorts each GPU error, records it beside the session's
# logs, ends the game once macOS has revoked its GPU access, and MetalFX recovers after a hang. The
# queue is in DXMT's core, which DXMT's five files and its d3d12.dll stand-in link; the DLSS and
# NVAPI stand-ins don't, and nvngx.dll keeps the bytes its signature covers.
GPU_ERRORS_PATCHES = {**SHADER_PACK_PATCHES, 'patches/dxmt-gpu-errors.patch': 'gpu_errors_patch_sha256'}
GPU_ERRORS_REPLACED = {**DXMT_FILES, 'lib/wine/x86_64-windows/d3d12.dll': 'x86_64-windows/d3d12.dll'}


def derive_gpu_errors(base_version, version, identity, dxmt_workspace):
    """1.6.3: GPU errors. The DXMT build with the GPU errors patch on top of the shader pack build's
    patches replaces the base's five DXMT files and its d3d12.dll stand-in, packaged as the
    assembler packages DXMT's and signed; every other file stays byte-identical."""
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]{0,63}', version):
        raise ValueError('Invalid runtime version')
    base, dest = ARTIFACTS / base_version, ARTIFACTS / version
    if dest.exists() or Path(str(dest) + '.tar.gz').exists():
        raise ValueError('Use a new version; existing artifact is never overwritten')
    manifest = json.loads((base / 'runtime.json').read_text())
    if manifest['version'] != base_version:
        raise ValueError('The base artifact names a different version')
    for relative in GPU_ERRORS_REPLACED:
        if relative not in manifest['files']:
            raise ValueError(f'{base_version} has no {relative} (derive from a MetalFX runtime, 1.3 or later)')
    proof = json.loads((dxmt_workspace / 'dxmt-build-proof.json').read_text())
    install = dxmt_workspace / 'dxmt-install'
    for patch, key in GPU_ERRORS_PATCHES.items():
        if proof.get(key) != sha(ROOT / patch):
            raise ValueError(f'Rebuild DXMT: {patch} changed since the build')
    record = {'built_by': 'scripts/build_portable_dxmt.py',
              'patches': {patch: proof[key] for patch, key in GPU_ERRORS_PATCHES.items()}}
    with tempfile.TemporaryDirectory() as folder:
        sources, replaced = {}, {}
        for relative, built in GPU_ERRORS_REPLACED.items():
            if proof['files'].get(built) != sha(install / built):
                raise ValueError(f'DXMT build proof does not match {built}')
            source = install / built
            if relative not in DXMT_FILES:  # replace_files packages DXMT's own five
                source = Path(folder) / Path(built).name
                shutil.copy2(install / built, source)
                package_like_assembler(source)
            sources[relative] = source
            replaced[relative] = dict(record, build_sha256=proof['files'][built])
        replace_files(base, dest, base_version, version, identity, manifest, sources, replaced)


# Stream output through a point pass-through geometry shader (1.6.4, REC-79, GitHub #57 and #74):
# Overwatch fills the buffer behind many particle effects that way, and DXMT dropped every such
# draw. The patch changes the Direct3D 11 front end (d3d11.dll, which links DXMT's core) and the
# shader converter (airconv, inside winemetal.so); built with it, DXMT's other files differ from
# the base's only in their build timestamps, so they stay as the base ships them.
STREAM_OUTPUT_PATCHES = {**GPU_ERRORS_PATCHES, 'patches/dxmt-stream-output.patch': 'stream_output_patch_sha256'}
STREAM_OUTPUT_REPLACED = {'lib/wine/x86_64-windows/d3d11.dll': 'x86_64-windows/d3d11.dll',
                          'lib/wine/x86_64-unix/winemetal.so': 'x86_64-unix/winemetal.so'}

# Session numbers (Recall 2.0 Preview, REC-154): winemetal's Mac side counts the frames handed to the
# display and keeps one small file for the run. The patch adds one file to winemetal.so's Mac side and
# two calls in it; DXMT's Windows files are untouched.
SESSION_NUMBERS_PATCHES = {**STREAM_OUTPUT_PATCHES, 'patches/dxmt-session-numbers.patch': 'session_numbers_patch_sha256'}
SESSION_NUMBERS_REPLACED = {'lib/wine/x86_64-unix/winemetal.so': 'x86_64-unix/winemetal.so'}

ASYNC_PIPELINES_PATCHES = {**SESSION_NUMBERS_PATCHES, 'patches/dxmt-async-pipelines.patch': 'async_pipelines_patch_sha256'}

# A base runtime from before PR #96 also needs the archive fix in winemetal.so.
ATTACHMENT_TRIM_PATCHES = {**ASYNC_PIPELINES_PATCHES,
                           'patches/dxmt-default-dsv.patch': 'default_dsv_patch_sha256',
                           'patches/dxmt-attachment-trim.patch': 'attachment_trim_patch_sha256',
                           'patches/dxmt-queue-shutdown.patch': 'queue_shutdown_patch_sha256'}
TRIM_PROOF_KEYS = set(ATTACHMENT_TRIM_PATCHES.values()) - set(ASYNC_PIPELINES_PATCHES.values())


def derive_stream_output(base_version, version, identity, dxmt_workspace):
    """Package a stream output build with or without the later trimming patches."""
    derive_dxmt_modules(base_version, version, identity, dxmt_workspace, require_trim=False)


def derive_attachment_trim(base_version, version, identity, dxmt_workspace):
    derive_dxmt_modules(base_version, version, identity, dxmt_workspace, require_trim=True)


def derive_dxmt_modules(base_version, version, identity, dxmt_workspace, *, require_trim):
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]{0,63}', version):
        raise ValueError('Invalid runtime version')
    base, dest = ARTIFACTS / base_version, ARTIFACTS / version
    if dest.exists() or Path(str(dest) + '.tar.gz').exists():
        raise ValueError('Use a new version; existing artifact is never overwritten')
    manifest = json.loads((base / 'runtime.json').read_text())
    if manifest['version'] != base_version:
        raise ValueError('The base artifact names a different version')
    proof = json.loads((dxmt_workspace / 'dxmt-build-proof.json').read_text())
    install = dxmt_workspace / 'dxmt-install'
    # A partial proof for a current build must never pass as a legacy build.
    if require_trim or TRIM_PROOF_KEYS.intersection(proof):
        patches = ATTACHMENT_TRIM_PATCHES
    elif 'async_pipelines_patch_sha256' in proof:
        patches = ASYNC_PIPELINES_PATCHES
    elif 'session_numbers_patch_sha256' in proof:
        patches = SESSION_NUMBERS_PATCHES
    else:
        patches = STREAM_OUTPUT_PATCHES
    for patch, key in patches.items():
        if proof.get(key) != sha(ROOT / patch):
            raise ValueError(f'Rebuild DXMT: {patch} changed since the build')
    record = {'built_by': 'scripts/build_portable_dxmt.py',
              'patches': {patch: proof[key] for patch, key in patches.items()}}
    sources, replaced = {}, {}
    for relative, built in STREAM_OUTPUT_REPLACED.items():
        if relative not in manifest['files']:
            raise ValueError(f'{base_version} has no {relative}')
        if not (install / built).is_file() or proof.get('files', {}).get(built) != sha(install / built):
            raise ValueError(f'DXMT build proof does not match {built}')
        sources[relative] = install / built
        replaced[relative] = dict(record, build_sha256=proof['files'][built])
    replace_files(base, dest, base_version, version, identity, manifest, sources, replaced)


def derive_session_numbers(base_version, version, identity, dxmt_workspace):
    """Recall 2.0 Preview: session numbers. The DXMT build with the session numbers patch on top of the
    stream output build's patches gives the base a new winemetal.so, packaged as the assembler
    packages DXMT's and signed; every other file stays byte-identical."""
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]{0,63}', version):
        raise ValueError('Invalid runtime version')
    base, dest = ARTIFACTS / base_version, ARTIFACTS / version
    if dest.exists() or Path(str(dest) + '.tar.gz').exists():
        raise ValueError('Use a new version; existing artifact is never overwritten')
    manifest = json.loads((base / 'runtime.json').read_text())
    if manifest['version'] != base_version:
        raise ValueError('The base artifact names a different version')
    proof = json.loads((dxmt_workspace / 'dxmt-build-proof.json').read_text())
    install = dxmt_workspace / 'dxmt-install'
    for patch, key in SESSION_NUMBERS_PATCHES.items():
        if proof.get(key) != sha(ROOT / patch):
            raise ValueError(f'Rebuild DXMT: {patch} changed since the build')
    record = {'built_by': 'scripts/build_portable_dxmt.py',
              'patches': {patch: proof[key] for patch, key in SESSION_NUMBERS_PATCHES.items()}}
    sources, replaced = {}, {}
    for relative, built in SESSION_NUMBERS_REPLACED.items():
        if proof['files'].get(built) != sha(install / built):
            raise ValueError(f'DXMT build proof does not match {built}')
        sources[relative] = install / built
        replaced[relative] = dict(record, build_sha256=proof['files'][built])
    replace_files(base, dest, base_version, version, identity, manifest, sources, replaced)


def unsigned_identical(original, resigned):
    """True when the two files are the same once their signatures are removed."""
    with tempfile.TemporaryDirectory() as folder:
        copies = [Path(folder) / 'a', Path(folder) / 'b']
        for source, copy in zip((original, resigned), copies):
            shutil.copy2(source, copy)
            run('codesign', '--remove-signature', copy)
        return copies[0].read_bytes() == copies[1].read_bytes()


def signature_of(path):
    """Identifier and entitlements of a file signed with the hardened runtime."""
    info = subprocess.run(['codesign', '-dvv', str(path)], capture_output=True, text=True).stderr
    identifier = re.search(r'^Identifier=(.+)$', info, re.M)
    if not identifier or not re.search(r'^CodeDirectory .*flags=0x[0-9a-f]+\([^)]*\bruntime\b', info, re.M):
        raise ValueError(f'{Path(path).name} is not signed with the hardened runtime')
    xml = subprocess.run(['codesign', '-d', '--xml', '--entitlements', '-', str(path)], capture_output=True).stdout
    return identifier.group(1), plistlib.loads(xml) if xml.strip() else None


def derive_microphone(base_version, version, identity):
    """1.3: the hardened runtime gives a process signed without the microphone entitlement
    silence, with no prompt, so Overwatch's voice chat heard nothing. The Wine loader and server
    (every file the assembler signs with Wine's entitlements) are re-signed with it added, as
    CrossOver signs its loader, and the game app is made again from that loader (it carries the
    loader's entitlements). Unsigned, each re-signed file is byte-identical to the base's."""
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]{0,63}', version):
        raise ValueError('Invalid runtime version')
    base, dest = ARTIFACTS / base_version, ARTIFACTS / version
    if dest.exists() or Path(str(dest) + '.tar.gz').exists():
        raise ValueError('Use a new version; existing artifact is never overwritten')
    manifest = json.loads((base / 'runtime.json').read_text())
    if manifest['version'] != base_version:
        raise ValueError('The base artifact names a different version')
    game_app = [f for f in manifest['files'] if f.startswith(game_mode_app.BUNDLE + '/')]
    targets = sorted(f for f in manifest['files'] if Path(f).name in ('wine', 'wineserver') and f not in game_app)
    if not targets:
        raise ValueError(f'{base_version} has no Wine loader or server')
    signatures = {relative: signature_of(base / relative) for relative in targets}
    if any(MICROPHONE in (entitlements or {}) for _, entitlements in signatures.values()):
        raise ValueError(f'{base_version} already has the microphone entitlement')

    run('/bin/cp', '-Rc', base, dest)  # APFS clone: only re-signed files take space
    resigned = {}
    with tempfile.TemporaryDirectory() as folder:
        for relative in targets:
            target = dest / relative
            identifier, entitlements = signatures[relative]
            entitlements = {**(entitlements or {}), MICROPHONE: True}
            plist = Path(folder) / 'entitlements.plist'
            plist.write_bytes(plistlib.dumps(entitlements))
            args = ['codesign', '--force', '--options', 'runtime', '--sign', identity, '--identifier', identifier,
                    '--entitlements', plist]
            if identity != '-':
                args.insert(4, '--timestamp')
            run(*args, target, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            run('codesign', '--verify', '--strict', target)
            if signature_of(target) != (identifier, entitlements):
                raise ValueError(f'{relative} is not signed as intended')
            if not unsigned_identical(base / relative, target):
                raise ValueError(f'{relative} differs from the base beyond its signature')
            resigned[relative] = {'base_sha256': manifest['files'][relative]['sha256'], 'entitlement_added': MICROPHONE}
            manifest['files'][relative] = {'sha256': sha(target), 'bytes': target.stat().st_size}
    if game_app:
        # Signing its executable alone would break the bundle's seal.
        shutil.rmtree(dest / game_mode_app.BUNDLE)
        if sorted(game_mode_app.make(dest, manifest.get('minimum_macos', '26.0'), identity)) != sorted(game_app):
            raise ValueError('The game app was made with other files than the base has')
        for relative in game_app:
            if relative == game_mode_app.EXECUTABLE and not unsigned_identical(base / relative, dest / relative):
                raise ValueError('The game app executable differs from the base beyond its signature')
            resigned[relative] = {'base_sha256': manifest['files'][relative]['sha256'], 'remade_by': 'scripts/game_mode_app.py'}
            manifest['files'][relative] = {'sha256': sha(dest / relative), 'bytes': (dest / relative).stat().st_size}

    manifest['version'] = version
    manifest['derived_from'] = {'version': base_version, 'archive_sha256': sha(str(base) + '.tar.gz'),
                                'entitlement_added': MICROPHONE, 'resigned': resigned}
    (dest / 'runtime.json').write_text(json.dumps(manifest, indent=2) + '\n')

    before, after = tree(base), tree(dest)
    changed = sorted(k for k in before.keys() | after.keys() if before.get(k) != after.get(k))
    if not set(changed) <= {*resigned, 'runtime.json'} or not set(targets) <= set(changed):
        raise ValueError('Unexpected differences from the base runtime: ' + ', '.join(changed))

    archive = write_archive(dest)
    base_proof = json.loads(Path(str(base) + '.tar.json').read_text())
    for key in ('replaced', 'restamped', 'removed', 'added', 'repackaged_from'):
        base_proof.pop(key, None)  # the base's own records, not this derivation's
    result = dict(base_proof, version=version, archive_sha256=sha(archive), archive_bytes=archive.stat().st_size,
                  unpacked_file_bytes=sum(v.get('bytes', 0) for v in manifest['files'].values()),
                  files=len(manifest['files']), derived_from=base_version, resigned=sorted(resigned),
                  entitlement_added=MICROPHONE)
    archive.with_suffix('.json').write_text(json.dumps(result, indent=2) + '\n')
    print(json.dumps(result, indent=2))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--base-version', required=True)
    parser.add_argument('--version', required=True)
    parser.add_argument('--identity', help='Developer ID Application certificate fingerprint')
    parser.add_argument('--repackage', action='store_true', help='Copy the base under the new version, replacing nothing')
    parser.add_argument('--native', metavar='COMPONENT[,COMPONENT]',
                        help='Replace only these build_wine_native.py components (wineserver, ntdll, win32u, '
                             'winemac, mmdevapi, winecoreaudio, services, sechost, sechost32, winebus) in a '
                             'runtime that already ships earlier builds of them; the ten XInput DLLs '
                             '(xinput1_1 ... xinputuap-32) also for the first time, all together')
    parser.add_argument('--game-mode', action='store_true',
                        help='With --native ntdll: add the game app that lets macOS turn Game Mode on for Overwatch')
    parser.add_argument('--components', type=Path, metavar='DXMT_WORKSPACE',
                        help='Replace the Wine components from build_wine_native.py, the DXMT build in this '
                             'build_portable_dxmt.py workspace and the renderer profile')
    parser.add_argument('--minimum-macos', metavar='VERSION',
                        help='Lower the minimum macOS of every Mach-O file that requires a newer one '
                             '(e.g. 15.0), re-signing each as before')
    parser.add_argument('--relicense', action='store_true',
                        help="Replace the project's MIT license file with the Apache 2.0 license and NOTICE")
    parser.add_argument('--controllers', action='store_true',
                        help='Replace winebus with the SDL2 build and add the SDL2 library and its license')
    parser.add_argument('--microphone', action='store_true',
                        help='Re-sign the Wine loader and server with the microphone entitlement and remake the game app')
    parser.add_argument('--metalfx', type=Path, metavar='DXMT_WORKSPACE',
                        help="Replace DXMT with this build_portable_dxmt.py workspace's MetalFX build and add its "
                             'd3d12, DLSS and NVAPI stand-ins')
    parser.add_argument('--audio', action='store_true',
                        help="Replace Wine's mmdevapi.dll and winecoreaudio.so with their build_wine_native.py builds")
    parser.add_argument('--services', action='store_true',
                        help="Replace Wine's services.exe and sechost.dll (both architectures) with their build_wine_native.py builds")
    parser.add_argument('--shader-pack', type=Path, metavar='DXMT_WORKSPACE',
                        help="Replace winemetal.so with this build_portable_dxmt.py workspace's shader pack build")
    parser.add_argument('--gpu-errors', type=Path, metavar='DXMT_WORKSPACE',
                        help="Replace DXMT's five files and its d3d12.dll stand-in with this build_portable_dxmt.py "
                             "workspace's GPU errors build")
    parser.add_argument('--media', action='store_true',
                        help="Add winemacmf and replace mfreadwrite.dll, mfh264enc.dll and wine.inf with "
                             "build_wine_native.py media's builds (MP4 saving)")
    parser.add_argument('--speech', action='store_true',
                        help="Recall 2.0 Preview: add msttsengine.so and recall-speech and replace winmm.dll, "
                             "sapi.dll and msttsengine.dll with build_wine_native.py speech's builds (text to speech)")
    parser.add_argument('--session-numbers', type=Path, metavar='DXMT_WORKSPACE',
                        help="Recall 2.0 Preview: replace winemetal.so with that workspace's DXMT build (dxmt-session-numbers.patch)")
    parser.add_argument('--stream-output', type=Path, metavar='DXMT_WORKSPACE',
                        help="Replace d3d11.dll and winemetal.so with this build_portable_dxmt.py workspace's "
                             'stream output build')
    parser.add_argument('--attachment-trim', type=Path, metavar='DXMT_WORKSPACE',
                        help="Replace d3d11.dll and winemetal.so with this build_portable_dxmt.py workspace's "
                             'attachment trimming build')
    args = parser.parse_args()
    if args.repackage:
        repackage(args.base_version, args.version)
    elif args.relicense:
        relicense(args.base_version, args.version)
    elif not args.identity:
        parser.error('--identity is required to replace components')
    elif args.controllers:
        derive_controllers(args.base_version, args.version, args.identity)
    elif args.audio:
        derive_audio(args.base_version, args.version, args.identity)
    elif args.services:
        derive_services(args.base_version, args.version, args.identity)
    elif args.microphone:
        derive_microphone(args.base_version, args.version, args.identity)
    elif args.metalfx:
        derive_metalfx(args.base_version, args.version, args.identity, args.metalfx.resolve())
    elif args.shader_pack:
        derive_shader_pack(args.base_version, args.version, args.identity, args.shader_pack.resolve())
    elif args.gpu_errors:
        derive_gpu_errors(args.base_version, args.version, args.identity, args.gpu_errors.resolve())
    elif args.media:
        derive_media(args.base_version, args.version, args.identity)
    elif args.speech:
        derive_speech(args.base_version, args.version, args.identity)
    elif args.session_numbers:
        derive_session_numbers(args.base_version, args.version, args.identity, args.session_numbers.resolve())
    elif args.stream_output:
        derive_stream_output(args.base_version, args.version, args.identity, args.stream_output.resolve())
    elif args.attachment_trim:
        derive_attachment_trim(args.base_version, args.version, args.identity, args.attachment_trim.resolve())
    elif args.minimum_macos:
        restamp_runtime(args.base_version, args.version, args.identity, args.minimum_macos)
    elif args.native:
        derive_native(args.base_version, args.version, args.identity, args.native.split(','), args.game_mode)
    elif args.components:
        derive_components(args.base_version, args.version, args.identity, args.components.resolve())
    else:
        derive(args.base_version, args.version, args.identity)

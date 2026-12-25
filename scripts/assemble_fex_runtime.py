#!/usr/bin/env python3
"""Assemble and sign the FEX engine as a runtime the worker installs (Recall 2.0 Preview, REC-148).

The FEX engine is Wine built for Apple silicon, FEX (which translates Battle.net and Overwatch) and
DXMT. Its builds live outside this repository (the engine's source is published with each release);
this script turns their outputs into the same kind of archive as today's engine
(assemble_portable_runtime.py): a folder with a manifest of every file, which ow2-setup verifies when
it installs it. The manifest says "engine": "fex" (scripts/portable_engine.h).

What it does, in order:
- installs Wine's libraries from its build tree, without the developer files (import libraries,
  manual pages, the extra programs in bin);
- adds FEX's two translators with their Mac-side helpers, DXMT's libraries, and the program that
  speaks for Wine's voice engine (speech_helper.py);
- strips debugging data from the Windows files and marks them as Wine's own (winebuild --builtin);
- puts Recall's own arm64 FreeType, GnuTLS (with nettle, hogweed, gmp), libinotify and SDL2 beside
  Wine's Mac libraries, which load them as @rpath/..., so nothing comes from the player's Mac;
- checks that no file names the build machine (a development path anywhere fails the build);
- signs every Mac binary with the hardened runtime, and Wine's loader app with Apple's
  cross-architecture entitlement (4K pages and Intel memory ordering for FEX), its provisioning
  profile and the exceptions an emulator needs; makes the game app for macOS Game Mode from it
  (fex_game_app.py);
- adds the renderer profile and the licences, writes runtime.json and packs <version>.tar.gz.

--no-timestamp signs without Apple's timestamp server (a build that is never notarized).
--allow-development-paths packs a test build whose inputs were not built with path maps; the
manifest then says so, and build_native_app.py refuses it for a release.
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
from concurrent.futures import ThreadPoolExecutor

import fex_game_app
import sign_pe
import speech_helper

ROOT = Path(__file__).resolve().parents[1]
IDENTITY = 'Developer ID Application: Joshua Nelson (NC3HTYU4R5)'
NATIVE, WINDOWS, WINDOWS32 = 'lib/wine/aarch64-unix', 'lib/wine/aarch64-windows', 'lib/wine/i386-windows'
LOADER_APP = NATIVE + '/wine.app'
# The libraries Wine's Mac side opens by name, and what they need in turn.
DEPENDENCIES = ['libfreetype.6.dylib', 'libgnutls.30.dylib', 'libhogweed.6.dylib', 'libnettle.8.dylib', 'libgmp.10.dylib',
                'libinotify.0.dylib', 'libSDL2-2.0.0.dylib']
FEX_WINDOWS = {'arm64ec': 'libarm64ecfex.dll', 'aarch64': 'libwow64fex.dll'}
FEX_NATIVE = ['libarm64ecfex.so', 'libwow64fex.so']
# Wine's loader links this (loader/reuse_mac.c in the Wine patch; build_fex_engine.py builds it): it is what gives
# memory the Mac's allocator frees back to macOS in Wine's 4 KB page processes.
REUSE = 'libwinereuse.dylib'
# DXMT's Direct3D libraries, and for MetalFX upscaling its NVIDIA stand-ins: the DLSS library, NVAPI and a d3d12.dll that
# only answers NVIDIA Streamline's setup questions (it takes the place of Wine's own, as in today's engine).
DXMT_WINDOWS = ['d3d11.dll', 'dxgi.dll', 'd3d10core.dll', 'winemetal.dll', 'nvapi64.dll', 'nvngx.dll', 'd3d12.dll']
# Pieces only the patched Wine, FEX and DXMT bring; the worker asks for some of them too (verifyRuntime).
REQUIRED = [NATIVE + '/wine.app/Contents/MacOS/wine', NATIVE + '/ntdll.so', NATIVE + '/winemac.so', NATIVE + '/winemetal.so',
            NATIVE + '/winemacmf.so', NATIVE + '/libarm64ecfex.so', NATIVE + '/libwow64fex.so', NATIVE + '/' + REUSE,
            NATIVE + '/msttsengine.so', NATIVE + '/' + speech_helper.NAME,
            WINDOWS + '/winemacmf.dll', WINDOWS + '/libarm64ecfex.dll', WINDOWS + '/libwow64fex.dll', WINDOWS32 + '/winemacmf.dll',
            *(WINDOWS + '/' + name for name in DXMT_WINDOWS)]
# What the hardened runtime must allow an emulator: FEX's and Wine's generated and loaded code.
HARDENED = ['com.apple.security.cs.allow-jit', 'com.apple.security.cs.allow-unsigned-executable-memory',
            'com.apple.security.cs.disable-executable-page-protection', 'com.apple.security.cs.disable-library-validation']
# The pinned LLVM-MinGW's C++ runtime carries its public build path; nothing of this project's.
UPSTREAM_PATHS = ('/Users/runner/work/llvm-mingw/',)


def run(*args, **kwargs):
    return subprocess.run([str(a) for a in args], check=True, **kwargs)


def sha(path):
    with path.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def macho(path):
    if path.is_symlink() or not path.is_file():
        return False
    with path.open('rb') as f:
        return f.read(4) in (b'\xcf\xfa\xed\xfe', b'\xca\xfe\xba\xbe', b'\xbe\xba\xfe\xca')


def links(path):
    text = subprocess.check_output(['otool', '-L', str(path)], text=True)
    return [line.strip().split(' (')[0] for line in text.splitlines()[1:]]


def rpaths(path):
    text = subprocess.check_output(['otool', '-l', str(path)], text=True)
    return re.findall(r'cmd LC_RPATH\n\s+cmdsize \d+\n\s+path (.*?) \(offset', text)


def minimum_macos(path):
    text = subprocess.check_output(['vtool', '-show-build', str(path)], text=True)
    found = re.search(r'minos (\d+)\.(\d+)', text)
    return (int(found.group(1)), int(found.group(2))) if found else (0, 0)


def install_wine(build, dest, env):
    # Packing only copies. A tree with work left would compile it here, with the install folder as
    # Wine's own paths and with whichever compiler this shell selects (December 18, 2026: the tree's
    # outputs had been cleared to save space; ntdll.so then named the artifacts folder, and Xcode's
    # clang had built it in place of the pinned Command Line Tools).
    # make -q cannot tell: the rule that writes ntdll's version always runs, so it always answers
    # "work left". A plain make, with the pinned tools, says "Wine build complete." and nothing else
    # when there is none; anything it does build is refused here, though built with the right tools.
    done = subprocess.run(['make', '-C', str(build), 'all'], env=env, capture_output=True, text=True)
    lines = [line for line in done.stdout.splitlines() if line.strip() and not line.startswith(('version=', 'make'))]
    if done.returncode or lines != ['Wine build complete.']:
        raise ValueError(f"Wine's build tree had work left to do: run build_fex_engine.py wine first ({build}): " + ' | '.join(lines[:3])[:300])
    run('make', '-C', build, 'install-lib', 'prefix=' + str(dest), '-j4', env=env, stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT)
    for p in (dest/'bin').iterdir():
        if p.name not in ('wine', 'wineserver'):
            p.unlink()
    for name in ('share/man', 'share/applications', 'include'):
        shutil.rmtree(dest/name, ignore_errors=True)
    for p in (dest/'lib/wine').rglob('*'):
        if p.is_file() and p.suffix in ('.a', '.def'):
            p.unlink()


def builtin(path, toolchain, winebuild, strip=True):
    """Debugging data off, then Wine's mark; files that are not Windows programs are left as they are."""
    if strip and subprocess.run([str(toolchain/'bin/llvm-strip'), '--strip-debug', str(path)], capture_output=True).returncode:
        return False
    subprocess.run([str(winebuild), '--builtin', str(path)], capture_output=True)
    return True


def place_native(dest, deps):
    """Recall's own libraries beside Wine's, every reference to them by @rpath, and no path of the
    build machine left in any load command."""
    native = dest/NATIVE
    for name in DEPENDENCIES:
        shutil.copy2((deps/'lib'/name).resolve(strict=True), native/name)
        (native/name).chmod(0o755)
    files = sorted(p for p in dest.rglob('*') if macho(p))
    for p in files:
        if p.suffix == '.dylib':
            run('install_name_tool', '-id', '@rpath/' + p.name, p, stderr=subprocess.DEVNULL)
        needs_rpath = False
        for dep in links(p):
            if dep.startswith('@rpath/'):
                needs_rpath = True
            if dep.startswith(('/usr/lib/', '/System/Library/', '@rpath/', '@loader_path/', '@executable_path/')):
                continue
            if Path(dep).name not in DEPENDENCIES:
                raise ValueError(f'{p.relative_to(dest)} needs {dep}, which the engine does not carry')
            run('install_name_tool', '-change', dep, '@rpath/' + Path(dep).name, p, stderr=subprocess.DEVNULL)
            needs_rpath = True
        wanted = None
        if p.parent == native:
            wanted = '@loader_path/'
        elif p.parent == dest/'bin' and needs_rpath:
            wanted = '@loader_path/../' + NATIVE
        present = rpaths(p)
        for path in present:
            if not path.startswith('@'):
                run('install_name_tool', '-delete_rpath', path, p, stderr=subprocess.DEVNULL)
        if wanted and wanted not in present and wanted.rstrip('/') not in present and needs_rpath:
            run('install_name_tool', '-add_rpath', wanted, p, stderr=subprocess.DEVNULL)
        # Symbols a debugger needs name the build's object files by full path.
        run('/usr/bin/strip', '-S', '-x', p, stderr=subprocess.DEVNULL)
    return files


def development_paths(dest, private):
    """Files under bin and lib that name the build machine: any of PRIVATE, or a home folder that is
    not a known public build path."""
    found = []
    needles = [(str(value).encode(encoding), encoding) for value in private for encoding in ('utf-8', 'utf-16-le')]
    for p in sorted([*(dest/'bin').rglob('*'), *(dest/'lib').rglob('*')]):
        if not p.is_file() or p.is_symlink():
            continue
        data = p.read_bytes()
        bad = any(needle in data for needle, _ in needles)
        for encoding in ('utf-8', 'utf-16-le'):
            home = '/Users/'.encode(encoding)
            start = 0
            while not bad and (start := data.find(home, start)) >= 0:
                if not any(data.startswith(known.encode(encoding), start) for known in UPSTREAM_PATHS):
                    bad = True
                start += len(home)
        if bad:
            found.append(str(p.relative_to(dest)))
    return found


def sign(dest, files, identity, entitlements, timestamp):
    stamp = ['--timestamp'] if timestamp else ['--timestamp=none']
    loader = dest/LOADER_APP
    for p in files:
        if loader in p.parents:
            continue
        run('codesign', '--force', '--options', 'runtime', *stamp, '--sign', identity, p, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        run('codesign', '--verify', '--strict', p)
    if not (loader/'Contents/embedded.provisionprofile').is_file():
        raise ValueError("Wine's loader app has no provisioning profile (configure with PROVISIONING_PROFILE)")
    with tempfile.TemporaryDirectory() as folder:
        plist = Path(folder)/'entitlements.plist'
        plist.write_bytes(plistlib.dumps(entitlements))
        run('codesign', '--force', '--options', 'runtime', *stamp, '--sign', identity, '--entitlements', plist, loader,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    run('codesign', '--verify', '--strict', loader)
    # The game app for macOS Game Mode: the loader app again, as Overwatch (fex_game_app.py).
    fex_game_app.make(dest, identity, '' if timestamp else 'none')


def licences(dest, args):
    target = dest/'licenses'
    target.mkdir()
    shutil.copy2(args.wine_source/'COPYING.LIB', target/'Wine-LGPL-2.1')
    shutil.copy2(args.fex_source/'LICENSE', target/'FEX-MIT')
    for p in (ROOT/'licenses').iterdir():  # the project's own, and DXMT's, the DirectX headers', LLVM's and NVAPI's
        if p.is_file():
            shutil.copy2(p, target/p.name)
    for name in ('DXMT-LGPL-2.1', 'DXMT-LICENSE', 'DirectX-Headers-COPYING', 'LLVM-15-LICENSE.txt', 'NVAPI-MIT'):
        if not (target/name).exists():
            shutil.copy2(args.dxmt_licences/name, target/name)
    (target/'compiler-runtime').mkdir()
    shutil.copy2(args.toolchain/'LICENSE.TXT', target/'compiler-runtime/LLVM-MinGW-LICENSE.txt')
    for architecture in ('aarch64', 'i686'):
        shutil.copy2(args.toolchain/(architecture + '-w64-mingw32/share/mingw32/COPYING'),
                     target/('compiler-runtime/MinGW-' + architecture + '-COPYING'))
    shutil.copytree(args.deps/'licenses', target/'native', ignore=shutil.ignore_patterns('pkgconf'))  # a build tool, not shipped


def assemble(args):
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]{0,63}', args.version):
        raise ValueError('Invalid runtime version')
    dest = args.output/args.version
    archive = args.output/(args.version + '.tar.gz')
    if dest.exists() or archive.exists():
        raise ValueError('Use a new version; an existing artifact is never overwritten')
    args.output.mkdir(parents=True, exist_ok=True)
    # The same Apple tools and SDK as build_fex_engine.py, whatever this shell has selected.
    env = dict(os.environ, PATH=str(args.toolchain/'bin') + ':/usr/bin:/bin:/usr/sbin:/sbin',
               DEVELOPER_DIR='/Library/Developer/CommandLineTools',
               SDKROOT='/Library/Developer/CommandLineTools/SDKs/MacOSX26.5.sdk', MACOSX_DEPLOYMENT_TARGET='26.0')
    winebuild = args.wine_build/'tools/winebuild/winebuild'
    install_wine(args.wine_build, dest, env)
    windows = [p for folder in (WINDOWS, WINDOWS32) for p in sorted((dest/folder).iterdir()) if p.is_file()]
    with ThreadPoolExecutor(max_workers=6) as pool:
        stripped = sum(pool.map(lambda p: builtin(p, args.toolchain, winebuild), windows))
    for kind, name in FEX_WINDOWS.items():
        shutil.copy2(getattr(args, 'fex_' + kind)/name, dest/WINDOWS/name)
        builtin(dest/WINDOWS/name, args.toolchain, winebuild, strip=False)
    for name in FEX_NATIVE:
        shutil.copy2(args.fex_unixlib/name, dest/NATIVE/name)
    shutil.copy2(args.wine_build/'loader'/REUSE, dest/NATIVE/REUSE)
    shutil.copy2(args.wine_build/'dlls/msttsengine'/speech_helper.NAME, dest/NATIVE/speech_helper.NAME)
    for name in DXMT_WINDOWS:
        shutil.copy2(args.dxmt/'aarch64-windows'/name, dest/WINDOWS/name)
        builtin(dest/WINDOWS/name, args.toolchain, winebuild, strip=False)
    shutil.copy2(args.dxmt/'aarch64-unix/winemetal.so', dest/NATIVE/'winemetal.so')
    # NVIDIA's NGX loader loads only a signed core DLL; signing follows winebuild --builtin.
    nvngx = dest/WINDOWS/'nvngx.dll'
    if args.nvngx_signing:
        sign_pe.sign(args.nvngx_signing, nvngx, nvngx)
        if not sign_pe.check(nvngx, args.nvngx_signing):
            raise ValueError('nvngx.dll signature check failed')
    files = place_native(dest, args.deps)
    # The loader finds the library beside Wine's own, from its app and from the game app made of it
    # (lib/wine/game-mode/<name>.app): without it macOS refuses to start either.
    loader = dest/LOADER_APP/'Contents/MacOS/wine'
    if '@rpath/' + REUSE not in links(loader) or not {'@executable_path/../../..', '@executable_path/../../../../aarch64-unix'} <= set(rpaths(loader)):
        raise ValueError(f"Wine's loader does not link {REUSE} by both of its paths: build Wine with build_fex_engine.py")
    private = [ROOT, args.wine_build, args.wine_source, args.deps, '/opt/homebrew/']
    named = development_paths(dest, private)
    if named and not args.allow_development_paths:
        raise ValueError(f'{len(named)} files name the build machine, for example: ' + ', '.join(named[:8]))
    entitlements = plistlib.loads((args.wine_source/'loader/wine_arm64_entitlements.plist').read_bytes())
    entitlements.update({name: True for name in HARDENED})
    sign(dest, files, args.identity, entitlements, not args.no_timestamp)
    (dest/'config').mkdir()
    shutil.copy2(ROOT/'config/dxmt-source60-1200.conf', dest/'config/dxmt.conf')
    licences(dest, args)
    listed = {}
    for p in sorted(dest.rglob('*')):
        if p.is_symlink():
            if not p.resolve().is_relative_to(dest.resolve()):
                raise ValueError('Runtime symlink escapes payload')
            listed[str(p.relative_to(dest))] = {'symlink': os.readlink(p)}
        elif p.is_file():
            listed[str(p.relative_to(dest))] = {'sha256': sha(p), 'bytes': p.stat().st_size}
    native = sorted(p for p in dest.rglob('*') if macho(p))
    newest = max(minimum_macos(p) for p in native)

    # What a working engine cannot lack. A Wine built without its patches (git can skip them, see
    # build_fex_engine.py) still builds and packs: it has no media library and no msync.
    absent = [name for name in REQUIRED if name not in listed]
    if absent:
        raise ValueError('The engine lacks ' + ', '.join(absent) + ': were the Wine patches applied?')
    if b'WINEMSYNC' not in (dest/NATIVE/'ntdll.so').read_bytes():
        raise ValueError("The engine's ntdll.so has no msync: were the Wine patches applied?")

    def revision(source):
        # A source unpacked from an archive has no revision of its own; never the enclosing repository's.
        env = dict(os.environ, GIT_CEILING_DIRECTORIES=str(source.resolve().parent))
        result = subprocess.run(['git', '-C', str(source), 'rev-parse', 'HEAD'], env=env, capture_output=True, text=True)
        return result.stdout.strip() if result.returncode == 0 else 'unpacked archive'
    sources = {'wine': revision(args.wine_source), 'fex': revision(args.fex_source),
               'dxmt': {name: listed[WINDOWS + '/' + name]['sha256'] for name in DXMT_WINDOWS}}
    if args.build_record:
        # build_fex_engine.py's record: the archives, patches and revisions this engine was built from.
        sources['recipe'] = json.loads(args.build_record.read_text())
    manifest = {'schema': 1, 'version': args.version, 'engine': 'fex', 'minimum_macos': f'{newest[0]}.{newest[1]}', 'files': listed,
                'sources': sources,
                'native_dependency_inputs': {name: sha(dest/NATIVE/name) for name in DEPENDENCIES},
                'nvngx_signed': bool(args.nvngx_signing), 'timestamped': not args.no_timestamp,
                'development_path_scan_passed': not named,
                'status': 'Recall 2.0 Preview candidate; release review and QA still required'}
    (dest/'runtime.json').write_text(json.dumps(manifest, indent=2, sort_keys=True) + '\n')
    with tarfile.open(archive, 'w:gz', compresslevel=6) as tar:
        for p in sorted(dest.rglob('*')):
            if p.is_dir() and not p.is_symlink():
                continue
            tar.add(p, arcname=str(p.relative_to(dest)), recursive=False)
    record = {'version': args.version, 'engine': 'fex', 'archive_sha256': sha(archive), 'archive_bytes': archive.stat().st_size,
              'unpacked_file_bytes': sum(v.get('bytes', 0) for v in listed.values()), 'files': len(listed),
              'signed_native_components': len(native), 'windows_files_stripped': stripped,
              'minimum_macos': manifest['minimum_macos'], 'development_path_scan_passed': not named,
              'files_naming_the_build_machine': len(named), 'timestamped': not args.no_timestamp}
    (args.output/(args.version + '.tar.json')).write_text(json.dumps(record, indent=2) + '\n')
    return record


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--version', required=True, help='for example fex-20261213.1')
    parser.add_argument('--output', type=Path, required=True, help='folder for <version>/ and <version>.tar.gz')
    parser.add_argument('--wine-build', type=Path, required=True)
    parser.add_argument('--wine-source', type=Path, required=True)
    parser.add_argument('--fex-source', type=Path, required=True)
    parser.add_argument('--fex-arm64ec', type=Path, required=True, help='folder holding libarm64ecfex.dll')
    parser.add_argument('--fex-aarch64', type=Path, required=True, help='folder holding libwow64fex.dll')
    parser.add_argument('--fex-unixlib', type=Path, required=True, help='folder holding libarm64ecfex.so and libwow64fex.so')
    parser.add_argument('--dxmt', type=Path, required=True, help="DXMT's install folder (aarch64-windows, aarch64-unix)")
    parser.add_argument('--dxmt-licences', type=Path, required=True, help="a folder holding DXMT's licence files")
    parser.add_argument('--deps', type=Path, required=True, help="Recall's arm64 native libraries (lib/, licenses/)")
    parser.add_argument('--toolchain', type=Path, required=True, help='the LLVM-MinGW the engine was built with')
    parser.add_argument('--nvngx-signing', type=Path, help="the certificate folder for DXMT's DLSS stand-in (scripts/sign_pe.py)")
    parser.add_argument('--identity', default=IDENTITY)
    parser.add_argument('--no-timestamp', action='store_true')
    parser.add_argument('--build-record', type=Path, help="build_fex_engine.py's fex-engine-build.json, kept in the engine's runtime.json")
    parser.add_argument('--allow-development-paths', action='store_true')
    arguments = parser.parse_args()
    for name in ('output', 'wine_build', 'wine_source', 'fex_source', 'fex_arm64ec', 'fex_aarch64', 'fex_unixlib', 'dxmt',
                 'dxmt_licences', 'deps', 'toolchain'):
        setattr(arguments, name, getattr(arguments, name).resolve())
    print(json.dumps(assemble(arguments), indent=2))

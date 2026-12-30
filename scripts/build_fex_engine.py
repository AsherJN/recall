#!/usr/bin/env python3
"""Build the FEX engine's parts from pinned inputs (Recall 2.0 Preview).

The FEX engine runs Overwatch without Rosetta: Wine 12 built for Apple silicon, FEX translating the
game's x86-64 and Battle.net's 32-bit x86 code, and DXMT for Direct3D 11 on Metal. This script builds
those parts in --workspace; scripts/assemble_fex_runtime.py then packs and signs the engine (the
command is printed at the end). Steps, each resumable, in this order (or `all`):

  deps   Recall's arm64 copies of the libraries Wine loads: GMP, Nettle, GnuTLS, FreeType, libinotify
         and SDL2, at the versions and options of today's engine, loaded by @rpath from beside Wine.
  wine   Wine 12.0-rc1 + patches/wine12-mac-port.patch (Alexander Theißen's Mac port, LGPL) +
         patches/wine12-recall.patch (Recall's changes, with pieces of CrossOver 26.3) +
         patches/wine-text-to-speech.patch (the Mac's voices for Windows programs; the Rosetta engine
         takes the same patch), configured for arm64ec, aarch64 and i386.
  fex    FEX-2612 + patches/fex-mac-port.patch (Alexander Theißen's macOS port, MIT) +
         patches/fex-recall.patch + patches/fex-buffer-recheck.patch + patches/fex-cache-full.patch.
         Builds libarm64ecfex.dll, libwow64fex.dll and their Mac-side helper.
  dxmt   DXMT as today's engine has it (scripts/build_portable_dxmt.py's source and patches) +
         patches/dxmt-arm64ec-build.patch + patches/dxmt-shader-list-growth.patch +
         patches/dxmt-fullscreen-query.patch + patches/dxmt-encoder-hold.patch +
         patches/dxmt-staging-blocks.patch + patches/dxmt-hookable-methods.patch +
         patches/dxmt-async-pipelines.patch (Marazro's) + patches/dxmt-default-dsv.patch,
         patches/dxmt-attachment-trim.patch and patches/dxmt-queue-shutdown.patch (jxyz2298's) +
         patches/dxmt-async-pipelines-waits.patch, as ARM64EC libraries and an arm64 winemetal.so.

Everything is compiled with the Command Line Tools and the macOS 26.5 SDK for macOS 26.0, and the
workspace's own path is mapped out of every file (-ffile-prefix-map), so nothing names the build
machine. Needed besides: LLVM-MinGW 20261117 (--llvm-mingw), LLVM 15.0.7 for arm64 (--llvm15; DXMT's
shader converter links it), and cmake, ninja, meson and bison on --tools. docs/fex-engine-inputs.json
lists every input with its address and hash.

Wine's loader is signed while Wine builds, with the entitlement that lets one process run Intel code
(com.apple.developer.cross-architecture-support). Apple grants it to a developer team, with a
provisioning profile: give --identity and --profile. Without them macOS will not start the loader.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tarfile
import tempfile

import build_portable_dependencies as dependencies
import build_portable_dxmt as dxmt_build
import speech_helper

ROOT = Path(__file__).resolve().parents[1]
INPUTS = {
    'wine-12.0-rc1.tar.xz': ('https://dl.winehq.org/wine/source/12.0/wine-12.0-rc1.tar.xz', '1ed95bd2335f6c8d576132bdb7b8c98db389085cf56d718ca875a8c3b2381508'),
    'gmp-6.3.0.tar.xz': ('https://ftp.gnu.org/gnu/gmp/gmp-6.3.0.tar.xz', 'a3c2b80201b89e68616f4ad30bc66aee4927c3ce50e33929ca819d5c43538898'),
    'freetype-2.13.3.tar.xz': ('https://download.savannah.gnu.org/releases/freetype/freetype-2.13.3.tar.xz', '0550350666d427c74daeb85d5ac7bb353acba5f76956395995311a9c6f063289'),
    **{name: dependencies.INPUTS[name] for name in ('pkgconf-2.5.1.tar.xz', 'nettle-3.10.2.tar.gz', 'gnutls-3.8.13.tar.xz',
                                                    'libinotify-20240724.tar.gz', 'SDL2-2.32.10.tar.gz')},
}
PATCHES = {
    'wine12-mac-port.patch': 'faf3e6fed2f4800322f933b2dcd8df3324685c0bdfd1c4f0980d05f244512430',
    'wine12-recall.patch': 'd1d0b32d5e00a72b875554f0c94f7d4596e67f2774d73f11be6c75c52ccbd95f',
    'wine-text-to-speech.patch': '31e32b40cb2adf1f96c832bff6ceda257fc886589f23992005cf430786073616',
    'fex-mac-port.patch': '9e93ad967fc93b53f5a23396828c1321ed53083cd62dbdbb4eb2cfd0548a09cd',
    'fex-recall.patch': '0b165f2307402341cf7f0332f25caaad312e5a4f776609365589f8762a959155',
    'fex-buffer-recheck.patch': 'c93521e6cbe9684854e18a5c2ec57e9ba7c4acce414a04dbf866677f82785cc0',
    'fex-cache-full.patch': '88b9ee7eca2e6c4f04a43b96a0be1beffdecbe2e050110dbe9995ae82eca5d59',
    'dxmt-arm64ec-build.patch': '6cecc6287d1f9c472cdfd61be04e93254f2442032cade3239e49d306e1cd9cbb',
    'dxmt-shader-list-growth.patch': 'e9bb39eef1a292ff055ea04e096df74c00e9c168461e2c911e47b822626def36',
    'dxmt-fullscreen-query.patch': 'c6bd2ae1cff2060ba6042ea073e0a9ea7cc70e07e4cdb9760c2bf64fcc48479e',
    'dxmt-encoder-hold.patch': '4d3756a925fb9203bfb1755337b9de73de30cf50040f617809e2bb4d6017325f',
    'dxmt-staging-blocks.patch': '58798c0a6b7440d21b72e2bc7ca5a6ec5422ae096912c082242b4a875b3fab9d',
    'dxmt-hookable-methods.patch': 'ce332612330544ad17da78a37f2a7af654ba9278b6c5f2f52d01eb383bcc38e4',
    'dxmt-async-pipelines.patch': 'ce6f7ebe1c62d4bb386a24c9ff69ca68616223f44cd88819e3dd612eade90734',
    'dxmt-default-dsv.patch': 'c5c880371c882a58716b089e616a4a14b1843ec5cad891eee104db41f67180ca',
    'dxmt-attachment-trim.patch': '6b78cb84991531cd8cddd47159dbad86087ded371b04c658f6a42ab401ba8f43',
    'dxmt-queue-shutdown.patch': 'a7bc29b14ac6c4b208afa040c886a2e1840e96acf8ad73a6805616a823dec750',
    'dxmt-async-pipelines-waits.patch': '21924f0145a971e59566e3d56af854fe2d631c83e8a56ac6a3d3cedf4c4f46ea',
}
FEX_URL = 'https://github.com/FEX-Emu/FEX'
FEX_BASE = '76adaa0f69d5534cd4d6978983d3a165ae39242c'  # the commit of the tag FEX-2612
# The submodules a Windows build of FEX uses; its tests, thunks and Linux allocator need the others.
FEX_SUBMODULES = {
    'External/fmt': 'c07e2aa4b130b4fd359a1c6455a5201b17af01fa',
    'External/range-v3': 'ca1388fb9da8e69314dda222dc7b139ca84e092f',
    'External/rpmalloc': 'ed227446afce6ff505b312bae1e10a3daaeeea39',
    'External/unordered_dense': '3234af2c03549bc85656bfd3a86993bf1cd8aef1',
    'External/vixl': '6561d40650885ad24fbd0aa0cdb20ccb4808d444',
    'External/xxhash': 'e626a72bc2321cd320e953a0ccf1584cad60f363',
    'External/zydis': '9bfadd6a55fc92dbd37fa3ba089bf8b36622df4f',
    'Source/Common/cpp-optparse': '9f94388a339fcbb0bc95c17768eb786c85988f6e',
}
SDK = '/Library/Developer/CommandLineTools/SDKs/MacOSX26.5.sdk'
# What every file calls the workspace, whatever folder it was built in.
MAPPED = '/recall-engine'
PAGEZERO = '0x170000000'
STEPS = ('deps', 'wine', 'fex', 'dxmt')


def sha(path):
    with path.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def run(arguments, cwd=None, env=None, log=None):
    arguments = [str(a) for a in arguments]
    if log is None:
        return subprocess.run(arguments, cwd=cwd, env=env, check=True)
    with log.open('a') as out:
        out.write('\n$ ' + ' '.join(arguments) + '\n')
        out.flush()
        result = subprocess.run(arguments, cwd=cwd, env=env, stdout=out, stderr=subprocess.STDOUT)
    if result.returncode:
        raise SystemExit(f'build_fex_engine.py: {arguments[0]} failed ({result.returncode}); see {log}')


def patch(name):
    path = ROOT / 'patches' / name
    if PATCHES[name] and sha(path) != PATCHES[name]:
        raise ValueError(f'patches/{name} is not the accepted one')
    return path


def git_apply(source, *arguments):
    """git apply in SOURCE, as outside any repository. An unpacked archive inside a repository's
    folder (this project's runtime/ is one) is otherwise treated as part of that repository, and git
    then skips every file of the patch and still answers that all went well."""
    env = dict(os.environ, GIT_CEILING_DIRECTORIES=str(source.parent))
    return subprocess.run(['git', 'apply', *[str(a) for a in arguments]], cwd=source, env=env, capture_output=True, text=True)


def apply_patch(source, path):
    """Apply a patch file, or accept a tree that already has it; then prove the tree has all of it."""
    if git_apply(source, '--check', path).returncode == 0:
        result = git_apply(source, '--whitespace=nowarn', path)
        if result.returncode:
            raise ValueError(f'{path.name} did not apply: {result.stderr.strip()[:400]}')
    applied = git_apply(source, '--reverse', '--check', '-v', path)
    if applied.returncode or 'Skipped patch' in applied.stderr + applied.stdout:
        raise ValueError(f'{path.name} is not applied in {source}: {(applied.stderr.strip() or "git skipped its files")[:400]}')


def apply_once(source, name):
    apply_patch(source, patch(name))


def apply_fex_patches(source, patches):
    """Recognize an existing FEX checkout even when a later patch edits an earlier hunk."""
    # Reconstruct each intermediate tree in a private Git index. Never undo patches in the
    # developer's checkout or assume that a marker proves the contents of the source files.
    with tempfile.TemporaryDirectory() as folder:
        env = dict(os.environ, GIT_INDEX_FILE=str(Path(folder) / 'index'))
        run(['git', 'read-tree', 'HEAD'], cwd=source, env=env)
        for count in range(len(patches) + 1):
            if subprocess.run(['git', 'diff', '--quiet', '--ignore-submodules', '--'], cwd=source, env=env).returncode == 0:
                for path in patches[count:]:
                    apply_patch(source, path)
                return
            if count < len(patches):
                run(['git', 'apply', '--cached', '--whitespace=nowarn', patches[count]], cwd=source, env=env)
    raise ValueError(f'{source} does not match the pinned FEX revision or its patches; use a clean workspace')


def fetch(work, name):
    url, expected = INPUTS[name]
    archive = work / 'downloads' / name
    archive.parent.mkdir(parents=True, exist_ok=True)
    if not archive.exists():
        part = Path(str(archive) + '.part')
        run(['/usr/bin/curl', '-fL', '--proto', '=https', '--proto-redir', '=https', '--retry', '2', '-o', part, url])
        part.rename(archive)
    if expected and sha(archive) != expected:
        raise ValueError('Input hash mismatch: ' + name)
    return archive


def extract(work, name, into):
    """The archive's one top folder, under INTO; returns it."""
    archive = fetch(work, name)
    folder = into / name.split('.tar.')[0]
    marker = into / (name + '.extracted')
    if not marker.exists():
        if folder.exists():
            shutil.rmtree(folder)
        into.mkdir(parents=True, exist_ok=True)
        with tarfile.open(archive) as tar:
            tar.extractall(into, filter='data')
        marker.write_text(sha(archive) + '\n')
    return folder


class Build:
    def __init__(self, args):
        self.work = args.workspace.resolve()
        if any(c.isspace() for c in str(self.work)):
            raise ValueError('The workspace path must not contain spaces (Autoconf); the engine itself may be installed anywhere')
        self.jobs = args.jobs
        self.mingw = args.llvm_mingw.resolve()
        self.llvm15 = args.llvm15.resolve()
        self.tools = [path.resolve() for path in args.tools]
        self.identity, self.profile = args.identity, args.profile.resolve() if args.profile else None
        self.metal_cache = args.metal_cache.resolve() if args.metal_cache else None
        self.logs = self.work / 'logs'
        self.logs.mkdir(parents=True, exist_ok=True)
        self.prefix = self.work / 'deps/prefix'
        self.map = f'-ffile-prefix-map={self.work}={MAPPED}'

    def environment(self, *first):
        """A clean environment: the pinned Apple tools and SDK, FIRST and --tools on PATH, no Homebrew."""
        path = [str(p) for p in (*first, *self.tools)] + ['/usr/bin', '/bin', '/usr/sbin', '/sbin']
        return {'PATH': ':'.join(path), 'HOME': os.environ.get('HOME', '/'), 'LANG': 'C', 'TMPDIR': os.environ.get('TMPDIR', '/tmp'),
                'DEVELOPER_DIR': '/Library/Developer/CommandLineTools', 'SDKROOT': SDK, 'MACOSX_DEPLOYMENT_TARGET': '26.0'}

    def drop_copied(self, build, record, source):
        """A build folder that came with a copy of another workspace still names that one. It would build
        the other's sources, and DXMT's would install over the other's files; the engine would then hold
        something else than its record says (December 22, 2026). Such a folder is made again."""
        if (build / record).exists() and str(source) not in (build / record).read_text(errors='replace'):
            print(f'{build} was configured for another workspace; it is made again', flush=True)
            shutil.rmtree(build)

    # deps -----------------------------------------------------------------------------------
    def deps(self):
        source = self.work / 'deps/src'
        env = self.environment(self.prefix / 'bin')
        env.update(CC='/usr/bin/clang -arch arm64', CXX='/usr/bin/clang++ -arch arm64', CFLAGS='-O2 -g0 ' + self.map,
                   LDFLAGS=f'-L{self.prefix}/lib', CPPFLAGS=f'-I{self.prefix}/include',
                   PKG_CONFIG_LIBDIR=str(self.prefix / 'lib/pkgconfig'), PKG_CONFIG_PATH='')
        common = ['--prefix=' + str(self.prefix), '--host=aarch64-apple-darwin', '--enable-shared', '--disable-static']
        gnutls = ['--disable-doc', '--disable-tests', '--disable-tools', '--disable-cxx', '--disable-nls', '--disable-libdane',
                  '--without-p11-kit', '--without-idn', '--without-tpm', '--without-tpm2', '--without-zlib', '--without-brotli',
                  '--without-zstd', '--with-included-libtasn1', '--with-included-unistring', '--with-system-priority-file=']
        components = [
            ('pkgconf', 'pkgconf-2.5.1.tar.xz', []),
            ('gmp', 'gmp-6.3.0.tar.xz', ['--disable-cxx']),
            ('nettle', 'nettle-3.10.2.tar.gz', ['--disable-documentation']),
            ('gnutls', 'gnutls-3.8.13.tar.xz', gnutls),
            # New SDKs expose fdclosedir only from macOS 26.4; the compatibility path keeps the 26.0 target.
            ('inotify', 'libinotify-20240724.tar.gz', ['ac_cv_func_fdclosedir=no']),
            ('sdl2', 'SDL2-2.32.10.tar.gz', dependencies.SDL2_OPTIONS),
            ('freetype', 'freetype-2.13.3.tar.xz', ['--without-harfbuzz', '--without-png', '--without-brotli', '--without-bzip2']),
        ]
        licenses = self.prefix / 'licenses'
        for name, archive, options in components:
            folder = extract(self.work, archive, source)
            done = self.work / 'deps' / (name + '.built')
            log = self.logs / f'deps-{name}.log'
            if not done.exists():
                # FreeType's configure is a wrapper that builds in its own folder; the others build beside it.
                directory = folder if name == 'freetype' else self.work / 'deps' / ('build-' + name)
                directory.mkdir(parents=True, exist_ok=True)
                if name == 'inotify':
                    shutil.copy2(folder / 'libinotify.sym', directory / 'libinotify.sym')  # its export list is read from the build folder
                run([folder / 'configure', *common, *options], cwd=directory, env=env, log=log)
                run(['make', f'-j{self.jobs}'], cwd=directory, env=env, log=log)
                run(['make', 'install'], cwd=directory, env=env, log=log)
                done.write_text('built\n')
            if name == 'pkgconf':
                env['PKG_CONFIG'] = str(self.prefix / 'bin/pkgconf')
            target = licenses / name
            target.mkdir(parents=True, exist_ok=True)
            notices = [p for p in folder.iterdir() if p.is_file() and p.name.startswith(('COPYING', 'LICENSE', 'AUTHORS', 'NOTICE'))]
            if name == 'freetype':
                notices = [folder / 'docs/FTL.TXT', folder / 'docs/GPLv2.TXT']
            for notice in notices:
                shutil.copy2(notice, target / notice.name)
            print('Built native library: ' + name, flush=True)

    # wine -----------------------------------------------------------------------------------
    def wine(self):
        if not self.identity or not self.profile:
            raise ValueError('The Wine step signs the loader as it builds: give --identity and --profile (see --help).')
        source = self.work / 'wine/source'
        names = ('wine12-mac-port.patch', 'wine12-recall.patch', 'wine-text-to-speech.patch')
        # The source is the archive plus exactly these patches. A tree that holds them cannot
        # be checked patch by patch (the second changes what the first wrote), so a record beside
        # it says which patches it was made from; when a patch has changed since, or there is no
        # record, the source is unpacked again and Wine builds from it.
        stamp = self.work / 'wine/source.patches'
        build = self.work / 'wine/build'
        wanted = json.dumps({name: sha(patch(name)) for name in names}, sort_keys=True) + '\n'
        if not source.exists() or not stamp.exists() or stamp.read_text() != wanted:
            stamp.unlink(missing_ok=True)
            if source.exists():
                shutil.rmtree(source)
            # The build tree of the earlier source goes with it. make would run configure again
            # for the new source, and that run keeps only what configure was given as arguments:
            # the cross compilers' path map, the loader's page zero and the libraries' @rpath
            # names come from the environment below, and Wine would be built without them.
            if build.exists():
                shutil.rmtree(build)
            (self.work / 'wine/wine-12.0-rc1.tar.xz.extracted').unlink(missing_ok=True)
            extract(self.work, 'wine-12.0-rc1.tar.xz', self.work / 'wine').rename(source)
            for name in names:
                apply_once(source, name)
            stamp.write_text(wanted)
        self.drop_copied(build, 'Makefile', source)
        build.mkdir(exist_ok=True)
        env = self.environment(self.mingw / 'bin')
        log = self.logs / 'wine.log'
        if not (build / 'Makefile').exists():
            prefix = self.prefix
            # pipe2 exists only in SDKs newer than macOS 26.0: a build that used it crashed ntdll there.
            env.update(ac_cv_func_pipe2='no', WINE_PAGEZERO_SIZE=PAGEZERO, CODESIGN_IDENTITY=self.identity,
                       PROVISIONING_PROFILE=str(self.profile), CC='/usr/bin/clang',
                       CFLAGS='-g -O2 ' + self.map, CROSSCFLAGS='-g -O2 ' + self.map,
                       GNUTLS_CFLAGS=f'-I{prefix}/include', GNUTLS_LIBS=f'-L{prefix}/lib -lgnutls',
                       FREETYPE_CFLAGS=f'-I{prefix}/include/freetype2', FREETYPE_LIBS=f'-L{prefix}/lib -lfreetype',
                       INOTIFY_CFLAGS=f'-I{prefix}/include', INOTIFY_LIBS=f'-L{prefix}/lib -linotify',
                       SDL2_CFLAGS=f'-I{prefix}/include/SDL2 -D_THREAD_SAFE', SDL2_LIBS=f'-L{prefix}/lib -lSDL2',
                       # Loaded from beside Wine's own libraries, where the assembler puts them.
                       ac_cv_lib_soname_SDL2='@rpath/libSDL2-2.0.0.dylib', ac_cv_lib_soname_freetype='@rpath/libfreetype.6.dylib',
                       ac_cv_lib_soname_gnutls='@rpath/libgnutls.30.dylib')
            run([source / 'configure', '--enable-archs=arm64ec,aarch64,i386', '--disable-tests', '--without-x', '--without-gstreamer',
                 '--without-vulkan'], cwd=build, env=env, log=log)
        # The loader links a small library of the patch's own (loader/reuse_mac.c: it gives memory the
        # Mac's allocator frees back to macOS in Wine's 4 KB page processes). Wine's makefiles build no
        # library of that kind, so it is built here, where the loader's link looks for it.
        # No -g: compiled and linked in one step, the object file sits in a temporary folder whose
        # name the linker keeps for debuggers and counts into the library's UUID, so every build
        # would differ. Without it the same source gives the same bytes (the packer strips debugging
        # data from every Mac binary anyway).
        reuse = build / 'loader/libwinereuse.dylib'
        reuse.parent.mkdir(exist_ok=True)
        run(['/usr/bin/clang', '-O2', self.map, '-Wall', '-Werror', '-dynamiclib', '-install_name', '@rpath/libwinereuse.dylib',
             '-o', reuse, source / 'loader/reuse_mac.c'], env=self.environment(), log=log)
        run(['make', f'-j{self.jobs}'], cwd=build, env=self.environment(self.mingw / 'bin'), log=log)
        # The program that speaks for msttsengine.so (scripts/speech_helper.py), beside it.
        speech_helper.build(source, build / 'dlls/msttsengine' / speech_helper.NAME, '26.0', self.map, self.environment())
        # make links the loader again only when its objects change, not when its link line does: a
        # tree built before the library existed keeps a loader without it.
        loader = build / 'loader/wine.app/Contents/MacOS/wine'
        if '@rpath/libwinereuse.dylib' not in subprocess.check_output(['otool', '-L', str(loader)], text=True):
            loader.unlink()
            run(['make', 'loader/wine.app/Contents/MacOS/wine'], cwd=build, env=self.environment(self.mingw / 'bin'), log=log)
            if '@rpath/libwinereuse.dylib' not in subprocess.check_output(['otool', '-L', str(loader)], text=True):
                raise ValueError("Wine's loader was linked without libwinereuse.dylib: were the Wine patches applied?")
        # What the build was made with, read back: a configure that ran again by itself (a changed
        # source under an existing build tree) drops this recipe's settings without a word.
        makefile = (build / 'Makefile').read_text()
        settings = {line.split(' = ', 1)[0]: line for line in makefile.splitlines()
                    if line.startswith(('aarch64_CFLAGS = ', 'arm64ec_CFLAGS = ', 'i386_CFLAGS = ', 'CFLAGS = ', 'WINELOADER_LDFLAGS = '))}
        config = (build / 'include/config.h').read_text()
        lost = [name for name in ('aarch64_CFLAGS', 'arm64ec_CFLAGS', 'i386_CFLAGS', 'CFLAGS') if self.map not in settings.get(name, '')]
        if f'-pagezero_size,{PAGEZERO}' not in settings.get('WINELOADER_LDFLAGS', ''):
            lost.append('WINELOADER_LDFLAGS')
        lost += [name for name in ('SDL2-2.0.0', 'freetype.6', 'gnutls.30') if f'"@rpath/lib{name}.dylib"' not in config]
        if lost:
            raise ValueError(f"Wine was built without this recipe's settings ({', '.join(lost)}): remove {build} and run the step again")
        print('Built Wine', flush=True)

    # fex ------------------------------------------------------------------------------------
    def fex_source(self):
        source = self.work / 'fex/src'
        if not source.exists():
            run(['git', 'clone', '--no-checkout', FEX_URL, source])
        if subprocess.check_output(['git', '-C', str(source), 'rev-parse', 'HEAD'], text=True).strip() != FEX_BASE:
            run(['git', '-C', source, 'checkout', '--detach', FEX_BASE])
        run(['git', '-C', source, 'submodule', 'update', '--init', *FEX_SUBMODULES])
        for path, commit in FEX_SUBMODULES.items():
            if subprocess.check_output(['git', '-C', str(source / path), 'rev-parse', 'HEAD'], text=True).strip() != commit:
                raise ValueError('FEX submodule identity mismatch: ' + path)
        apply_fex_patches(source, [patch('fex-mac-port.patch'), patch('fex-recall.patch'), patch('fex-buffer-recheck.patch'),
                                   patch('fex-cache-full.patch')])
        return source

    def fex(self):
        source = self.fex_source()
        fex = self.work / 'fex'
        flags = self.map
        for triple in ('arm64ec', 'aarch64'):
            build = fex / ('build-' + triple)
            env = self.environment(self.mingw / 'bin')
            log = self.logs / f'fex-{triple}.log'
            self.drop_copied(build, 'CMakeCache.txt', source)
            if not (build / 'build.ninja').exists():
                run(['cmake', '-S', source, '-B', build, '-G', 'Ninja', '-DCMAKE_BUILD_TYPE=Release',
                     f'-DCMAKE_TOOLCHAIN_FILE={source}/Data/CMake/toolchain_mingw.cmake', f'-DMINGW_TRIPLE={triple}-w64-mingw32',
                     '-DENABLE_LTO=False', '-DENABLE_ASSERTIONS=False', '-DENABLE_JEMALLOC_GLIBC_ALLOC=False', '-DBUILD_TESTING=False',
                     '-DTUNE_ARCH=generic', '-DTUNE_CPU=none', '-DRANGES_NATIVE=OFF', '-DENABLE_CCACHE=OFF',
                     f'-DCMAKE_C_FLAGS={flags}', f'-DCMAKE_CXX_FLAGS={flags}', f'-DCMAKE_ASM_FLAGS={flags}'], env=env, log=log)
            run(['cmake', '--build', build, f'-j{self.jobs}'], env=env, log=log)
        # The Mac-side helper of both translators: one C++ file, built with Apple's compiler.
        build = fex / 'build-unixlib'
        self.drop_copied(build, 'CMakeCache.txt', source)
        env = self.environment()
        log = self.logs / 'fex-unixlib.log'
        run(['cmake', '-S', source / 'Source/Windows/UnixLib', '-B', build, '-G', 'Ninja', '-DCMAKE_BUILD_TYPE=Release',
             '-DCMAKE_OSX_ARCHITECTURES=arm64', '-DCMAKE_OSX_DEPLOYMENT_TARGET=26.0', '-DCMAKE_CXX_COMPILER=/usr/bin/clang++',
             f'-DCMAKE_CXX_FLAGS={flags}'], env=env, log=log)
        run(['cmake', '--build', build], env=env, log=log)
        print('Built FEX', flush=True)

    # dxmt -----------------------------------------------------------------------------------
    def dxmt(self):
        work = self.work / 'dxmt'
        work.mkdir(exist_ok=True)
        # Prepared once per set of patches. build_portable_dxmt.py accepts a tree that already has a
        # patch, but a patch that grew (PR #96 added a hunk to dxmt-shader-pack.patch) can be neither
        # applied nor found there, and a marker that said only "prepared" kept building the old
        # sources (REC-157). The marker names every DXMT patch by hash; when one changed, the tree
        # goes back to DXMT's pinned commit, untracked files and all, and each patch is applied again.
        source, prepared = work / 'dxmt-source', work / 'dxmt-source.prepared'
        inputs = {path.name: sha(path) for path in sorted((ROOT / 'patches').glob('dxmt-*.patch'))}
        if self.dxmt_marker().get('inputs') != inputs:
            prepared.unlink(missing_ok=True)
            if (source / '.git').exists():
                run(['git', '-C', source, 'checkout', '--force', '--detach', dxmt_build.BASE])
                run(['git', '-C', source, 'clean', '-fdxq'])
                run(['git', '-C', source, 'submodule', 'foreach', '--recursive', 'git checkout --force -- . && git clean -fdxq'])
            _, applied = dxmt_build.prepare_source(work)
            # This engine's own, after the patches both engines share (the Rosetta engine is not rebuilt).
            own = ('dxmt-arm64ec-build.patch', 'dxmt-shader-list-growth.patch', 'dxmt-fullscreen-query.patch',
                   'dxmt-encoder-hold.patch', 'dxmt-staging-blocks.patch', 'dxmt-hookable-methods.patch',
                   'dxmt-async-pipelines.patch', 'dxmt-default-dsv.patch', 'dxmt-attachment-trim.patch',
                   'dxmt-queue-shutdown.patch', 'dxmt-async-pipelines-waits.patch')
            for name in own:
                apply_once(source, name)
            applied = {path.name: sha(path) for path in (*applied.values(), *(patch(name) for name in own))}
            prepared.write_text(json.dumps({'inputs': inputs, 'applied': applied}, indent=1, sort_keys=True) + '\n')
        wrapper = source / 'portable_metal.py'
        shutil.copy2(ROOT / 'scripts/portable_metal.py', wrapper)
        wrapper.chmod(0o755)
        build, install = work / 'build', work / 'install'
        env = self.environment(self.mingw / 'bin')
        if self.metal_cache:
            env['DXMT_METAL_CACHE'] = str(self.metal_cache)
        log = self.logs / 'dxmt.log'
        self.drop_copied(build, 'build.ninja', source)
        if not (build / 'build.ninja').exists():
            run(['meson', 'setup', build, source, '--cross-file', source / 'build-arm64ec.txt', '--buildtype=release', '--prefix', install,
                 '--strip', f'-Dnative_llvm_path={self.llvm15}', f'-Dwine_build_path={self.work}/wine/build', '-Denable_tests=false',
                 '-Denable_nvapi=true', '-Denable_nvngx=true', '-Denable_d3d12=false', f'-Dc_args={self.map}', f'-Dcpp_args={self.map}'],
                env=env, log=log)
        run(['meson', 'compile', '-C', build, '-j', self.jobs], env=env, log=log)
        run(['meson', 'install', '-C', build, '--no-rebuild'], env=env, log=log)
        print('Built DXMT', flush=True)

    def dxmt_marker(self):
        """What the DXMT source was last prepared from (dxmt()); empty before, or for a marker from before it named them."""
        try:
            return json.loads((self.work / 'dxmt' / 'dxmt-source.prepared').read_text())
        except (OSError, ValueError):
            return {}

    def record(self):
        proof = {'schema': 1, 'inputs': {name: {'url': url, 'sha256': sha(self.work / 'downloads' / name)} for name, (url, _) in INPUTS.items()
                                         if (self.work / 'downloads' / name).exists()},
                 'patches': {name: sha(ROOT / 'patches' / name) for name in PATCHES},
                 'fex': {'url': FEX_URL, 'commit': FEX_BASE, 'submodules': FEX_SUBMODULES},
                 'dxmt': {'base': dxmt_build.BASE, 'directx_headers': dxmt_build.HEADERS, 'nvapi_headers': dxmt_build.NVAPI,
                          'patches': self.dxmt_marker().get('applied', {})},
                 'sdk': SDK, 'deployment_target': '26.0', 'pagezero': PAGEZERO, 'mapped_as': MAPPED,
                 'llvm_mingw': self.mingw.name, 'llvm15': self.llvm15.name, 'metal_cache': 'used' if self.metal_cache else 'none'}
        (self.work / 'fex-engine-build.json').write_text(json.dumps(proof, indent=2) + '\n')


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('step', choices=(*STEPS, 'all'))
    parser.add_argument('--workspace', type=Path, required=True)
    parser.add_argument('--llvm-mingw', type=Path, required=True, help='LLVM-MinGW 20261117 (ucrt, macOS universal), unpacked')
    parser.add_argument('--llvm15', type=Path, required=True, help='clang+llvm-15.0.7-arm64-apple-darwin22.0, unpacked')
    parser.add_argument('--tools', type=Path, action='append', default=[], help='a folder with cmake, ninja, meson or bison; repeat as needed')
    parser.add_argument('--identity', help="the Developer ID Application identity Wine's loader is signed with")
    parser.add_argument('--profile', type=Path, help='the provisioning profile that carries the cross-architecture entitlement')
    parser.add_argument('--metal-cache', type=Path, help="compiled Metal shaders by input hash (scripts/portable_metal.py), for a Mac without Xcode's Metal toolchain")
    parser.add_argument('--jobs', type=int, default=4)
    args = parser.parse_args()
    try:
        build = Build(args)
        for step in (STEPS if args.step == 'all' else (args.step,)):
            getattr(build, step)()
        build.record()
    except ValueError as error:
        raise SystemExit(f'build_fex_engine.py: {error}')
    work = build.work
    print('\nTo pack and sign the engine:\n  python3 scripts/assemble_fex_runtime.py --version fex-YYYYMMDD.N --output <folder> \\\n'
          f'    --wine-build {work}/wine/build --wine-source {work}/wine/source --fex-source {work}/fex/src \\\n'
          f'    --fex-arm64ec {work}/fex/build-arm64ec/Bin --fex-aarch64 {work}/fex/build-aarch64/Bin --fex-unixlib {work}/fex/build-unixlib \\\n'
          f'    --dxmt {work}/dxmt/install --dxmt-licences <a folder with DXMT\'s licence files> --deps {work}/deps/prefix \\\n'
          f'    --toolchain {build.mingw} --nvngx-signing <certificate folder> --identity <Developer ID>')


if __name__ == '__main__':
    main()

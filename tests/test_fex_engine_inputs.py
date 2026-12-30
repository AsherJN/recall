#!/usr/bin/env python3
"""The FEX engine's pinned inputs (Recall 2.0 Preview): the build script, the patch files and the
published list of inputs must say the same thing. Nothing is downloaded or built."""
import hashlib
import json
import os
from pathlib import Path
import plistlib
import re
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
import build_fex_engine  # noqa: E402
import build_portable_dxmt  # noqa: E402
import build_portable_runtime  # noqa: E402
import fex_game_app  # noqa: E402

INPUTS = json.loads((ROOT / 'docs/fex-engine-inputs.json').read_text())
SOURCES = ROOT / 'docs/SOURCES.json'
if not SOURCES.exists():  # the engineering tree keeps it as docs/public-sources.json
    SOURCES = ROOT / 'docs/public-sources.json'


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


class FexEngineInputs(unittest.TestCase):
    def test_every_patch_is_the_pinned_one(self):
        for name, pinned in build_fex_engine.PATCHES.items():
            self.assertEqual(sha(ROOT / 'patches' / name), pinned, name)

    def test_every_input_has_an_https_address_and_a_hash(self):
        for name, (url, digest) in build_fex_engine.INPUTS.items():
            self.assertTrue(url.startswith('https://') and url.endswith(name), name)
            self.assertRegex(digest or '', r'^[0-9a-f]{64}$', name)

    def test_the_published_list_repeats_the_script(self):
        sources = INPUTS['sources']
        wine_url, wine_sha = build_fex_engine.INPUTS['wine-12.0-rc1.tar.xz']
        self.assertEqual((sources['wine']['url'], sources['wine']['sha256']), (wine_url, wine_sha))
        listed = {entry['patch']: entry['sha256'] for kind in ('wine', 'fex') for entry in sources[kind]['patches']}
        listed['patches/dxmt-arm64ec-build.patch'] = sources['dxmt']['arm64ec_build_patch_sha256']
        listed['patches/dxmt-shader-list-growth.patch'] = sources['dxmt']['shader_list_growth_patch_sha256']
        listed['patches/dxmt-fullscreen-query.patch'] = sources['dxmt']['fullscreen_query_patch_sha256']
        listed['patches/dxmt-encoder-hold.patch'] = sources['dxmt']['encoder_hold_patch_sha256']
        listed['patches/dxmt-staging-blocks.patch'] = sources['dxmt']['staging_blocks_patch_sha256']
        listed['patches/dxmt-hookable-methods.patch'] = sources['dxmt']['hookable_methods_patch_sha256']
        listed['patches/dxmt-async-pipelines.patch'] = sources['dxmt']['async_pipelines_patch_sha256']
        listed['patches/dxmt-default-dsv.patch'] = sources['dxmt']['default_dsv_patch_sha256']
        listed['patches/dxmt-attachment-trim.patch'] = sources['dxmt']['attachment_trim_patch_sha256']
        listed['patches/dxmt-queue-shutdown.patch'] = sources['dxmt']['queue_shutdown_patch_sha256']
        listed['patches/dxmt-async-pipelines-waits.patch'] = sources['dxmt']['async_pipelines_waits_patch_sha256']
        self.assertEqual(listed, {'patches/' + name: digest for name, digest in build_fex_engine.PATCHES.items()})
        self.assertEqual((sources['fex']['url'], sources['fex']['commit'], sources['fex']['submodules']),
                         (build_fex_engine.FEX_URL, build_fex_engine.FEX_BASE, build_fex_engine.FEX_SUBMODULES))
        self.assertEqual((sources['dxmt']['commit'], sources['dxmt']['directx_headers_commit'], sources['dxmt']['nvapi_headers_commit']),
                         (build_portable_dxmt.BASE, build_portable_dxmt.HEADERS, build_portable_dxmt.NVAPI))
        libraries = {name: {'url': url, 'sha256': digest} for name, (url, digest) in build_fex_engine.INPUTS.items()
                     if not name.startswith('wine-')}
        self.assertEqual(sources['native_libraries'], libraries)

    def test_the_source_list_names_the_same_patches(self):
        public = json.loads(SOURCES.read_text())['fex_engine']
        self.assertEqual(public['patches'], ['patches/' + name for name in build_fex_engine.PATCHES])
        for key in ('inputs', 'build', 'assemble'):
            self.assertTrue((ROOT / public[key]).is_file(), public[key])

    def test_no_patch_names_a_build_machine(self):
        for name in build_fex_engine.PATCHES:
            text = (ROOT / 'patches' / name).read_bytes()
            self.assertNotIn(b'/Users/', text, name)

    def test_every_patch_stays_under_the_repository_limit(self):
        for name in build_fex_engine.PATCHES:
            self.assertLess((ROOT / 'patches' / name).stat().st_size, 2 << 20, name)


class GameApp(unittest.TestCase):
    def test_wine_starts_overwatch_under_the_name_discord_knows(self):
        """Discord's game list has Overwatch only as overwatch.exe; Game Mode needs a real .app folder."""
        temp = tempfile.TemporaryDirectory(prefix='recall-game-app-')
        self.addCleanup(temp.cleanup)
        engine = Path(temp.name) / 'engine'
        app = engine / fex_game_app.LOADER_APP
        (app / 'Contents/MacOS').mkdir(parents=True)
        (app / 'Contents/Info.plist').write_bytes(plistlib.dumps(
            {'CFBundleIdentifier': 'test.wine', 'CFBundleExecutable': 'wine', 'CFBundlePackageType': 'APPL'}))
        (app / 'Contents/PkgInfo').write_text('APPL????')
        (app / 'Contents/embedded.provisionprofile').write_text('test')
        subprocess.run(['/usr/bin/clang', '-arch', 'arm64', '-x', 'c', '-', '-o', engine / fex_game_app.LOADER],
                       input=b'int main(void) { return 0; }', check=True)
        subprocess.run(['codesign', '--sign', '-', app], check=True, capture_output=True)
        fex_game_app.make(engine, '-', 'none')
        path, = re.findall(r'^\+.*"%s(/game-mode/%\.\*s[^"]*)"', (ROOT / 'patches/wine12-recall.patch').read_text(), re.M)
        started = Path(f'{engine}/lib/wine' + path.replace('%.*s', 'Overwatch'))
        self.assertTrue(os.access(started, os.X_OK))
        self.assertEqual(started.parents[2].name, 'Overwatch.exe')
        self.assertEqual(started.resolve().parents[2].name, 'Overwatch.app')
        started.parents[2].unlink()
        with self.assertRaises(FileNotFoundError):
            fex_game_app.check(engine)


class CopiedWorkspace(unittest.TestCase):
    """A copy of a workspace brings build folders that name the first one (absolute paths in Wine's Makefile,
    CMake's cache and Ninja's file). One of them built the other workspace's renderer into an engine."""

    def test_a_build_folder_of_another_workspace_is_made_again(self):
        with tempfile.TemporaryDirectory() as folder:
            first, copy = Path(folder) / 'runtime/fex-engine', Path(folder) / 'runtime/worktrees/branch/runtime/fex-engine'
            build = build_fex_engine.Build.__new__(build_fex_engine.Build)
            for named, kept in ((copy, True), (first, False)):
                made = copy / 'dxmt/build'
                made.mkdir(parents=True, exist_ok=True)
                (made / 'build.ninja').write_text(f'build d3d11.o: cc {named}/dxmt/dxmt-source/src/d3d11/d3d11.cpp\n')
                build.drop_copied(made, 'build.ninja', copy / 'dxmt/dxmt-source')
                self.assertEqual(made.exists(), kept, named)
            build.drop_copied(copy / 'dxmt/build', 'build.ninja', copy / 'dxmt/dxmt-source')  # none yet: nothing to do


class Patching(unittest.TestCase):
    """An unpacked archive inside a repository's folder: git skips every file of a patch there and
    reports success, which once built a Wine without any of its patches."""

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        repository = Path(self.folder.name).resolve() / 'project'
        self.source = repository / 'runtime/workspace/source'
        (self.source / 'dlls').mkdir(parents=True)
        (self.source / 'dlls/one.c').write_text('first\nsecond\n')
        subprocess.run(['git', 'init', '-q', str(repository)], check=True)
        self.patch = repository / 'change.patch'
        self.patch.write_text('diff --git a/dlls/one.c b/dlls/one.c\n--- a/dlls/one.c\n+++ b/dlls/one.c\n@@ -1,2 +1,2 @@\n first\n-second\n+changed\n'
                              'diff --git a/dlls/new.c b/dlls/new.c\nnew file mode 100644\n--- /dev/null\n+++ b/dlls/new.c\n@@ -0,0 +1 @@\n+new\n')

    def test_a_patch_applies_inside_a_repositorys_folder(self):
        plain = subprocess.run(['git', 'apply', '--check', '-v', str(self.patch)], cwd=self.source, capture_output=True, text=True)
        self.assertIn('Skipped patch', plain.stderr + plain.stdout, 'git no longer skips here: the guard may go')
        build_fex_engine.apply_patch(self.source, self.patch)
        self.assertEqual((self.source / 'dlls/one.c').read_text(), 'first\nchanged\n')
        self.assertEqual((self.source / 'dlls/new.c').read_text(), 'new\n')
        build_fex_engine.apply_patch(self.source, self.patch)  # already there: accepted, unchanged
        self.assertEqual((self.source / 'dlls/one.c').read_text(), 'first\nchanged\n')

    def test_fex_can_resume_after_overlapping_patches(self):
        def git(*args):
            return subprocess.check_output(['git', *args], cwd=self.source)
        git('init', '-q')
        git('add', 'dlls')
        git('-c', 'user.name=Test', '-c', 'user.email=test@example.org', 'commit', '--no-gpg-sign', '-qm', 'base')
        index = git('write-tree')
        patches = [self.patch]
        for before, after in [('changed', 'overlap'), ('overlap', 'final')]:
            path = self.patch.with_name(after + '.patch')
            path.write_text('diff --git a/dlls/one.c b/dlls/one.c\n--- a/dlls/one.c\n+++ b/dlls/one.c\n'
                            f'@@ -1,2 +1,2 @@\n first\n-{before}\n+{after}\n')
            patches.append(path)
        build_fex_engine.apply_fex_patches(self.source, patches[:2])
        build_fex_engine.apply_fex_patches(self.source, patches)
        build_fex_engine.apply_fex_patches(self.source, patches)
        self.assertEqual(git('write-tree'), index)
        self.assertEqual((self.source / 'dlls/one.c').read_text(), 'first\nfinal\n')
        (self.source / 'dlls/one.c').write_text('local edit\n')
        with self.assertRaisesRegex(ValueError, 'clean workspace'):
            build_fex_engine.apply_fex_patches(self.source, patches)
        self.assertEqual((self.source / 'dlls/one.c').read_text(), 'local edit\n')

    def test_a_patch_that_does_not_fit_is_refused(self):
        (self.source / 'dlls/one.c').write_text('something else\n')
        with self.assertRaisesRegex(ValueError, 'is not applied'):
            build_fex_engine.apply_patch(self.source, self.patch)

    def test_the_rosetta_engines_build_applies_the_same_way(self):
        build_portable_runtime.apply_once(self.source, self.patch)
        self.assertEqual((self.source / 'dlls/one.c').read_text(), 'first\nchanged\n')
        self.assertTrue((self.source / 'dlls/new.c').is_file())


if __name__ == '__main__':
    unittest.main()

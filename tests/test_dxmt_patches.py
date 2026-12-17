"""DXMT patch order, source preparation and build receipt. No checkout or toolchain needed."""
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
import build_portable_dxmt as dxmt
import renderer_settings


class DXMTPatches(unittest.TestCase):
    def test_fresh_no_checkout_clone_materializes_the_base_even_if_head_is_pinned(self):
        with tempfile.TemporaryDirectory() as folder:
            work = Path(folder)
            ids = [dxmt.BASE, dxmt.HEADERS, dxmt.NVAPI]
            with mock.patch.object(dxmt.subprocess, 'check_output', side_effect=ids), \
                 mock.patch.object(dxmt, 'run') as run, mock.patch.object(dxmt, 'apply_stack'):
                dxmt.prepare_source(work)
            run.assert_any_call('git', '-C', work / 'dxmt-source', 'checkout', '--detach', dxmt.BASE)

    def test_prepare_again_after_a_later_patch_rewrites_an_earlier_hunk(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder)
            layers = [source / 'one.patch', source / 'two.patch']
            for i, patch in enumerate(layers):
                patch.write_text(f'--- a/unit\n+++ b/unit\n@@ -1,3 +1,3 @@\n before\n-{i}\n+{i+1}\n after\n')
            for n in range(3):
                with self.subTest(applied=n):
                    (source / 'unit').write_text(f'before\n{n}\nafter\n')
                    dxmt.apply_stack(source, layers)
                    self.assertEqual((source / 'unit').read_text(), 'before\n2\nafter\n')

    def test_local_git_whitespace_policy_preserves_pinned_line_endings(self):
        config = {'GIT_CONFIG_COUNT': '1', 'GIT_CONFIG_KEY_0': 'apply.whitespace', 'GIT_CONFIG_VALUE_0': 'fix'}
        with tempfile.TemporaryDirectory() as folder, mock.patch.dict(os.environ, config):
            source = Path(folder)
            patch = source / 'crlf.patch'
            patch.write_bytes(b'--- /dev/null\n+++ b/header\n@@ -0,0 +1 @@\n+// original\r\n')
            dxmt.apply_stack(source, [patch])
            dxmt.apply_stack(source, [patch])
            self.assertEqual((source / 'header').read_bytes(), b'// original\r\n')

    def test_conflict_does_not_leave_an_earlier_layer_applied(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder)
            layers = [source / 'one.patch', source / 'two.patch']
            for patch, name in zip(layers, ('one', 'two')):
                patch.write_text(f'--- a/{name}\n+++ b/{name}\n@@ -1 +1 @@\n-old\n+new\n')
            (source / 'one').write_text('old\n')
            (source / 'two').write_text('local edit\n')
            with self.assertRaisesRegex(ValueError, 'Cannot apply DXMT patches'):
                dxmt.apply_stack(source, layers)
            self.assertEqual((source / 'one').read_text(), 'old\n')
            self.assertEqual((source / 'two').read_text(), 'local edit\n')

    def test_source_pins_order_swift_and_build_proof_agree(self):
        manifest = ROOT / 'docs/SOURCES.json'
        source = json.loads(manifest.read_text())['sources']['dxmt']
        expected = {source['patch']: source['patch_sha256']}
        for layer in source['additional_patches']:
            self.assertEqual(layer['applies_after'], next(reversed(expected)))
            self.assertNotIn(layer['patch'], expected)
            expected[layer['patch']] = layer['sha256']
        self.assertEqual(list(expected)[-2:], ['patches/dxmt-stream-output.patch', 'patches/dxmt-render-passes.patch'])
        for name, digest in expected.items():
            self.assertEqual(hashlib.sha256((ROOT / name).read_bytes()).hexdigest(), digest)
        names = [Path(p).name for p in expected]
        self.assertEqual(renderer_settings.build(), (source['commit'], names))
        self.assertIn(', '.join(names) + '.', renderer_settings.OUTPUT.read_text().splitlines()[1])
        with tempfile.TemporaryDirectory() as folder:
            work = Path(folder)
            (work / 'dxmt-source').mkdir()
            (work / dxmt.sign_pe.KEY).touch()
            (work / dxmt.sign_pe.LEAF).touch()
            ids = [source['commit'], source['directx_headers_commit'], source['nvapi_headers_commit']]
            with mock.patch.object(dxmt.subprocess, 'check_output', side_effect=ids), \
                 mock.patch.object(dxmt, 'run'), mock.patch.object(dxmt, 'apply_stack') as apply, \
                 mock.patch.object(dxmt.sign_pe, 'sign'), mock.patch.object(dxmt.sign_pe, 'check', return_value=True):
                dxmt.build(work, work, 1, signing=work)
            self.assertEqual(list(apply.call_args.args[1]), [ROOT / p for p in expected])
            proof = json.loads((work / 'dxmt-build-proof.json').read_text())
            self.assertEqual([proof[k] for k in ('base', 'headers', 'nvapi')], ids)
            self.assertEqual(proof['render_passes_patch_sha256'], expected['patches/dxmt-render-passes.patch'])
            self.assertCountEqual([v for k, v in proof.items() if k.endswith('patch_sha256')], expected.values())


if __name__ == '__main__':
    unittest.main()

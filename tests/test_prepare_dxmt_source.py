from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import build_portable_dxmt as builder
import derive_runtime
import renderer_settings


class DXMTSource(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix='dxmt-source-')
        self.addCleanup(temp.cleanup)
        self.work = Path(temp.name)
        self.source = self.work / 'dxmt-source'
        subprocess.run(['git', 'init', '-q', self.source], check=True)

    def patch(self, name, before, after):
        path = self.work / (after + '.patch')
        path.write_text(f'diff --git a/{name} b/{name}\n--- a/{name}\n+++ b/{name}\n'
                        f'@@ -1 +1 @@\n-{before}\n+{after}\n')
        return path

    def test_overlapping_patches_resume_and_repeat(self):
        target = self.source / 'target'
        target.write_text('original\n')
        patches = [self.patch('target', 'original', 'first'),
                   self.patch('target', 'first', 'second'),
                   self.patch('target', 'second', 'third')]
        builder.apply_patch_stack(self.source, patches[:2])
        self.assertEqual(target.read_text(), 'second\n')
        for _ in range(2):
            builder.apply_patch_stack(self.source, patches)
            self.assertEqual(target.read_text(), 'third\n')

    def test_conflict_does_not_overwrite_edits_or_leave_a_partial_stack(self):
        (self.source / 'one').write_text('original\n')
        (self.source / 'two').write_text('local edit\n')
        patches = [self.patch('one', 'original', 'first'), self.patch('two', 'original', 'second')]
        with self.assertRaises(ValueError):
            builder.apply_patch_stack(self.source, patches)
        self.assertEqual((self.source / 'one').read_text(), 'original\n')
        self.assertEqual((self.source / 'two').read_text(), 'local edit\n')

    def test_source_settings_and_build_proof_use_the_same_patches(self):
        commits = [builder.BASE, builder.HEADERS, builder.NVAPI]
        with mock.patch.object(subprocess, 'check_output', side_effect=commits), \
                mock.patch.object(builder, 'run'), mock.patch.object(builder, 'apply_patch_stack'):
            _, patches = builder.prepare_source(self.work)
        self.assertEqual(renderer_settings.build(), (builder.BASE, [p.name for p in patches.values()]))
        expected = {key: derive_runtime.sha(derive_runtime.ROOT / path)
                    for path, key in derive_runtime.ATTACHMENT_TRIM_PATCHES.items()}
        self.assertEqual(builder.patch_proof(patches), expected)

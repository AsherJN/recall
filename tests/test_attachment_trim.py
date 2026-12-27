import json
import os
from pathlib import Path
import runpy
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock

HERE = Path(__file__).resolve().parent
PATCH = HERE.parent / 'patches/dxmt-attachment-trim.patch'
HEADER = 'src/dxmt/dxmt_attachment_trim.hpp'


class AttachmentTrimTests(unittest.TestCase):
    def test_two_layouts_require_both_orders_and_preserve_late_writes(self):
        check = runpy.run_path(str(HERE / 'attachment_trim/verify.py'))['check_layouts']
        report = dict(mode='layouts', ok=True, checked_pixels=89 * 53 * 6 * 128)
        trace = 'DXMT trim 89x53 targets=5 omit=0x{} binds=82 visibility=0\n'
        for order in ('wide', 'narrow'):
            parts = [f'BEGIN LAYOUT {i}\n' for i in range(128)]
            self.assertIsNone(check(order, False, report, ''.join(parts)))
            self.assertIn('Missing', check(order, True, report, ''.join(parts)))
            for i in range(48):
                parts[i] += trace.format('16' if order == 'wide' else '1e')
            parts[64] += trace.format('16')
            parts[65] += trace.format('16')
            self.assertIn('Missing', check(order, True, report, ''.join(parts)))
            parts[66] += trace.format('1e')
            self.assertIsNone(check(order, True, report, ''.join(parts)))
            with self.assertRaisesRegex(RuntimeError, 'Incomplete layout'):
                check(order, True, report, ''.join(parts[:-1]))
            with self.assertRaisesRegex(RuntimeError, 'Unexpected layout'):
                check(order, True, report, ''.join(parts) + trace.format('16') * 2)
            with self.assertRaisesRegex(RuntimeError, 'Unsafe layout'):
                check(order, True, report, ''.join(parts) + trace.format('1e'))

    def test_eight_slot_mask_coverage(self):
        verify = runpy.run_path(str(HERE / 'attachment_trim/verify.py'))
        check = verify['check_masks']
        for layout in ('depth', 'no-depth'):
            depth = int(layout == 'depth')
            for draws in (1, 2):
                args = ('masks', '2', layout, str(draws))
                report = dict(mode='masks', ok=True, depth=depth, draws=draws, repetitions=2,
                              checked_pixels=37 * 23 * 8 * 256 * 2)
                first, second = 'BEGIN MASK SWEEP 1\n', 'BEGIN MASK SWEEP 2\n'
                trace = 'DXMT trim 37x23 targets=8 omit=0x{:02x} binds=1 visibility=0\n'
                hits = {(8, i, 0): 1 for i in range(1, 255 + depth)}
                log = first + ''.join(trace.format(i) for _, i, _ in hits) + second
                self.assertIsNone(check(args, True, report, log, hits))
                self.assertIsNone(check(args, False, report, first + second, {}))
                self.assertIsNotNone(check(args, True, report, first + second, {}))
                with self.assertRaisesRegex(RuntimeError, 'Incomplete mask'):
                    check(args, True, dict(report, checked_pixels=1), log, hits)
                with self.assertRaisesRegex(RuntimeError, 'Unexpected mask'):
                    check(args, True, report, log, {(8, 255 + depth, 0): 1})
                if draws == 1:
                    hits.pop((8, 0x81, 0))
                    self.assertIsNotNone(check(args, True, report, log.replace(trace.format(0x81), ''), hits))
                else:
                    with self.assertRaises(RuntimeError):
                        check(args, True, report, log + trace.format(1), hits)

    def test_probe_retries_only_missing_coverage(self):
        check = runpy.run_path(str(HERE / 'attachment_trim/verify.py'))['check']
        correct = '{"mode":"indirect","ok":true,"checked_pixels":2596896}'
        trace = 'DXMT trim 127x71 targets=6 omit=0x{} binds=2 visibility=0\n'
        observed = trace.format('35') + trace.format('1f')

        def simulate(logs, expected_calls, failure=None, report=correct):
            messages = iter(logs)

            def run(command, **kwargs):
                kwargs['stderr'].write(next(messages).encode())
                return subprocess.CompletedProcess(command, 0, report)

            with tempfile.TemporaryDirectory() as tmp, mock.patch('subprocess.run', side_effect=run) as process, \
                    mock.patch('builtins.print'):
                args = ('wine', 'probe', Path(tmp), True, 'indirect')
                if failure:
                    with self.assertRaisesRegex(RuntimeError, failure):
                        check(*args)
                else:
                    check(*args)
                self.assertEqual(process.call_count, expected_calls)
                self.assertEqual(process.call_args_list[0].args[0][2:], ['indirect'])
                if expected_calls == 2:
                    self.assertEqual(process.call_args_list[1].args[0][2:], ['indirect', 'paced'])

        simulate([observed], 1)
        simulate(['', observed], 2)
        simulate(['', ''], 2, 'Missing indirect')
        simulate([trace.format('30')], 1, 'Unexpected indirect')
        simulate([observed * 17], 1, 'Unexpected indirect')
        simulate(['Metal API Validation Failed'], 1, 'Validation Failed')
        simulate(['GPU fault'], 1, 'GPU fault')
        simulate([''], 1, 'Incomplete pixel checks', correct.replace('true', 'false'))
        simulate([observed], 1, 'Incomplete', correct.replace('2596896', '1'))
        simulate([observed], 1, 'Incomplete', correct.replace('indirect', 'deferred'))

    def test_benchmark_pairs_each_run_before_taking_the_median(self):
        bench = runpy.run_path(str(HERE / 'attachment_trim/benchmark.py'))
        args = SimpleNamespace(wine='wine', probe='probe', height=256, frames=650, warmup=180, draws=256,
                               fill='noise', passes=8, pipelines=32, rounds=3)
        times = {'off': iter([100, 200, 300]), 'on': iter([60, 220, 240]), 'manual': iter([55, 215, 230])}
        overrides = {}
        log = b''

        def execute(command, cwd, env, stderr, **kwargs):
            self.assertEqual(env['DXMT_CONFIG'], '')
            for key in ('DXMT_TRIM_TRACE', 'MTL_DEBUG_LAYER', 'DXMT_BENCH_LABELS'):
                self.assertNotIn(key, env)
            name, value = (cwd / env['DXMT_CONFIG_FILE']).read_text().strip().split(' = ')
            self.assertEqual(name, 'd3d11.trimUnusedRenderTargets')
            arm = 'manual' if command[2] == 'manual' else {'True': 'on', 'False': 'off'}[value]
            stderr.write(log)
            row = dict(mode=command[2], width=455, height=256, frames=650, warmup=180, draws=256,
                       passes=8, pipeline_cycle=32, fill='noise', gpu_mean_us=next(times[arm], 50))
            row.update(overrides)
            return subprocess.CompletedProcess(command, 0, json.dumps(row))

        with tempfile.TemporaryDirectory() as tmp, mock.patch('subprocess.run', side_effect=execute), \
                mock.patch.dict(os.environ, DXMT_CONFIG='ignored', DXMT_TRIM_TRACE='1', MTL_DEBUG_LAYER='1',
                                DXMT_BENCH_LABELS='1'):
            summary = bench['compare'](args, Path(tmp), 'trim')
            # A ratio of medians would report a 10% loss for these same trials.
            self.assertAlmostEqual(summary['median_paired_time_saved_pct'], 20)
            self.assertEqual(summary['median_gpu_us'], {'off': 200, 'on': 220, 'manual': 215})
            for field, value in [('pipeline_cycle', 2), ('gpu_mean_us', 0), ('gpu_mean_us', float('nan'))]:
                overrides = {field: value}
                with self.assertRaises(RuntimeError):
                    bench['run'](args, Path(tmp), 'trim', True)
            overrides = {}
            log = b'Command buffer execution failed'
            with self.assertRaises(RuntimeError):
                bench['run'](args, Path(tmp), 'trim', True)

    def test_attachment_decisions(self):
        with tempfile.TemporaryDirectory(prefix='attachment-trim-') as tmp:
            work = Path(tmp).resolve()
            subprocess.run(['git', 'apply', '--include=' + HEADER, str(PATCH)], cwd=work, check=True,
                           env=dict(os.environ, GIT_CEILING_DIRECTORIES=str(work.parent)))
            headers = (work / HEADER).parent
            for dependency in ('Metal.hpp', 'dxmt_texture.hpp'):
                (headers / dependency).touch()
            binary = work / 'harness'
            subprocess.run(['/usr/bin/clang++', '-std=c++20', '-Wall', '-Wextra', '-Werror',
                            '-I', headers, HERE / 'attachment_trim/harness.cpp', '-o', binary],
                           check=True, timeout=60)
            subprocess.run([binary], check=True, timeout=10)


if __name__ == '__main__':
    unittest.main()

#!/usr/bin/env python3
"""Compare GPU times with trimming off and on. Run verify.py first."""
import argparse
import json
import math
import os
from pathlib import Path
import re
import statistics
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[2]
REFERENCES = {'trim': 'manual', 'masked': 'masked-manual', 'depth': 'depth-manual',
              'depth-ps': 'depth-ps-manual'}


def run(args, cwd, mode, enabled):
    # DXMT reads the setting only once per process.
    (cwd / 'dxmt.conf').write_text(f'd3d11.trimUnusedRenderTargets = {enabled}\n')
    env = dict(os.environ, DXMT_BENCH='1', DXMT_CONFIG='', DXMT_CONFIG_FILE='dxmt.conf')
    for key in ('MTL_DEBUG_LAYER', 'DXMT_TRIM_TRACE', 'DXMT_BENCH_LABELS'):
        env.pop(key, None)
    command = [args.wine, args.probe, mode, args.height * 16 // 9, args.height, args.frames,
               args.warmup, args.draws, args.fill, args.passes, args.pipelines]
    # Wine can leave a pipe open in a background process after the probe exits.
    with tempfile.TemporaryFile(dir=cwd) as log:
        result = subprocess.run(list(map(str, command)), cwd=cwd, env=env, stdout=subprocess.PIPE,
                                stderr=log, text=True, timeout=240)
        log.seek(0)
        diagnostics = log.read().decode(errors='replace')
        if result.returncode or re.search(r'failed assertion|Metal API Validation Failed|'
                                          r'Command buffer execution failed|GPU hang|GPU fault', diagnostics, re.I):
            raise RuntimeError(result.stdout + diagnostics[-3000:])
    row = json.loads(result.stdout.splitlines()[-1])
    cycle = 1 if mode.startswith('depth') else min(args.draws - int(mode == 'mixed'), args.pipelines)
    expected = dict(mode=mode, frames=args.frames, warmup=args.warmup, passes=args.passes, draws=args.draws,
                    width=args.height * 16 // 9, height=args.height, fill=args.fill, pipeline_cycle=cycle)
    if any(row.get(k) != v for k, v in expected.items()):
        raise RuntimeError(f'Unexpected workload for {mode}. Rebuild the probe and check its arguments.')
    if not math.isfinite(row['gpu_mean_us']) or row['gpu_mean_us'] <= 0:
        raise RuntimeError(f'Invalid GPU timings for {mode}')
    return dict(row, enabled=enabled)


def compare(args, cwd, mode):
    cases = [('off', mode, False), ('on', mode, True)]
    if mode in REFERENCES:
        cases.append(('manual', REFERENCES[mode], True))
    trials = []
    for i in range(args.rounds):
        # Starting each round with the same case can bias results as the GPU warms.
        first = (i // 2) % len(cases)
        order = cases[first:] + cases[:first]
        if i % 2:
            order.reverse()
        trials.append({arm: run(args, cwd, test, enabled) for arm, test, enabled in order})
    us = {arm: statistics.median(t[arm]['gpu_mean_us'] for t in trials) for arm, _, _ in cases}
    reduction = statistics.median(100 * (1 - t['on']['gpu_mean_us'] / t['off']['gpu_mean_us'])
                                  for t in trials)
    return {'mode': mode, 'median_gpu_us': us, 'median_paired_time_saved_pct': reduction,
            'trials': trials}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--wine', default='wine')
    parser.add_argument('--probe', type=Path, default=ROOT / 'runtime/attachment-trim/trim-probe.exe')
    parser.add_argument('--height', type=int, default=1080, help='16:9, e.g. 1080, 1440 or 2160')
    parser.add_argument('--draws', type=int, default=16)
    parser.add_argument('--passes', type=int, choices=range(1, 17), default=1,
                        help='Separate color passes per frame, alternating depth views')
    parser.add_argument('--pipelines', type=int, default=2,
                        help='Cycle through 2–64 different color shaders per pass')
    parser.add_argument('--frames', type=int, default=700)
    parser.add_argument('--warmup', type=int, default=150)
    parser.add_argument('--rounds', type=int, default=6)
    parser.add_argument('--fill', choices=('noise', 'checker', 'clear'), default='noise')
    parser.add_argument('--modes', nargs='+', choices=(*REFERENCES, 'no-depth', 'full', 'mixed', 'clear'))
    args = parser.parse_args()
    if not args.modes:
        args.modes = ['trim', 'masked', 'full', 'mixed', 'clear']
        if args.passes == 1 and args.pipelines == 2:
            args.modes.insert(2, 'depth')
    if not (1 <= args.draws <= args.height <= 2304 and 2 <= args.frames <= 1000
            and 1 <= args.warmup <= 1000 and args.rounds >= 2):
        parser.error('Check resolution, draws, frame counts and rounds against the probe limits.')
    if 'mixed' in args.modes and args.draws < 2:
        parser.error('mixed requires at least two draws')
    if not 2 <= args.pipelines <= 64:
        parser.error('Use 2–64 pipelines')
    if args.pipelines > 2 and (args.draws < args.pipelines + int('mixed' in args.modes)
                               or any(mode.startswith('depth') for mode in args.modes)):
        parser.error('Use color workloads with one draw per pipeline, plus a final draw for mixed')
    if args.passes > 1 and any(mode in ('depth', 'depth-ps', 'no-depth') for mode in args.modes):
        parser.error('Multiple passes require color workloads with depth. Use --modes trim masked full mixed clear.')
    if '/' in args.wine:
        args.wine = Path(args.wine).absolute()
    args.probe = args.probe.resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix='dxmt-trim-bench-') as tmp:
        for mode in args.modes:
            print(json.dumps(compare(args, Path(tmp), mode)), flush=True)


if __name__ == '__main__':
    main()

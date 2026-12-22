#!/usr/bin/env python3
"""Both engines on one installation, with the real engines (Recall 2.0 Preview, REC-153..155).

Nothing appears on screen: the worker is built without Wine's Mac driver (HEADLESS_WINE), and no
Battle.net or game is involved. In a new folder it installs one engine, prepares the Windows
environment, switches to the other engine and back, and after every step runs small Windows
programs (64-bit and 32-bit) on the engine in use. Then it switches there and straight back with
nothing run in between, as a player who changes their mind does, and runs the programs again:

- hello: threads, arithmetic, and which machine Windows reports (0x8664 under Rosetta, 0xaa64 on FEX);
- https: one HTTPS request (GnuTLS, the engine's own copy); skipped with --offline;
- endings: quit, an exit code, TerminateProcess and an access violation, each checked against the
  record the engine's ntdll leaves (WINE_EXIT_REPORT); and, kept running under the name
  Overwatch.exe, whether the worker sees a game in progress and can stop it;
- with --dlss-probe (DXMT's dxmt-nvngx-probe.exe, built by scripts/build_portable_dxmt.py), DLSS on
  MetalFX off-screen with the launch's MetalFX environment.

It also checks what a switch must keep: one Windows user folder, the engine recorded in state.json,
and a registry that names no engine's translator. Wine does not run inside the command sandbox.

  python3 tests/engines/run.py --fex <fex archive> --rosetta <rosetta archive> --output <new folder>
  python3 tests/engines/run.py --app <Recall.app> --output <new folder>      # the archives an app carries
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import time

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'scripts'))
from build_portable_setup import build as build_worker  # noqa: E402

MINGW = ROOT / 'runtime/toolchains/llvm-mingw-20251216-ucrt-macos-universal/bin'
PROGRAMS = {'hello': [], 'https': ['-lwinhttp'], 'endings': []}
CONTRACT = json.loads((ROOT / 'docs/candidate-parity-contract.json').read_text())
MACHINE = {'rosetta': '0x8664', 'fex': '0xaa64'}
ACCESS_VIOLATION = 0xC0000005


def sha(path):
    digest = hashlib.sha256()
    with open(path, 'rb') as f:
        for block in iter(lambda: f.read(1 << 20), b''):
            digest.update(block)
    return digest.hexdigest()


def engine_of(archive):
    with tarfile.open(archive) as tar:
        manifest = json.load(tar.extractfile('runtime.json'))
    return {'kind': manifest.get('engine', 'rosetta'), 'version': manifest['version'], 'archive': archive, 'sha256': sha(archive)}


class Check:
    def __init__(self, output):
        self.output, self.results, self.failed = output, [], 0
        self.root = output / 'Overwatch2Mac'
        self.home = output / 'home'
        self.home.mkdir()
        self.worker = output / 'ow2-setup'
        build_worker(self.worker, (ROOT / 'runtime/toolchains/libarchive-3.7.7').resolve(), defines=('HEADLESS_WINE=1',))
        self.programs = output / 'programs'
        self.programs.mkdir()
        for name, libraries in PROGRAMS.items():
            for arch, compiler in (('x64', 'x86_64-w64-mingw32-clang'), ('x86', 'i686-w64-mingw32-clang')):
                subprocess.run([str(MINGW / compiler), '-O1', str(Path(__file__).parent / (name + '.c')), *libraries,
                                '-o', str(self.programs / f'{name}-{arch}.exe')], check=True)

    def note(self, ok, what, detail=''):
        self.results.append({'ok': bool(ok), 'check': what, 'detail': detail})
        self.failed += not ok
        print(('ok    ' if ok else 'FAILED ') + what + (f': {detail}' if detail and not ok else ''), flush=True)

    def setup(self, command, *args):
        """The worker's events for one command; the last is its result or its error."""
        r = subprocess.run([str(self.worker), command, '--root', str(self.root), *map(str, args)], capture_output=True, text=True,
                           env=dict(os.environ, CFFIXED_USER_HOME=str(self.home)))
        events = [json.loads(line) for line in r.stdout.splitlines() if line.startswith('{')]
        return r.returncode, events

    def environment(self, engine, extra=None):
        path = self.root / 'runtimes' / engine['version']
        env = dict(CONTRACT['environment'], PATH='/usr/bin:/bin:/usr/sbin:/sbin', HOME=str(self.root / 'home'), TMPDIR=str(self.root / 'tmp'),
                   WINEPREFIX=str(self.root / 'environment'), WINEARCH='win64', WINESERVER=str(path / 'bin/wineserver'),
                   WINELOADER=str(path / 'bin/wine'), WINEDEBUG='-all', USER='player')
        if engine['kind'] == 'fex':
            for name in ('WINEESYNC', 'ROSETTA_ADVERTISE_AVX', 'CX_ACTIVE_GRAPHICS_BACKEND', 'CX_GRAPHICS_BACKEND'):
                env.pop(name, None)
            env.update(USER='crossover', FEX_HARDWARE_TSO_STAY_ON='1', FEX_DISKCACHE='1')
        else:
            env['CX_APPLEGPTK_LIBD3DSHARED_PATH'] = str(path / 'lib/external/libd3dshared.dylib')
        env.update(extra or {})
        env['WINEDLLOVERRIDES'] = env['WINEDLLOVERRIDES'] + ';winemac.drv=d'
        return env, path

    def wine(self, engine, arguments, extra=None, timeout=180):
        env, path = self.environment(engine, extra)
        try:
            r = subprocess.run([str(path / 'bin/wine'), *map(str, arguments)], env=env, capture_output=True, timeout=timeout,
                               stdin=subprocess.DEVNULL)
            return r.returncode, r.stdout.decode(errors='replace')
        except subprocess.TimeoutExpired:
            return 'timeout', ''

    def stop(self, engine):
        env, path = self.environment(engine)
        subprocess.run([str(path / 'bin/wineserver'), '-k'], env=env, capture_output=True, timeout=60)
        time.sleep(1)

    def programs_run(self, engine, offline):
        kind = engine['kind']
        for arch in ('x64', 'x86'):
            code, out = self.wine(engine, [self.programs / f'hello-{arch}.exe'])
            self.note(code == 0 and f'native_machine={MACHINE[kind]}' in out and 'counter=4000000' in out,
                      f'{kind}: hello {arch} runs and sees machine {MACHINE[kind]}', out.strip()[-200:] or str(code))
            if not offline:
                code, out = self.wine(engine, [self.programs / f'https-{arch}.exe'])
                self.note(code == 0 and 'status 200' in out, f'{kind}: https {arch}', out.strip()[-200:] or str(code))
        self.endings(engine)
        self.stop(engine)
        self.running_game(engine)

    def endings(self, engine):
        kind, folder = engine['kind'], self.output / 'exits'
        folder.mkdir(exist_ok=True)
        listed = {'WINE_EXIT_REPORT': str(folder), 'WINE_EXIT_REPORT_APPS': 'endings-x64.exe,endings-x86.exe'}
        for arch in ('x64', 'x86'):
            for how, status in (('quit', 0), ('code 3', 3), ('terminate 7', 7), ('crash', None)):
                for old in folder.glob('exit-*'):
                    old.unlink()
                self.wine(engine, [self.programs / f'endings-{arch}.exe', *how.split()], listed)
                records = [json.loads(p.read_text()) for p in folder.glob('exit-*.json')]
                record = records[0] if len(records) == 1 else {}
                if status is not None:
                    ok = record.get('status') == status and 'last_exception' not in record
                else:
                    exception = record.get('last_exception', {})
                    ok = (record.get('status', 0) >= 0x80000000 and exception.get('code') == ACCESS_VIOLATION and
                          exception.get('module') == f'endings-{arch}.exe' and exception.get('access') == 'write')
                self.note(ok, f'{kind}: exit record, {arch} {how}', json.dumps(records)[:300])
        for old in folder.glob('exit-*'):
            old.unlink()
        self.wine(engine, [self.programs / 'endings-x64.exe', 'crash'], dict(listed, WINE_EXIT_REPORT_APPS='Overwatch.exe'))
        self.note(not list(folder.glob('exit-*')), f'{kind}: a program that is not listed leaves no exit record')

    def running_game(self, engine):
        """A program named Overwatch.exe, started from the environment: the worker must see it as the
        game (the monitor's run record, the crash note and "Overwatch is running" all rest on that),
        refuse a switch while it runs, and end it with stop."""
        kind = engine['kind']
        game = self.root / 'environment/drive_c/Program Files/Stand-in/Overwatch.exe'
        game.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(self.programs / 'endings-x64.exe', game)
        env, path = self.environment(engine)
        process = subprocess.Popen([str(path / 'bin/wine'), 'C:\\Program Files\\Stand-in\\Overwatch.exe', 'wait', '60'], env=env,
                                   stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        other = self.other(engine)
        # The worker counts a process once Wine has named it and mapped it from the environment. A cold start on Rosetta
        # (a new wineserver, wineboot first) can take longer than the 2 s this check used to allow before asking for the
        # switch, which then went through (December 19, 2026). So wait for the worker's own view, then ask.
        listed, deadline, last = False, time.time() + 40, {}
        while not listed and time.time() < deadline and process.poll() is None:
            time.sleep(1)
            code, events = self.setup('session')
            listed = any(p.get('kind') == 'game' for e in events if e.get('stage') == 'session' for p in e.get('processes', []))
            last = events[-1] if events else {}
        self.note(listed, f'{kind}: the worker lists a running Overwatch.exe as the game', json.dumps(last))
        code, events = self.setup('switch-engine', '--to', other['kind'], '--archive', other['archive'], '--sha256', other['sha256'],
                                  '--version', other['version'])
        last = events[-1] if events else {}
        seen = code != 0 and (last.get('code') == 'session_running' or last.get('error') == 'session_running')
        self.note(seen, f'{kind}: the worker sees a running Overwatch.exe and refuses to switch', json.dumps(last))
        code, events = self.setup('stop', '--quiet', 1)
        try:
            process.wait(timeout=30)
            ended = True
        except subprocess.TimeoutExpired:
            process.kill()
            ended = False
        self.note(code == 0 and ended, f'{kind}: stop ends it', json.dumps(events[-1:]))
        shutil.rmtree(game.parent)
        time.sleep(1)

    def dlss(self, engine, probe):
        kind = engine['kind']
        code, events = self.setup('metalfx', '--enabled', 1, '--apply', 1)
        result = events[-1] if events else {}
        self.note(code == 0 and result.get('enabled') is True and result.get('nvngx') in ('kept', 'installed'),
                  f'{kind}: the worker sets MetalFX up', json.dumps(result))
        code, out = self.wine(engine, [probe], dict(CONTRACT['metalfx_environment'], DXMT_BENCH='1'), timeout=300)
        self.stop(engine)
        line = next((text for text in out.splitlines() if text.startswith('@@NVNGX ')), '')
        data = json.loads(line[8:]) if line else {}
        modes = data.get('modes', [])
        ok = (data.get('vendor_id') == '0x10de' and data.get('dlss_available') == 1 and len(modes) == 3 and 'error' not in data and
              all(abs(a - b) < 0.02 for mode in modes for a, b in zip(mode['output_center'], (0.687, 0.5, 0.312, 1.0))))
        self.note(ok, f'{kind}: DLSS on MetalFX off-screen, three modes, the expected picture', line[:400] or str(code))
        if ok:
            print('      upscale ms: ' + ', '.join(f"{mode['mode']} {mode['upscale_ms']:.2f}" for mode in modes))
        self.setup('metalfx', '--enabled', 0, '--apply', 1)

    def kept(self, engine, step):
        """What every step must leave: the engine in state.json, one Windows user, no translator named."""
        state = json.loads((self.root / 'state.json').read_text())
        self.note(state.get('engine') == engine['kind'] and state.get('active_runtime') == engine['version'] ==
                  state.get('prepared_runtime'), f'{step}: state.json says {engine["kind"]} {engine["version"]}', json.dumps(
                      {key: state.get(key) for key in ('engine', 'active_runtime', 'prepared_runtime', 'engine_runtimes')}))
        users = sorted(p.name for p in (self.root / 'environment/drive_c/users').iterdir() if p.name not in ('Public', 'Default'))
        self.note(users == ['crossover'], f'{step}: one Windows user folder', str(users))
        registry = (self.root / 'environment/system.reg').read_text(errors='replace').lower()
        self.note('libarm64ecfex' not in registry and 'libwow64fex' not in registry, f'{step}: the registry names no translator')
        # Wine's update queues the system files it can't replace while they are in use, for its next start. If the
        # other engine starts Wine next, it puts this engine's files over its own (kernel32, status c000007b).
        self.note('"pendingfilerenameoperations"=' not in registry, f'{step}: Wine has no system files queued for its next start')

    def switch(self, engine):
        began = time.time()
        code, events = self.setup('switch-engine', '--to', engine['kind'], '--archive', engine['archive'], '--sha256', engine['sha256'],
                                  '--version', engine['version'])
        result = events[-1] if events else {}
        self.note(code == 0 and result.get('stage') == 'engine_switch_finished' and result.get('engine') == engine['kind'],
                  f'switch to {engine["kind"]} ({time.time() - began:.0f} s)', json.dumps(result))
        return code == 0


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--fex', type=Path, help='the FEX engine archive')
    parser.add_argument('--rosetta', type=Path, help='the Rosetta engine archive')
    parser.add_argument('--app', type=Path, help='take both archives from this Recall.app instead')
    parser.add_argument('--output', type=Path, required=True, help='a new folder for the installation and the results')
    parser.add_argument('--first', choices=('fex', 'rosetta'), default='fex', help='the engine the installation starts on')
    parser.add_argument('--dlss-probe', type=Path, help="DXMT's dxmt-nvngx-probe.exe (an x86-64 build, as the game is)")
    parser.add_argument('--offline', action='store_true', help='skip the HTTPS request')
    args = parser.parse_args()
    if args.app:
        resources = args.app.resolve() / 'Contents/Resources'
        pins = json.loads((resources / 'release.json').read_text())['engines']
        args.fex, args.rosetta = resources / pins['fex']['archive'], resources / pins['rosetta']['archive']
    if not args.fex or not args.rosetta:
        parser.error('give --app, or both --fex and --rosetta')
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=False)
    engines = {engine['kind']: engine for engine in (engine_of(args.fex.resolve()), engine_of(args.rosetta.resolve()))}
    if set(engines) != {'fex', 'rosetta'}:
        parser.error('the two archives must be one FEX engine and one Rosetta engine')
    first, second = engines[args.first], engines['rosetta' if args.first == 'fex' else 'fex']
    check = Check(output)
    check.other = lambda engine: second if engine is first else first

    code, events = check.setup('install-runtime', '--archive', first['archive'], '--sha256', first['sha256'], '--version', first['version'])
    check.note(code == 0 and events and events[-1].get('stage') == 'runtime_ready', f'install {first["kind"]} engine {first["version"]}',
               json.dumps(events[-1:]))
    began = time.time()
    code, events = check.setup('prepare')
    check.note(code == 0 and events and events[-1].get('stage') == 'environment_ready',
               f'new Windows environment on {first["kind"]} ({time.time() - began:.0f} s)', json.dumps(events[-1:]))
    if check.failed:
        raise SystemExit('The installation could not be made; nothing else was run.')
    for step, engine in (('new installation', first), ('first switch', second), ('switch back', first)):
        if engine is not first or step == 'switch back':
            if not check.switch(engine):
                break
        check.kept(engine, step)
        check.programs_run(engine, args.offline)
        if args.dlss_probe:
            check.dlss(engine, args.dlss_probe.resolve())
    # A Windows program run after a switch applies what the update queued, so the steps above can't show what a
    # player sees who switches and goes straight back: there and back again with nothing run in between.
    for step, engine in (('straight there', second), ('straight back', first)):
        if not check.switch(engine):
            break
        check.kept(engine, step)
    else:
        check.programs_run(first, args.offline)
    code, events = check.setup('engines')
    listed = {entry['kind']: entry for entry in (events[-1].get('engines', []) if events else [])}
    check.note(all(listed.get(kind, {}).get('installed') for kind in engines) and listed.get(first['kind'], {}).get('in_use') is True,
               'the worker lists both engines installed, the first in use', json.dumps(listed))
    (output / 'result.json').write_text(json.dumps({'engines': {kind: {key: str(value) for key, value in engine.items()}
                                                                for kind, engine in engines.items()},
                                                    'failed': check.failed, 'checks': check.results}, indent=2) + '\n')
    print(f'{len(check.results) - check.failed} of {len(check.results)} checks passed; results in {output / "result.json"}')
    raise SystemExit(1 if check.failed else 0)


if __name__ == '__main__':
    main()

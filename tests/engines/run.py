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
- hooks: whether a Windows program can hook the engine's Direct3D methods, as the Korean build of
  Overwatch does (#104): none of them is ARM code, and a hook on CreateSwapChain runs;
- speech: Overwatch's text to speech (REC-178). The worker registers the Mac's voices, as each launch
  does, and the program speaks with them as the game does. The sound goes to memory and is measured,
  or to the Mac's output at volume 0: nothing is heard;
- starts: eight programs that start at the same moment, 20 times over; Wine 12.0-rc1's server could wait for one of
  them for good, and everything stood still (it took 3 rounds at most);
- leftovers: a program that sends more than its connection can take at once, as Overwatch does when a
  Workshop code is imported (#105): with 32 leftover sizes in a row it must not stop, and every byte
  must arrive;
- controllers: every kind of controller, simulated, on a copy of each engine at the end
  (tests/controllers/simulated.py, REC-185), read with the app's own check program with --app;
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
import re
import shutil
import subprocess
import sys
import tarfile
import time

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'scripts'))
from build_portable_setup import build as build_worker  # noqa: E402

MINGW = ROOT / 'runtime/toolchains/llvm-mingw-20251216-ucrt-macos-universal/bin'
PROGRAMS = {'hello': [], 'https': ['-lwinhttp'], 'endings': [], 'leftovers': ['-lws2_32'], 'starts': [], 'speech': ['-lole32', '-luuid', '-lsapi', '-lwinmm'],
            'hooks': ['-ld3d11', '-ldxgi', '-ldxguid', '-luuid']}
ONLY_64_BIT = ('hooks', 'starts')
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
                if arch == 'x86' and name in ONLY_64_BIT:
                    continue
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
        code, out = self.wine(engine, [self.programs / 'hooks-x64.exe'])
        self.note(code == 0 and ' arm 0' in out and 'hook ran' in out, f'{kind}: a program can hook Direct3D methods', out.strip()[-200:] or str(code))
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

    def speech(self, engine, new, whole):
        """The first time (NEW) the worker registers the voices; they then stay through every switch. WHOLE
        tries everything the game asks of a voice, otherwise one line is spoken."""
        kind, program = engine['kind'], self.programs / 'speech-x64.exe'
        line = 'Reinhardt, please swap. We need more healing on the point.'
        self.stop(engine)  # Wine saves its registry as its server ends, and the worker reads the file
        code, events = self.setup('speech', '--apply', 1)
        result = events[-1] if events else {}
        voices = result.get('voices', [])
        self.note(code == 0 and len(voices) > 2 and result.get('changed') is new and not {'failed', 'unavailable', 'registry'} & set(result),
                  f'{kind}: the worker {"registers" if new else "finds"} the Mac\'s voices', json.dumps(result))

        def say(place, speed=1, volume=100, rate=22050):
            code, out = self.wine(engine, [program, 'say', place, speed, volume, rate, line])
            found = re.search(r'sound ([\d.]+) s, peak ([\d.]+)', out)
            return (code == 0 and 'priority 0, result 0' in out and found is not None, *(map(float, found.groups()) if found else (0, 0)), out.strip()[-200:])
        ok, seconds, peak, out = say(0)
        self.note(ok and 1.5 < seconds < 6 and 0.2 < peak <= 1, f'{kind}: a line of chat is spoken', out)
        if whole and ok:
            code, out = self.wine(engine, [program, 'list'])
            names = [entry.split(' ', 1)[1] for entry in out.splitlines() if ' ' in entry]
            self.note(code == 0 and names[:len(voices)] == voices, f'{kind}: Windows programs find the voices in their order', out.strip()[-300:])
            fast, soft, last = say(0, speed=10), say(0, volume=50), say(len(voices) - 1, rate=48000)
            self.note(fast[0] and 2.4 < seconds / fast[1] < 3.6, f'{kind}: at speed 10 it takes a third of the time', fast[3])
            self.note(soft[0] and 0.4 < soft[2] / peak < 0.6, f'{kind}: at volume 50 it is half as loud', soft[3])
            self.note(last[0] and last[1] > 1 and last[2] > 0.2, f'{kind}: the last voice speaks, at 48,000 Hz', last[3])
            # Two lines each: the first also loads Windows' sound system, which the game has long done.
            code, out = self.wine(engine, [program, 'device', 2, 0, 1, line])
            done = re.findall(r'done in (\d+) ms', out)
            self.note(code == 0 and len(done) == 2 and seconds - 0.5 < int(done[1]) / 1000 < seconds + 1, f'{kind}: a line plays on the Mac\'s output for as long as it is', out.strip()[-300:])
            # What speech costs a busy thread of the same program: shown, not judged, as other programs on the Mac count too.
            code, out = self.wine(engine, [program, 'smooth', 2, 0, line])
            print('      longest hold-up of a busy thread: ' + ', '.join(f'{phase} {worst} ms' for phase, worst in
                  re.findall(r'^([\w ]+): .*?longest hold-up ([\d.]+) ms', out, re.M)), flush=True)
            # Overwatch asks for the status without a pause while more lines wait: that kept a processor busy.
            code, out = self.wine(engine, [program, 'ask', 0, line])
            listed = re.search(r'listed in (\d+) ms', out)
            asked = {int(pause): (int(ms), int(rate), float(answer)) for pause, ms, rate, answer in
                     re.findall(r'^pause (\d+) ms: asked \d+ times in (\d+) ms, (\d+) a second, an answer took ([\d.]+) ms', out, re.M)}
            self.note(code == 0 and listed is not None and int(listed[1]) < 2000, f'{kind}: the first use of a sound output is quick', out.strip()[-400:])
            self.note(code == 0 and 0 in asked and asked[0][1] < 200 and asked[0][0] < asked[50][0] + 150,
                      f'{kind}: a program that asks without a pause keeps no processor busy, and hears the end in time', out.strip()[-400:])
            self.note(code == 0 and 50 in asked and asked[50][2] < 1, f'{kind}: a program that pauses gets its answers at once', out.strip()[-400:])
            code, out = self.wine(engine, [program, 'stop', 2, 0, (line + ' ') * 40])
            stopped = re.findall(r'stopped in (\d+) ms: 0, then priority 0, result 0, ready in \d+ ms, done in (\d+) ms', out)
            self.note(code == 0 and len(stopped) == 2 and int(stopped[1][0]) < 500 and int(stopped[1][1]) < 4000, f'{kind}: a long text stops at once, and the voice speaks again', out.strip()[-300:])
        self.stop(engine)
        left = [row for row in subprocess.check_output(['/bin/ps', '-axo', 'comm='], text=True).splitlines() if row.startswith(str(self.root)) and row.endswith('/recall-speech')]
        self.note(not left, f'{kind}: the speaking program ends with the program it speaks for', str(left))

    def starts(self, engine):
        code, out = self.wine(engine, [self.programs / 'starts-x64.exe', 20, 8], timeout=90)
        self.note(code == 0 and 'all 20 rounds, 0 failed' in out, f'{engine["kind"]}: programs can start at the same moment', out.strip()[-200:] or str(code))
        self.stop(engine)

    def leftovers(self, engine):
        """The FEX engine of 2.0 and 2.1 stops at the first size of 13 beyond a multiple of 16 (REC-184)."""
        for arch in ('x64', 'x86'):
            code, out = self.wine(engine, [self.programs / f'leftovers-{arch}.exe'], timeout=60)
            self.note(code == 0 and 'sizes 32 wrong bytes 0' in out, f'{engine["kind"]}: a full connection takes the rest later, {arch}',
                      out.strip()[-200:] or str(code))
        self.stop(engine)

    def controllers(self, engine, program):
        """tests/controllers/simulated.py on this engine: one check for each kind of controller."""
        r = subprocess.run([sys.executable, str(ROOT / 'tests/controllers/simulated.py'), str(self.root / 'runtimes' / engine['version']),
                            *(['--check-program', str(program)] if program else [])],
                           env=dict(os.environ, TMPDIR=str(self.output)), capture_output=True, text=True)
        tried = re.findall(r'^(ok|FAILED) +(.+)((?:\n {9}.*)*)', r.stdout, re.M)
        for result, name, problems in tried:
            self.note(result == 'ok', f'{engine["kind"]}: controller {name}', ' '.join(problems.split())[:400])
        if not tried or (r.returncode and all(result == 'ok' for result, *_ in tried)):
            self.note(False, f'{engine["kind"]}: the simulated controllers', (r.stderr or r.stdout).strip()[-400:])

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
    controller_check = None
    if args.app:
        resources = args.app.resolve() / 'Contents/Resources'
        controller_check = resources / 'controller_check.exe'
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
        check.speech(engine, step == 'new installation', step != 'switch back')
        if step != 'switch back':
            check.leftovers(engine)
            check.starts(engine)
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
    for engine in (first, second):
        check.controllers(engine, controller_check)
    (output / 'result.json').write_text(json.dumps({'engines': {kind: {key: str(value) for key, value in engine.items()}
                                                                for kind, engine in engines.items()},
                                                    'failed': check.failed, 'checks': check.results}, indent=2) + '\n')
    print(f'{len(check.results) - check.failed} of {len(check.results)} checks passed; results in {output / "result.json"}')
    raise SystemExit(1 if check.failed else 0)


if __name__ == '__main__':
    main()

"""The two engines and the switch between them (Recall 2.0 Preview, REC-153; scripts/portable_engine.h).

No Wine and no game: each fixture engine's wine and wineserver are shell scripts that stand in for
the environment update, so the tests cover the worker's own part: which engine is in use, what a
switch changes and reports, what stays, and what happens when the update fails.
"""
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'scripts'))
from build_portable_setup import build

os.environ.setdefault('OW2_SETUP_TEST_DISPLAY_SCALE', '2')
os.environ.setdefault('OW2_SETUP_TEST_DISPLAY_REFRESH', '120')
os.environ.setdefault('OW2_SETUP_TEST_CHIP', 'Apple M1 Pro')

# Stands in for Wine: the environment update makes the registry files and notes which engine ran it;
# an engine whose folder holds "fail-update" fails it. Everything else (the registry tool) succeeds.
WINE = r"""#!/bin/sh
engine=$(cd "$(dirname "$0")/.." && pwd)
if [ "$1" = wineboot.exe ]; then
  [ -e "$engine/fail-update" ] && exit 1
  mkdir -p "$WINEPREFIX/drive_c/windows/system32" "$WINEPREFIX/drive_c/windows/syswow64"
  [ -e "$WINEPREFIX/system.reg" ] || echo "WINE REGISTRY Version 2" > "$WINEPREFIX/system.reg"
  # The Retina setting setup would add with the registry tool (the tests stand in a Retina display).
  [ -e "$WINEPREFIX/user.reg" ] || printf '%s\n' 'WINE REGISTRY Version 2' '' '[Software\\Wine\\Mac Driver] 1700000000' '"RetinaMode"="Y"' > "$WINEPREFIX/user.reg"
  basename "$engine" >> "$WINEPREFIX/updated-by.log"
  echo "$USER" >> "$WINEPREFIX/updated-as.log"
fi
exit 0
"""
SERVER = '#!/bin/sh\nexit 0\n'


def system_file(text):
    """A file Wine would take for one of its own system files (its mark is 64 bytes in)."""
    return b'MZ' + b'\0' * 62 + b'Wine builtin DLL\0\0\0\0' + text.encode()


class EngineSwitch(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.build_temp = tempfile.TemporaryDirectory(prefix='ow2-engine-tests-')
        cls.binary = Path(cls.build_temp.name)/'ow2-setup'
        build(cls.binary, ROOT/'runtime/toolchains/libarchive-3.7.7')
        # As on a Mac without Rosetta.
        cls.no_rosetta = Path(cls.build_temp.name)/'no-rosetta'/'ow2-setup'
        build(cls.no_rosetta, ROOT/'runtime/toolchains/libarchive-3.7.7', defines=['ROSETTA_PROBE=@"/usr/bin/false"'])

    @classmethod
    def tearDownClass(cls):
        cls.build_temp.cleanup()

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='ow2-engine-switch-')
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name).resolve()
        self.root = self.base/'Overwatch2Mac'
        (self.base/'home'/'Movies').mkdir(parents=True)
        self.env = dict(os.environ, CFFIXED_USER_HOME=str(self.base/'home'))

    def call(self, command, *args, success=True, binary=None):
        r = subprocess.run([str(binary or self.binary), command, '--root', str(self.root), *map(str, args)],
                           capture_output=True, text=True, env=self.env)
        if success: self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        else: self.assertNotEqual(r.returncode, 0, r.stdout)
        return [json.loads(line) for line in r.stdout.splitlines()]

    def archive(self, kind, version, omit=()):
        fex = kind == 'fex'
        native, windows = ('lib/wine/aarch64-unix', 'lib/wine/aarch64-windows') if fex else ('lib/wine/x86_64-unix', 'lib/wine/x86_64-windows')
        names = ['config/dxmt.conf', native + '/winemetal.so', native + '/winemac.so']
        names += [native + '/wine.app/Contents/MacOS/wine', native + '/libarm64ecfex.so', native + '/libwow64fex.so',
                  windows + '/libarm64ecfex.dll', windows + '/libwow64fex.dll'] if fex else ['lib/external/libd3dshared.dylib']
        data = {name: ('fixture only ' + version + ' ' + name).encode() for name in names}
        for folder in (windows, 'lib/wine/i386-windows'):
            for name in ('winemac.drv', 'mountmgr.sys', 'nsiproxy.sys', 'kernel32.dll', 'ntdll.dll'):
                data[folder + '/' + name] = system_file(version + ' ' + folder + ' ' + name)
        data['bin/wine'] = WINE.encode(); data['bin/wineserver'] = SERVER.encode()
        for name in omit: del data[name]
        manifest = {'version': version, 'files': {name: {'sha256': hashlib.sha256(content).hexdigest()} for name, content in data.items()}}
        if fex: manifest['engine'] = 'fex'
        data['runtime.json'] = json.dumps(manifest).encode()
        target = self.base/(version + '.tar.gz')
        with tarfile.open(target, 'w:gz') as t:
            for name, content in data.items():
                member = tarfile.TarInfo(name); member.size = len(content); member.mode = 0o755 if name.startswith('bin/') else 0o644
                t.addfile(member, io.BytesIO(content))
        return ['--archive', target, '--sha256', hashlib.sha256(target.read_bytes()).hexdigest(), '--version', version]

    def set_up(self, kind='rosetta', version='ros1'):
        """An installed Recall on one engine, its environment prepared."""
        self.call('install-runtime', *self.archive(kind, version))
        self.call('prepare')
        return self.state()

    def state(self): return json.loads((self.root/'state.json').read_text())
    def system32(self, name): return (self.root/'environment/drive_c/windows/system32'/name).read_bytes()
    def engine_file(self, version, path): return (self.root/'runtimes'/version/path).read_bytes()
    def updated_by(self): return (self.root/'environment/updated-by.log').read_text().split()

    def place_system_files(self, version, windows):
        """What the engine's own update leaves in system32: copies of its files, one a program
        installed, and one of Wine's that this engine alone has."""
        system = self.root/'environment/drive_c/windows/system32'; (system/'drivers').mkdir(exist_ok=True)
        for name in ('kernel32.dll', 'ntdll.dll', 'winemac.drv'):
            (system/name).write_bytes(self.engine_file(version, windows + '/' + name))
        (system/'drivers'/'mountmgr.sys').write_bytes(self.engine_file(version, windows + '/mountmgr.sys'))
        (system/'vendor.dll').write_bytes(b'MZ a program installed this')
        (system/'only-here.dll').write_bytes(system_file('only this engine has it'))

    def test_an_engine_says_its_kind_and_each_kind_has_its_own_files(self):
        self.call('install-runtime', *self.archive('fex', 'fex1'))
        status = self.call('status')[-1]
        self.assertEqual((status['engine'], status['state']['engine'], status['state']['engine_runtimes']), ('fex', 'fex', {'fex': 'fex1'}))
        self.call('verify')
        rows = {row['kind']: row for row in self.call('engines')[-1]['engines']}
        self.assertEqual((rows['fex']['installed'], rows['fex']['in_use'], rows['fex']['runtime']), (True, True, 'fex1'))
        self.assertEqual((rows['rosetta']['installed'], rows['rosetta']['in_use'], rows['rosetta']['available']), (False, False, True))
        self.assertIs(rows['rosetta']['available'], True)  # a JSON true, not a 1
        # A FEX engine without its translator is not an engine.
        broken = self.archive('fex', 'fex2', omit=('lib/wine/aarch64-windows/libarm64ecfex.dll',))
        self.assertEqual(self.call('install-runtime', *broken, success=False)[-1]['code'], 'runtime_required_component_missing')
        self.assertEqual(self.state()['active_runtime'], 'fex1')

    def test_an_installation_from_before_the_preview_is_on_the_rosetta_engine(self):
        self.set_up()
        state = self.state(); del state['engine']; del state['engine_runtimes']
        (self.root/'state.json').write_text(json.dumps(state))
        listing = self.call('engines')[-1]
        rows = {row['kind']: row for row in listing['engines']}
        self.assertEqual((listing['in_use'], rows['rosetta']['runtime'], rows['fex']['installed']), ('rosetta', 'ros1', False))
        self.assertEqual(self.call('status')[-1]['engine'], 'rosetta')

    def test_switching_installs_the_other_engine_and_updates_the_environment(self):
        before = self.set_up()
        self.assertEqual((self.root/'environment/updated-as.log').read_text().split(), ['player'])
        self.place_system_files('ros1', 'lib/wine/x86_64-windows')
        events = self.call('switch-engine', '--to', 'fex', *self.archive('fex', 'fex1'))
        stages = [e['stage'] for e in events if e['stage'].startswith('engine_switch') and e['stage'] != 'engine_switch_progress']
        self.assertEqual(stages, ['engine_switch_started', 'engine_switch_step', 'engine_switch_step', 'engine_switch_step', 'engine_switch_step', 'engine_switch_finished'])
        self.assertEqual({k: events[0][k] for k in ('from', 'to', 'steps')}, {'from': 'rosetta', 'to': 'fex', 'steps': 4})
        steps = [e for e in events if e['stage'] == 'engine_switch_step']
        self.assertEqual([(e['name'], e['index'], e['steps'], e['cancellable']) for e in steps],
                         [('checking', 1, 4, True), ('installing', 2, 4, True), ('updating', 3, 4, False), ('finishing', 4, 4, False)])
        self.assertEqual({k: events[-1][k] for k in ('engine', 'runtime')}, {'engine': 'fex', 'runtime': 'fex1'})
        state = self.state()
        self.assertEqual((state['engine'], state['active_runtime'], state['prepared_runtime'], state['previous_runtime']), ('fex', 'fex1', 'fex1', 'ros1'))
        self.assertEqual(state['engine_runtimes'], {'rosetta': 'ros1', 'fex': 'fex1'})
        # Where setup had got to is not the switch's to change.
        self.assertEqual(state['stage'], before['stage'])
        # Both engines stay installed, and the new one updated the environment as its own Windows user.
        self.assertTrue((self.root/'runtimes/ros1/runtime.json').exists())
        self.assertEqual(self.updated_by(), ['ros1', 'fex1'])
        self.assertEqual((self.root/'environment/updated-as.log').read_text().split(), ['player', 'crossover'])
        # Wine's own system files are the new engine's; a program's file and one only the old engine had stay.
        for name in ('kernel32.dll', 'ntdll.dll', 'winemac.drv'):
            self.assertEqual(self.system32(name), self.engine_file('fex1', 'lib/wine/aarch64-windows/' + name))
        self.assertEqual(self.system32('drivers/mountmgr.sys'), self.engine_file('fex1', 'lib/wine/aarch64-windows/mountmgr.sys'))
        self.assertEqual(self.system32('vendor.dll'), b'MZ a program installed this')
        self.assertEqual(self.system32('only-here.dll'), system_file('only this engine has it'))
        self.assertEqual([f.name for f in (self.root/'environment/drive_c/windows/system32').iterdir() if f.name.endswith('.recall-part')], [])
        # Back again: the engine is already installed, so nothing is unpacked.
        events = self.call('switch-engine', '--to', 'rosetta', *self.archive('rosetta', 'ros1'))
        self.assertEqual([e['name'] for e in events if e['stage'] == 'engine_switch_step'], ['checking', 'updating', 'finishing'])
        self.assertEqual(events[0]['steps'], 3)
        self.assertEqual((self.state()['engine'], self.state()['active_runtime'], self.state()['prepared_runtime']), ('rosetta', 'ros1', 'ros1'))
        self.assertEqual(self.system32('kernel32.dll'), self.engine_file('ros1', 'lib/wine/x86_64-windows/kernel32.dll'))
        self.assertEqual(self.updated_by(), ['ros1', 'fex1', 'ros1'])
        # The engine already in use: nothing to do.
        again = self.call('switch-engine', '--to', 'rosetta', *self.archive('rosetta', 'ros1'))
        self.assertEqual([(e['stage'], e.get('unchanged')) for e in again], [('engine_switch_finished', True)])

    def test_a_failed_switch_leaves_the_engine_it_had(self):
        before = self.set_up()
        self.place_system_files('ros1', 'lib/wine/x86_64-windows')
        arguments = self.archive('fex', 'fex1')
        # Once there and back, so the FEX engine is installed; then its update is made to fail.
        self.call('switch-engine', '--to', 'fex', *arguments); self.call('switch-engine', '--to', 'rosetta', *self.archive('rosetta', 'ros1'))
        # The fixture's failure marker is a folder: an engine with a file its manifest doesn't list is refused.
        (self.root/'runtimes/fex1/fail-update').mkdir()
        error = self.call('switch-engine', '--to', 'fex', *arguments, success=False)[-1]
        self.assertEqual({k: error[k] for k in ('stage', 'code', 'reason', 'engine', 'recovered')},
                         {'stage': 'error', 'code': 'engine_switch_failed', 'reason': 'environment_initialization_failed', 'engine': 'rosetta', 'recovered': True})
        state = self.state()
        self.assertEqual((state['engine'], state['active_runtime'], state['prepared_runtime'], state['stage']), ('rosetta', 'ros1', 'ros1', before['stage']))
        self.assertEqual(self.system32('kernel32.dll'), self.engine_file('ros1', 'lib/wine/x86_64-windows/kernel32.dll'))
        # The engine that couldn't take over is still installed: Try Again needs no unpacking.
        (self.root/'runtimes/fex1/fail-update').rmdir()
        events = self.call('switch-engine', '--to', 'fex', *arguments)
        self.assertEqual(events[-1]['stage'], 'engine_switch_finished'); self.assertEqual(self.state()['engine'], 'fex')

    def test_an_archive_of_the_wrong_kind_or_the_wrong_file_changes_nothing(self):
        before = self.set_up()
        self.assertEqual(self.call('switch-engine', '--to', 'fex', *self.archive('rosetta', 'ros2'), success=False)[-1]['code'], 'invalid_arguments')
        wrong = self.archive('fex', 'fex1'); wrong[3] = '0' * 64
        self.assertEqual(self.call('switch-engine', '--to', 'fex', *wrong, success=False)[-1]['code'], 'archive_hash_mismatch')
        self.assertEqual(self.call('switch-engine', '--to', 'another', *self.archive('fex', 'fex3'), success=False)[-1]['code'], 'invalid_arguments')
        state = self.state()
        self.assertEqual((state['engine'], state['active_runtime'], state['prepared_runtime']), (before['engine'], 'ros1', 'ros1'))
        self.assertEqual(self.updated_by(), ['ros1'])

    def test_an_engine_update_keeps_the_other_engine_installed(self):
        self.set_up()
        self.call('switch-engine', '--to', 'fex', *self.archive('fex', 'fex1'))
        # Two updates of the engine in use: the engine it replaced goes, the other kind's stays.
        self.call('install-runtime', *self.archive('fex', 'fex2')); self.call('install-runtime', *self.archive('fex', 'fex3'))
        self.assertEqual(sorted(p.name for p in (self.root/'runtimes').iterdir()), ['fex2', 'fex3', 'ros1'])
        self.assertEqual(self.state()['engine_runtimes'], {'rosetta': 'ros1', 'fex': 'fex3'})

    def test_without_rosetta_the_fex_engine_runs_and_the_rosetta_engine_is_locked(self):
        without = self.no_rosetta
        self.assertEqual(self.call('preflight', '--engine', 'rosetta', success=False, binary=without)[-1]['code'], 'rosetta_required')
        self.assertEqual(self.call('preflight', success=False, binary=without)[-1]['code'], 'rosetta_required')
        self.assertEqual(self.call('preflight', '--engine', 'fex', binary=without)[-1]['engine'], 'fex')
        self.call('install-runtime', *self.archive('fex', 'fex1'), binary=without)
        self.call('prepare', binary=without)
        self.assertEqual(self.call('preflight', binary=without)[-1]['engine'], 'fex')
        rows = {row['kind']: row for row in self.call('engines', binary=without)[-1]['engines']}
        self.assertEqual((rows['rosetta']['available'], rows['rosetta']['reason'], rows['fex']['available']), (False, 'rosetta_required', True))
        error = self.call('switch-engine', '--to', 'rosetta', *self.archive('rosetta', 'ros1'), success=False, binary=without)
        self.assertEqual([(e['stage'], e.get('code')) for e in error], [('error', 'engine_requires_rosetta')])
        self.assertEqual(self.state()['engine'], 'fex')
        # A launch on the FEX engine gets past the Rosetta check (and stops at the next thing missing).
        self.assertEqual(self.call('launch', success=False, binary=without)[-1]['code'], 'battlenet_not_installed')

    def to_start_on(self, binary=None): return self.call('status', binary=binary)[-1]['engine_to_start_on']

    def test_koreas_overwatch_is_to_start_on_rosetta_until_the_player_picks_an_engine(self):
        """Issue #104: the one build Recall doesn't start on the app's default engine (engineToStartOn)."""
        self.set_up('fex', 'fex1')
        self.assertIsNone(self.to_start_on())
        # Korean account support: the player chose the Korea region.
        state = self.state(); state['korean_support'] = True
        (self.root/'state.json').write_text(json.dumps(state))
        self.assertEqual(self.to_start_on(), 'rosetta')
        # A Mac without Rosetta has only the FEX engine to start on.
        self.assertIsNone(self.to_start_on(self.no_rosetta))
        # Recall's own move there is not the player's pick, so it is still where the installation belongs.
        self.call('switch-engine', '--to', 'rosetta', *self.archive('rosetta', 'ros1'))
        self.assertEqual((self.state()['engine'], self.to_start_on()), ('rosetta', 'rosetta'))
        self.assertNotIn('engine_chosen', self.state())
        # A pick that failed changes nothing; one that worked stands, through engine updates too.
        (self.root/'runtimes/fex1/fail-update').mkdir()
        fex = self.archive('fex', 'fex1')
        self.assertEqual(self.call('switch-engine', '--to', 'fex', *fex, '--chosen', '1', success=False)[-1]['code'], 'engine_switch_failed')
        self.assertEqual(self.to_start_on(), 'rosetta')
        (self.root/'runtimes/fex1/fail-update').rmdir()
        self.call('switch-engine', '--to', 'fex', *fex, '--chosen', '1')
        self.assertEqual((self.state()['engine'], self.state()['engine_chosen'], self.to_start_on()), ('fex', True, None))
        self.call('install-runtime', *self.archive('fex', 'fex2')); self.call('prepare')
        self.assertIsNone(self.to_start_on())

    def test_nexons_files_in_the_game_folder_are_enough_and_chinas_build_is_left_alone(self):
        self.set_up('fex', 'fex1')
        retail = self.root/'environment/drive_c/Program Files (x86)/Overwatch/_retail_'; retail.mkdir(parents=True)
        (retail/'Overwatch.exe').write_bytes(b'MZ')
        # China's build, with NetEase's anti-cheat beside the game: the app's default, like everyone else.
        (retail/'NEAC').mkdir(); (retail/'NEAC/NeacSafe64.sys').write_text('fixture')
        status = self.call('status')[-1]
        self.assertEqual((status['neac_build'], status['nexon_build'], status['engine_to_start_on']), (True, False, None))
        # Korea's, with Nexon's: the files say so even before the region is set.
        (retail/'grap64.dll').write_text('fixture')
        status = self.call('status')[-1]
        self.assertEqual((status['nexon_build'], status['engine_to_start_on']), (True, 'rosetta'))
        # Picking the engine already in use is a pick too.
        self.assertIs(self.call('switch-engine', '--to', 'fex', *self.archive('fex', 'fex1'), '--chosen', '1')[-1]['unchanged'], True)
        self.assertIsNone(self.to_start_on())

    def test_prepared_shaders_stay_through_a_switch_either_way(self):
        """Both engines read the shader pack from the one data folder (wineEnv's DXMT_PIPELINE_CACHE_PATH
        and DXMT_SHADER_CACHE_PATH): a switch leaves it as it was, both ways (REC-157)."""
        self.set_up('fex', 'fex1')
        kept = {'cache/pipelines/load.json': b'{"schema":1,"limit":"all"}',
                'cache/pipelines/archive-0001.metallib': b'prepared pipelines',
                'cache/pipelines/recipes/learned-0001.bin': b'learned recipes',
                'cache/shaders/0123abcd.bin': b'compiled shader'}
        for name, content in kept.items():
            (self.root/name).parent.mkdir(parents=True, exist_ok=True); (self.root/name).write_bytes(content)
        for kind, version in (('rosetta', 'ros1'), ('fex', 'fex1')):
            self.call('switch-engine', '--to', kind, *self.archive(kind, version))
            self.assertEqual(self.state()['engine'], kind)
            self.assertEqual({name: (self.root/name).read_bytes() for name in kept}, kept)

    def test_a_fex_start_begins_fexs_cache_again_after_an_engine_or_game_update(self):
        """FEX's disk cache (REC-159; portable_engine.h refreshFexCache): kept from start to start,
        begun again when the engine or Overwatch's program changed, never under a running game."""
        self.set_up('fex', 'fex1')
        drive = self.root/'environment/drive_c'
        client = drive/'Program Files (x86)/Battle.net/Battle.net.exe'; client.parent.mkdir(parents=True); client.write_text('fixture')
        game = drive/'Program Files (x86)/Overwatch/_retail_/Overwatch.exe'; game.parent.mkdir(parents=True); game.write_bytes(b'MZ build 1')
        cache = drive/'users/crossover/AppData/Local/fex-emu/DiskCache'
        def fill():
            (cache/'80390ede861e7822').mkdir(parents=True, exist_ok=True)
            (cache/'80390ede861e7822/RWCacheDB_dae1cc5a8c4a26a2.foz').write_bytes(b'x' * 1000)
        def start():
            """A launch as the app makes it; the stand-in engine gets no further than Wine."""
            r = subprocess.run([str(self.binary), 'launch', '--root', str(self.root)], capture_output=True, text=True, env=self.env)
            events = [json.loads(line) for line in r.stdout.splitlines()]
            self.assertNotIn('battlenet_not_installed', [e.get('code') for e in events], r.stdout)
            return [e for e in events if e['stage'] == 'fex_cache_reset']
        self.addCleanup(subprocess.run, ['pkill', '-f', f'ow2-setup watch --root {self.root}'])
        # A cache from before Recall kept track of it starts again; then it is kept while nothing changes.
        fill()
        self.assertEqual(start(), [{'stage': 'fex_cache_reset', 'reason': 'unknown'}]); self.assertFalse(cache.exists())
        fill()
        self.assertEqual(start(), []); self.assertTrue(cache.exists())
        self.assertEqual(start(), []); self.assertTrue(cache.exists())
        # An Overwatch patch.
        game.write_bytes(b'MZ build 2, a longer program')
        self.assertEqual(start(), [{'stage': 'fex_cache_reset', 'reason': 'game'}]); self.assertFalse(cache.exists())
        fill(); self.assertEqual(start(), [])
        # On the Rosetta engine and back to the same FEX engine, the cache stays.
        self.call('switch-engine', '--to', 'rosetta', *self.archive('rosetta', 'ros1'))
        self.assertEqual(start(), []); self.assertTrue(cache.exists())
        self.call('switch-engine', '--to', 'fex', *self.archive('fex', 'fex1'))
        self.assertEqual(start(), []); self.assertTrue(cache.exists())
        # A new FEX engine: its translations replace the old one's.
        self.call('install-runtime', *self.archive('fex', 'fex2')); self.call('prepare')
        self.assertEqual(start(), [{'stage': 'fex_cache_reset', 'reason': 'engine'}]); self.assertFalse(cache.exists())
        # Nothing to begin again when there is no cache yet: the start only notes the engine and the game.
        game.write_bytes(b'MZ build 3, longer again')
        self.assertEqual(start(), []); self.assertEqual(self.state()['fex_cache_key'].split()[0], 'fex2')

if __name__ == '__main__':
    unittest.main()

"""The record of each Overwatch run, and what the app reads from it (Recall 2.0 Preview; REC-154 the
session summary, REC-155 the crash note; scripts/portable_runs.h).

No Wine and no game. Each test leaves what a session leaves behind: a run its monitor started (still
marked running, its process gone) and, beside the session's record, the files the engine and the game
write. The worker finishes the run from those when the app asks for the runs. The last case runs a
real monitor beside stand-in processes (as tests/run_native_session.py does), through a Force Quit.
"""
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'scripts'))
from build_portable_setup import build

os.environ.setdefault('OW2_SETUP_TEST_DISPLAY_SCALE', '2')
os.environ.setdefault('OW2_SETUP_TEST_DISPLAY_REFRESH', '120')
os.environ.setdefault('OW2_SETUP_TEST_CHIP', 'Apple M1 Pro')

SETTINGS = '[Render.13]\r\nFrameRateCap = "240"\r\nFullScreenHeight = "1200"\r\nFullScreenWidth = "1920"\r\nGFXPresetLevel = "2"\r\n' \
           'MaxWorldScale = "100.000000"\r\nMinWorldScale = "100.000000"\r\nUseCustomWorldScale = "1"\r\nWindowMode = "0"\r\n'
FRAMES = {'schema': 1, 'first_frame_unix_ms': 1797100031000, 'last_frame_unix_ms': 1797102100000, 'updated_unix_ms': 1797102100500,
          'frames': 262000, 'active_seconds': 2000.0, 'pauses': 2, 'pause_seconds': 60.0, 'width': 1920, 'height': 1200,
          'fps_average': 131.2, 'fps_1_percent_low': 96.4, 'interval_ms': {'count': 261997, 'average': 7.6, 'p50': 7.5, 'p90': 8.5, 'p99': 10.4, 'p999': 31.0, 'max': 84.2},
          'over_25ms': 70, 'over_50ms': 6, 'over_100ms': 0, 'latency_ms': {'count': 261000, 'average': 14.6, 'p50': 14, 'p90': 18, 'p99': 22, 'max': 61.0},
          'dropped': 12, 'interval_counts': {'30': 261997}, 'latency_counts': {'14': 261000}}


class Runs(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.build_temp = tempfile.TemporaryDirectory(prefix='ow2-runs-tests-')
        cls.binary = Path(cls.build_temp.name)/'ow2-setup'
        build(cls.binary, ROOT/'runtime/toolchains/libarchive-3.7.7')

    @classmethod
    def tearDownClass(cls):
        cls.build_temp.cleanup()

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='ow2-runs-')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()/'Overwatch2Mac'
        self.call('status')
        settings = self.root/'environment/drive_c/users/crossover/Documents/Overwatch/Settings'
        settings.mkdir(parents=True); (settings/'Settings_v0.ini').write_bytes(SETTINGS.encode())
        (self.root/'runs').mkdir()
        self.count = 0

    def call(self, command, *args, success=True):
        r = subprocess.run([str(self.binary), command, '--root', str(self.root), *map(str, args)], capture_output=True, text=True)
        if success: self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        else: self.assertNotEqual(r.returncode, 0, r.stdout)
        return [json.loads(line) for line in r.stdout.splitlines()]

    def leave(self, engine='fex', logging='off', conditions=None, extra=None, **files):
        """What one run leaves: the monitor's record of a run that started, and FILES beside the
        session's record (frames, exit, gpu: each a dict). Returns the run's id."""
        self.count += 1
        pid = 4000000 + self.count  # no such process
        stamp = f'20261212T10{self.count:02d}00Z'
        session = self.root/'logs/sessions'/stamp; session.mkdir(parents=True)
        (session/'session.json').write_text(json.dumps({'schema': 1, 'logging': logging, 'metalfx': False, 'game_mode': True}))
        names = {'frames': f'frames-{pid}.json', 'exit': f'exit-{pid}.json', 'gpu': f'gpu-Overwatch.exe-{pid}.json'}
        for kind, content in files.items(): (session/names[kind]).write_text(json.dumps(content))
        record = {'schema': 1, 'id': stamp, 'started': f'2026-12-12T10:{self.count:02d}:00Z', 'ending': 'running', 'pid': pid, 'engine': engine,
                  'runtime': 'fex-20261213.1' if engine == 'fex' else 'phase2-20261213.1', 'session': stamp, 'process_started_unix_ms': 1797100000000,
                  'display': {'built_in': True, 'width': 3024, 'height': 1964, 'refresh': 120},
                  'conditions': conditions if conditions is not None else {'on_battery': True, 'thermal_state': 2}} | (extra or {})
        (self.root/'runs'/(stamp + '.json')).write_text(json.dumps(record))
        return stamp

    def runs(self):
        listing = self.call('runs')[-1]
        return {record['id']: record for record in listing['runs']}, listing

    def test_a_quit_keeps_the_numbers_and_the_picture(self):
        identifier = self.leave(frames=FRAMES, exit={'schema': 1, 'program': 'Overwatch.exe', 'status': 0, 'time_unix_ms': 1797102101000})
        records, listing = self.runs()
        record = records[identifier]
        self.assertEqual((record['ending'], record['details_captured'], listing['unexplained_closes_in_a_row']), ('quit', False, 0))
        self.assertEqual((record['engine'], record['exit_status'], record['start_seconds']), ('fex', 0, 31.0))
        self.assertEqual((record['frames']['fps_average'], record['frames']['fps_1_percent_low'], record['frames']['latency_ms']['p50']), (131.2, 96.4, 14))
        # The tables behind the numbers stay in the session's folder; the record keeps the numbers.
        self.assertNotIn('interval_counts', record['frames']); self.assertNotIn('pid', record)
        self.assertEqual(record['picture'], {'window_mode': 'fullscreen', 'width': 1920, 'height': 1200, 'preset': 2, 'frame_rate_cap': 240,
                                             'custom_render_scale': 1, 'render_scale_min': 100, 'render_scale_max': 100, 'metalfx': False, 'game_mode': True})
        self.assertEqual(record['conditions'], {'on_battery': True, 'thermal_state': 2})
        # The engine's own time of the end, not when the app happened to ask.
        self.assertEqual(record['ended'], '2026-12-12T19:01:41Z')  # the exit record's time_unix_ms
        # Asking again changes nothing: the run is finished.
        self.assertEqual(self.runs()[0][identifier], record)

    def test_a_crash_says_where_and_counts_as_captured(self):
        crash = {'schema': 1, 'program': 'Overwatch.exe', 'status': 3221225477, 'time_unix_ms': 1797102101000,
                 'last_exception': {'code': 3221225477, 'flags': 0, 'address': '0x7ff600001234', 'module': 'Overwatch.exe', 'offset': '0x1234', 'access': 'write', 'target': '0x10'}}
        identifier = self.leave(engine='rosetta', frames=FRAMES, exit=crash)
        record = self.runs()[0][identifier]
        self.assertEqual((record['ending'], record['details_captured'], record['engine']), ('crashed', True, 'rosetta'))
        # The address and what was touched stay in the session's folder; the module and offset are enough to tell crashes apart.
        self.assertEqual(record['exception'], {'code': 3221225477, 'module': 'Overwatch.exe', 'offset': '0x1234', 'access': 'write'})

    def test_overwatchs_own_report_or_lost_graphics_is_a_crash(self):
        first = self.leave()
        errors = self.root/'environment/drive_c/users/crossover/Documents/Overwatch/Logs/errors'
        errors.mkdir(parents=True); (errors/'2026-12-13_ErrorLog.txt').write_text('the game wrote this')
        record = self.runs()[0][first]
        self.assertEqual((record['ending'], record['details_captured']), ('crashed', True))
        (errors/'2026-12-13_ErrorLog.txt').unlink()
        # The graphics layer ended the game after macOS revoked its GPU access: Recall has its own notice for that.
        second = self.leave(gpu={'schema': 1, 'ended_process': True}, exit={'schema': 1, 'status': 1, 'time_unix_ms': 1797102101000})
        record = self.runs()[0][second]
        self.assertEqual((record['ending'], record.get('graphics_lost')), ('crashed', True))

    def test_recalls_own_stop_is_a_freeze_and_an_unexplained_close_is_counted(self):
        frozen = self.leave(frames=FRAMES)
        (self.root/'runs/stopped-by-recall').write_text('2026-12-12T10:30:00Z')
        records, listing = self.runs()
        self.assertEqual((records[frozen]['ending'], records[frozen]['stopped_by_recall'], listing['unexplained_closes_in_a_row']), ('froze', True, 0))
        # Later runs that leave nothing: the stop above is older than they are.
        (self.root/'runs/stopped-by-recall').write_text('2026-12-12T10:00:30Z')
        one = self.leave(frames=FRAMES)
        records, listing = self.runs()
        self.assertEqual((records[one]['ending'], records[one]['details_captured'], listing['unexplained_closes_in_a_row']), ('closed_by_itself', False, 1))
        # With the Crashes logging preset on, there is detail to send even without a record of the end.
        two = self.leave(logging='crashes,mouse', exit={'schema': 1, 'status': 7, 'time_unix_ms': 1797102101000})
        records, listing = self.runs()
        self.assertEqual((records[two]['ending'], records[two]['exit_status'], records[two]['details_captured'], listing['unexplained_closes_in_a_row']),
                         ('closed_by_itself', 7, True, 2))
        # A quit ends the streak; the newest run comes first.
        three = self.leave(exit={'schema': 1, 'status': 0, 'time_unix_ms': 1797102101000})
        listing = self.call('runs', '--limit', 2)[-1]
        self.assertEqual(([record['id'] for record in listing['runs']], listing['unexplained_closes_in_a_row']), ([three, two], 0))

    def test_a_run_no_monitor_saw_end_takes_its_end_from_what_the_session_left(self):
        """A monitor stopped mid-game leaves the record as it wrote it when the run started. The end
        is the game's own exit record; or Recall's stop, when the game was still writing its numbers
        just before; or the last time it wrote them (the owner's Mac, December 14: a run of two and a
        half minutes ended by Force Quit read as none at all)."""
        def left(stop=None, **files):
            identifier = self.leave(**files)
            record = self.root/'runs'/(identifier + '.json')
            data = json.loads(record.read_text()); data['started'] = '2026-12-12T18:26:40Z'; record.write_text(json.dumps(data))
            os.utime(record, (1797100000, 1797100000))  # written once, as the run started
            if stop: (self.root/'runs/stopped-by-recall').write_text(stop)
            else: (self.root/'runs/stopped-by-recall').unlink(missing_ok=True)
            return self.runs()[0][identifier]
        frames = dict(FRAMES, updated_unix_ms=1797102100000)  # 19:01:40
        # Force Quit five seconds after the game last wrote its numbers.
        stopped = left('2026-12-12T19:01:45Z', frames=frames)
        self.assertEqual((stopped['ending'], stopped['ended'], stopped['minutes']), ('froze', '2026-12-12T19:01:45Z', 35.1))
        # The game's own record of its end comes first.
        quit = left('2026-12-12T19:01:45Z', frames=frames, exit={'schema': 1, 'status': 0, 'time_unix_ms': 1797102101000})
        self.assertEqual((quit['ending'], quit['ended'], quit['minutes']), ('quit', '2026-12-12T19:01:41Z', 35.0))
        # No stop: the last time the game wrote its numbers.
        closed = left(frames=frames)
        self.assertEqual((closed['ending'], closed['ended'], closed['minutes']), ('closed_by_itself', '2026-12-12T19:01:40Z', 35.0))
        # A stop long after the game stopped writing ended some later run, not this one.
        earlier = left('2026-12-12T21:00:00Z', frames=frames)
        self.assertEqual((earlier['ended'], earlier['minutes']), ('2026-12-12T19:01:40Z', 35.0))
        # Nothing but the stop to go by.
        bare = left('2026-12-12T18:30:40Z')
        self.assertEqual((bare['ending'], bare['ended'], bare['minutes']), ('froze', '2026-12-12T18:30:40Z', 4.0))

    def test_closing_the_game_from_recall_is_a_quit(self):
        """stop --quiet 1 (Quit Both before an engine switch): no record of the end, and no surprise."""
        self.leave(frames=FRAMES)
        (self.root/'runs/stopped-by-recall').write_text('2026-12-12T10:00:30Z')
        self.assertEqual(self.runs()[1]['unexplained_closes_in_a_row'], 1)
        closed = self.leave(frames=FRAMES)
        (self.root/'runs/stopped-by-recall').write_text('2026-12-12T10:30:00Z quiet')
        records, listing = self.runs()
        self.assertEqual((records[closed]['ending'], records[closed]['stopped_by_recall'], listing['unexplained_closes_in_a_row']), ('quit', True, 0))
        output = self.root/'performance.txt'
        self.call('performance', '--output', output)
        self.assertIn('  Ended: quit (closed from Recall)\n', output.read_text())
        # A game that left its own record of the end keeps it, whatever closed it afterwards.
        crashed = self.leave(exit={'schema': 1, 'status': 3221225477, 'time_unix_ms': 1797102101000,
                                   'last_exception': {'code': 3221225477, 'module': 'Overwatch.exe', 'offset': '0x10', 'access': 'read'}})
        self.assertEqual(self.runs()[0][crashed]['ending'], 'crashed')

    def test_the_performance_text_has_one_block_a_run_newest_first(self):
        self.leave(engine='rosetta', frames=FRAMES, exit={'schema': 1, 'status': 0, 'time_unix_ms': 1797102101000})
        crash = {'schema': 1, 'status': 3221225477, 'time_unix_ms': 1797102101000, 'last_exception': {'code': 3221225477, 'module': 'Overwatch.exe', 'offset': '0x1234'}}
        self.leave(exit=crash)
        output = Path(self.temp.name)/'Performance.txt'
        result = self.call('performance', '--output', output, '--app', 'Recall 2.0 Preview (1.9.0)')[-1]
        text = output.read_text()
        self.assertEqual((result['stage'], result['runs'], result['bytes']), ('performance', 2, len(text.encode())))
        lines = text.splitlines()
        self.assertEqual(lines[0], 'Recall performance by session, newest first')
        self.assertRegex(lines[1], r'^Recall 2\.0 Preview \(1\.9\.0\) · Apple M1 Pro · \d+ GB · macOS \d+\.\d+\.\d+$')
        blocks = text.split('\n\n')[1:]
        self.assertEqual(len(blocks), 2)
        newest, older = (block.splitlines() for block in blocks)
        self.assertRegex(newest[0], r'^2026-12-1\d \d\d:\d\d to \d\d:\d\d \(\d+ min\) · FEX engine \(fex-20261213\.1\)$')
        self.assertEqual(newest[1:], ['  Display: built in, 3024x1964 at 120 Hz',
                                      '  Picture: 1920x1200 fullscreen, preset 2, render scale 100%, frame cap 240, MetalFX off, Game Mode on',
                                      '  Frame rate: not measured', '  Latency: not measured', '  Start: not measured',
                                      '  Ended: crashed (exception 0xc0000005 in Overwatch.exe at 0x1234)',
                                      '  Notes: on battery; the Mac was hot'])
        self.assertRegex(older[0], r'· Rosetta engine \(phase2-20261213\.1\)$')
        self.assertEqual(older[3:7], ['  Frame rate: 131 average, 96 1% low, 2.1 long frames a minute, longest 84 ms',
                                      '  Latency: 14 ms typical, 22 ms at the slowest 1%', '  Start: 31 s to the first picture', '  Ended: quit'])
        # Never over a file that is there, and an app name that isn't plain text is not repeated.
        self.assertEqual(self.call('performance', '--output', output, success=False)[-1]['code'], 'invalid_arguments')
        other = Path(self.temp.name)/'Other.txt'
        self.call('performance', '--output', other, '--app', 'Recall\n<script>')
        self.assertTrue(other.read_text().splitlines()[1].startswith('Recall · '))

    def test_the_performance_text_says_when_the_mac_was_short_of_memory(self):
        quit = {'schema': 1, 'status': 0, 'time_unix_ms': 1797102101000}
        self.leave(exit=quit, conditions={'thermal_state': 0, 'memory_pressure': 1, 'swap_used_mb': 6000})
        self.leave(exit=quit, conditions={'thermal_state': 0, 'memory_pressure': 2, 'swap_used_mb': 9113})
        self.leave(exit=quit, conditions={'thermal_state': 1, 'memory_pressure': 4, 'swap_used_mb': 300})
        output = Path(self.temp.name)/'Performance.txt'
        self.call('performance', '--output', output)
        notes = [line for line in output.read_text().splitlines() if line.startswith('  Notes: ')]
        # Newest first. Normal pressure says nothing, whatever the swap; swap under 1 GB is left out.
        self.assertEqual(notes, ['  Notes: the Mac was warm; the Mac was very low on memory',
                                 '  Notes: the Mac was low on memory (8.9 GB of swap in use)',
                                 '  Notes: none'])

    def test_the_performance_text_says_when_fex_started_without_its_cache(self):
        # The FEX engine's disk cache as the game started (REC-159): Battle.net's own part is about
        # 60 MB, Overwatch's about 900 MB once it has run. Rosetta, and records from before, say nothing.
        quit = {'schema': 1, 'status': 0, 'time_unix_ms': 1797102101000}
        self.leave(exit=quit, conditions={'thermal_state': 0}, extra={'fex_cache_mb': 1124})
        self.leave(exit=quit, conditions={'thermal_state': 0}, extra={'fex_cache_mb': 58})
        self.leave(engine='rosetta', exit=quit, conditions={'thermal_state': 0}, extra={'fex_cache_mb': 0})
        self.leave(exit=quit, conditions={'thermal_state': 0})
        output = Path(self.temp.name)/'Performance.txt'
        self.call('performance', '--output', output)
        notes = [line for line in output.read_text().splitlines() if line.startswith('  Notes: ')]
        self.assertEqual(notes, ['  Notes: none', '  Notes: none', '  Notes: FEX was rebuilding its cache, so the start was slower', '  Notes: none'])

    def test_the_performance_text_says_when_a_graphics_switch_was_off(self):
        # Smooth shader loading and Efficient rendering are on by default (Settings › Graphics), so
        # only a run without one is worth a note; an older run, or one on Rosetta, says nothing.
        quit = {'schema': 1, 'status': 0, 'time_unix_ms': 1797102101000}
        self.leave(exit=quit, conditions={'thermal_state': 0}, extra={'async_shaders': True, 'trim_render_targets': True})
        self.leave(exit=quit, conditions={'thermal_state': 0}, extra={'async_shaders': False, 'trim_render_targets': True})
        self.leave(exit=quit, conditions={'thermal_state': 0}, extra={'async_shaders': True, 'trim_render_targets': False})
        self.leave(exit=quit, conditions={'thermal_state': 0})
        output = Path(self.temp.name)/'Performance.txt'
        self.call('performance', '--output', output)
        notes = [line for line in output.read_text().splitlines() if line.startswith('  Notes: ')]
        self.assertEqual(notes, ['  Notes: none', '  Notes: Efficient rendering was off', '  Notes: Smooth shader loading was off', '  Notes: none'])

    def test_force_quit_then_play_at_once_keeps_the_runs_end(self):
        """Force Quit ends the game; Play a moment later starts a launch, which stops the old
        session's monitor before its next look at the session (every ten seconds). The monitor
        finishes the run and the session's record on its way out. A real monitor, with stand-ins for
        Battle.net, Overwatch and wineserver; the launch's part is its SIGTERM (stopAfterSession)."""
        base = Path(self.temp.name).resolve()
        helpers = base/'Helpers'; helpers.mkdir()
        worker = helpers/'ow2-setup'; worker.write_bytes(self.binary.read_bytes()); worker.chmod(0o755)
        prepared = base/'prepared'
        (helpers/'ow2-pipeline').write_text(f'#!/bin/sh\ntouch "{prepared}"\n'); (helpers/'ow2-pipeline').chmod(0o755)
        engine = self.root/'runtimes/v1'; (engine/'bin').mkdir(parents=True); (engine/'runtime.json').write_text('{}')
        (self.root/'state.json').write_text('{"active_runtime":"v1","schema":1}')
        pidfile = base/'game.pid'
        (engine/'bin/wineserver').write_text(f'#!/bin/sh\n[ "$1" = "-k" ] && kill -9 "$(cat "{pidfile}")" 2>/dev/null\nexit 0\n'); (engine/'bin/wineserver').chmod(0o755)
        (base/'fixture.c').write_text('#include <dlfcn.h>\n#include <unistd.h>\n#include <fcntl.h>\nint main(int argc,char **argv){if(argc!=3||!dlopen(argv[1],RTLD_NOW))return 2;'
                                      'int fd=open(argv[2],O_CREAT|O_WRONLY,0600);if(fd<0)return 3;close(fd);for(;;)pause();}\n')
        (base/'library.c').write_text('int fixture_library(void){return 1;}\n')
        subprocess.run(['clang', str(base/'fixture.c'), '-o', str(base/'fixture')], check=True)
        subprocess.run(['clang', '-dynamiclib', str(base/'library.c'), '-o', str(engine/'fixture.dylib')], check=True)
        processes = []
        def stop_all():
            for process in processes:
                if process.poll() is None: process.kill()
                process.wait()
        self.addCleanup(stop_all)
        def start(name):
            path = self.root/'environment'/name; path.write_bytes((base/'fixture').read_bytes()); path.chmod(0o755)
            ready = base/f'ready-{len(processes)}'
            process = subprocess.Popen([str(path), str(engine/'fixture.dylib'), str(ready)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL); processes.append(process)
            deadline = time.monotonic() + 15
            while not ready.exists() and process.poll() is None and time.monotonic() < deadline: time.sleep(.05)
            self.assertTrue(ready.exists() and process.poll() is None, 'the stand-in never mapped the engine')
            return process
        session = '20261214T000000Z'; folder = self.root/'logs/sessions'/session; folder.mkdir(parents=True)
        (folder/'session.json').write_text(json.dumps({'schema': 1, 'logging': 'off', 'metalfx': True, 'game_mode': True, 'started': '2026-12-14T00:00:00Z'}))
        client = start('C:\\Program Files\\Battle.net.exe'); game = start('Overwatch.exe'); pidfile.write_text(str(game.pid))
        began = time.time()
        monitor = subprocess.Popen([str(worker), 'watch', '--root', str(self.root), '--session', session], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
        processes.append(monitor)
        # Battle.net is closed once the game has run for 25 seconds; the monitor then waits the game out.
        client.wait(timeout=60)
        deadline = time.monotonic() + 10
        while not (self.root/'cache/after-session.pid').exists() and time.monotonic() < deadline: time.sleep(.1)
        self.assertEqual((self.root/'cache/after-session.pid').read_text(), str(monitor.pid))
        time.sleep(1)  # into its ten-second wait
        self.call('stop'); game.wait(timeout=5); stopped = time.time()
        monitor.send_signal(signal.SIGTERM)
        report, _ = monitor.communicate(timeout=20)
        self.assertEqual(monitor.returncode, 0, report)
        self.assertFalse(prepared.exists(), 'a stopped monitor prepares nothing')
        record = json.loads(next((self.root/'runs').glob('2*.json')).read_text())
        self.assertEqual((record['ending'], record['stopped_by_recall'], record['session']), ('froze', True, session))
        # The monitor's looks also note how short of memory macOS was: its level, and the swap in use.
        self.assertIn(record['conditions']['memory_pressure'], (1, 2, 4))
        self.assertIsInstance(record['conditions']['swap_used_mb'], int)
        self.assertGreaterEqual(record['conditions']['swap_used_mb'], 0)
        self.assertNotIn('fex_cache_mb', record)  # a Rosetta engine's run
        self.assertAlmostEqual(record['minutes'], (stopped - began)/60, delta=0.15)
        self.assertGreater(record['ended'], record['started'])
        kept = json.loads((folder/'session.json').read_text())
        self.assertEqual(kept['games'][0]['ended'], kept['ended'])
        self.assertGreaterEqual(kept['games'][0]['ended'], record['ended'])
        # The app's next look changes nothing: the run is finished.
        self.assertEqual(self.runs()[0][record['id']], record)

    def test_no_runs_yet(self):
        listing = self.call('runs')[-1]
        self.assertEqual((listing['runs'], listing['unexplained_closes_in_a_row']), ([], 0))
        output = Path(self.temp.name)/'Performance.txt'
        self.call('performance', '--output', output)
        self.assertIn('No sessions yet.', output.read_text())


if __name__ == '__main__':
    unittest.main()

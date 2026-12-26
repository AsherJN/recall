"""ow2-pipeline's decisions, with stand-ins for its two Metal tools.

The pack is prepared after a session (--after-session); a launch only keeps what
was learned, warms the game app's cache and reports what that preparation added.
Since 1.4 every learned pipeline is prepared, slowest first, in batches that each
add an archive to the pack and are published one at a time: a batch holds up to
2048 pipelines or about 150 seconds of first builds. Small archives (the game's
own, a batch cut short) and damaged ones are built again into the next batch. A
pipeline finished past the tool's deadline waits for the next batch; one that
failed, for the next session. An archive the tool did not save keeps the cache.
Nothing learned is forgotten and no size limit applies. The game app's shader
cache is warmed once per app, macOS version and GPU. Sparse files stand in for
hundreds of MiB. tests/run_native_pipeline.py runs the real tools. Needs swiftc
and a Metal device."""
import hashlib
import json
import os
import plistlib
import secrets
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
from build_portable_setup import pipeline_info  # noqa: E402

# Like the real tool in append mode: loads the archives whose files match their
# hashes, builds the selection's pipelines (those with a recipe) up to the limit,
# captures the ones the pack lacks and adds them as one more archive. With
# `deadline` (used once) the last is finished too late to be captured; keys in
# `fail` fail to build; with `nosave` nothing is saved. Verification counts the
# selection's pipelines found in the loaded archives. Like the real tool it logs each
# pipeline it builds; a verification keeps a copy of the progress record
# (cache/preparing.json) as the batch before it left it.
PREPARE = r'''#!/usr/bin/python3
import hashlib, json, os, shutil, sys
from pathlib import Path
here = Path(sys.argv[0]).parent; env = os.environ
folder = next(p for p in Path(env['DXMT_PIPELINE_CACHE_PATH']).iterdir() if p.is_dir())
manifest = folder / 'archive.json'
catalog = json.loads(manifest.read_text()) if manifest.exists() else {'archives': []}
loaded, archived, failures = [], set(), 0
for entry in catalog.get('archives', []):
    path = folder / 'archives' / (entry['sha256'] + '.metallib')
    if path.exists() and hashlib.sha256(path.read_bytes()).hexdigest() == entry['sha256']: loaded.append(entry); archived |= set(entry['prepared_keys'])
    else: failures += 1
assert env['DXMT_PIPELINE_CACHE_APPEND'] == '1' and env['DXMT_PIPELINE_CACHE_MIN_COST_US'] == '0'
selection = json.loads(Path(env['DXMT_PIPELINE_CACHE_SELECTION']).read_text())
limit = int(env['DXMT_PIPELINE_CACHE_PREWARM_LIMIT']); verify = env['DXMT_PIPELINE_CACHE_VERIFY_ONLY'] == '1'
with open(here / 'calls', 'a') as calls: calls.write(('verify' if verify else 'prepare') + ' %d\n' % len(selection))
with open(here / 'selections', 'a') as out: out.write(json.dumps(selection) + '\n')
record = Path(env['HOME']).parent / 'cache/preparing.json'
if verify:
    if record.exists(): shutil.copy(record, here / ('record-%d' % len(list(here.glob('record-*')))))
    found = [k for k in selection if k in archived]
    print(json.dumps({'write_owner': True, 'verify_only': True, 'failures': len(selection) - len(found), 'archive_failures': failures, 'prepared': len(found)})); sys.exit()
recipes = {f.stem for f in (folder / 'recipes').glob('*.json')}
failing = set((here / 'fail').read_text().split()) if (here / 'fail').exists() else set()
built = [k for k in selection if k in recipes][:limit]
built = [k for k in built if k not in failing]
if env.get('DXMT_PIPELINE_CACHE_LOG'):
    with open('%s-%d.jsonl' % (env['DXMT_PIPELINE_CACHE_LOG'], os.getpid()), 'w') as out:
        for key in built: out.write(json.dumps({'event': 'prewarm', 'key': key, 'success': True, 'duration_us': 1000}) + '\n')
late = (here / 'deadline').exists()
if late: (here / 'deadline').unlink()
captured = [k for k in built if k not in archived]
if late: captured = captured[:-1]
result = {'namespace_directory': str(folder), 'write_owner': True, 'prepared': len(built), 'captured_keys': captured,
          'verify_only': False, 'archive_failures': failures, 'deadline_exceeded': late}
if captured and not (here / 'nosave').exists():
    data = json.dumps(captured).encode(); sha = hashlib.sha256(data).hexdigest()
    (folder / 'archives').mkdir(exist_ok=True); (folder / 'archives' / (sha + '.metallib')).write_bytes(data)
    manifest.write_text(json.dumps({'schema': 2, 'prepared_keys': sorted(archived | set(captured)),
        'archives': loaded + [{'sha256': sha, 'bytes': len(captured) * 150000, 'prepared_keys': captured}]}))
print(json.dumps(result))
'''
# "Compiles" each selected pipeline into the cache folder it is given. With `slow` it
# takes long enough for the progress record to be written meanwhile, and keeps a copy.
WARM = r'''#!/usr/bin/python3
import json, os, shutil, sys, time
from pathlib import Path
folder, cache, selection, log, seconds = sys.argv[1:]
keys = json.loads(Path(selection).read_text())
Path(cache).mkdir(parents=True, exist_ok=True); (Path(cache) / 'functions.data').write_text('\n'.join(keys))
with open('%s-%d.jsonl' % (log, os.getpid()), 'w') as out:
    for key in keys: out.write(json.dumps({'event': 'prewarm', 'key': key, 'success': True, 'duration_us': 1500}) + '\n')
here = Path(sys.argv[0]).parent; record = Path(os.environ['HOME']).parent / 'cache/preparing.json'
if (here / 'slow').exists():
    time.sleep(1.4)
    if record.exists(): shutil.copy(record, here / 'record-warm')
print(json.dumps({'attempted': len(keys), 'warmed': len(keys), 'failed': 0, 'complete': True, 'cache': cache}))
'''
IDENTITY = '#import <Metal/Metal.h>\nint main(void){@autoreleasepool{id<MTLDevice> d=MTLCreateSystemDefaultDevice();printf("%llu\\n%s\\n%s\\n",d.registryID,NSProcessInfo.processInfo.operatingSystemVersionString.UTF8String,d.name.UTF8String);}return 0;}\n'
# What the engines' Info.plist for Overwatch says about languages (Wine's loader/wine_info.plist.in): the
# game gets macOS's own sentences, its version among them, in the Mac's language.
GAME_INFO = {'CFBundleIdentifier': 'org.overwatch2mac.helper-test-game', 'CFBundleExecutable': 'identity', 'CFBundlePackageType': 'APPL',
             'CFBundleAllowMixedLocalizations': True, 'CFBundleDevelopmentRegion': 'English'}
LANGUAGES = ('en', 'en-GB', 'de', 'ko', 'zh-Hans', 'zh-Hant', 'zh-Hant-HK', 'ja', 'fr', 'fr-CA', 'es', 'es-419', 'pt-BR', 'pt-PT', 'it',
             'ru', 'uk', 'pl', 'tr', 'nl', 'sv', 'da', 'fi', 'cs', 'hu', 'el', 'vi', 'th', 'id', 'ar', 'he', 'hi')


class PipelineHelper(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.build = tempfile.TemporaryDirectory(prefix='ow2-pipeline-helper-')
        build = Path(cls.build.name)
        # As the app builds it (build_native_app.py), its Info.plist included.
        subprocess.run(['/usr/bin/swiftc', '-target', 'arm64-apple-macos15.0', str(ROOT / 'scripts/portable_pipeline.swift'), *pipeline_info(build), '-o', str(build / 'ow2-pipeline')], check=True)
        # In the game's place: an app with its Info.plist, saying what it would name its folder after.
        (build / 'identity.m').write_text(IDENTITY)
        game = build / 'Game.app/Contents'; (game / 'MacOS').mkdir(parents=True); (game / 'Info.plist').write_bytes(plistlib.dumps(GAME_INFO))
        cls.identity = game / 'MacOS/identity'
        subprocess.run(['/usr/bin/clang', '-x', 'objective-c', '-fobjc-arc', str(build / 'identity.m'), '-framework', 'Foundation', '-framework', 'Metal', '-o', str(cls.identity)], check=True)
        cls.registry, cls.macos, cls.gpu = cls.game_names()
        cls.folder_name = cls.name()
        cls.caches = Path(subprocess.run(['/usr/bin/getconf', 'DARWIN_USER_CACHE_DIR'], capture_output=True, text=True, check=True).stdout.strip())

    @classmethod
    def tearDownClass(cls):
        cls.build.cleanup()

    @classmethod
    def game_names(cls, language=None):
        # The GPU's registry ID, macOS and the GPU as the game sees them on a Mac in LANGUAGE.
        return subprocess.run([str(cls.identity), *cls.speaking(language)], capture_output=True, text=True, check=True).stdout.splitlines()

    @staticmethod
    def speaking(language):
        # A Mac's language for one program, as its last arguments.
        return ['-AppleLanguages', f'({language})'] if language else []

    @classmethod
    def name(cls, macos=None, restarts=0):
        # The game's folder for that macOS text; each restart gives the GPU another registry ID.
        return hashlib.sha256(f'dxmt-render-cache-v1|ow2-source-v1|{macos or cls.macos}|{int(cls.registry) - 41 * restarts}|{cls.gpu}'.encode()).hexdigest()

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='ow2-pipeline-helper-')
        self.base = Path(self.temp.name).resolve()
        self.addCleanup(self.temp.cleanup)
        self.helpers = self.base / 'Helpers'; self.helpers.mkdir()
        shutil.copy2(Path(self.build.name) / 'ow2-pipeline', self.helpers)
        for name, text in (('pipeline-prepare', PREPARE), ('pipeline-warm', WARM)):
            (self.helpers / name).write_text(text); (self.helpers / name).chmod(0o755)
        (self.helpers / 'fit').write_text('100000')
        self.root = self.base / 'User Directory With Spaces/Overwatch2Mac'
        self.folder = self.root / 'cache/pipelines' / self.folder_name
        for name in ('recipes', 'libraries', 'archives'): (self.folder / name).mkdir(parents=True)
        (self.root / 'home').mkdir()

    def recipes(self, count, cost=50000, age=0, library=0, shared=None):
        # library: each recipe's own library of that size; shared: a library it also uses.
        keys = [secrets.token_hex(32) for _ in range(count)]
        moment = time.time() - age
        for key in keys:
            recipe = {'vertex': {'library': self.library(library)} if library else {}}
            if shared: recipe['fragment'] = {'library': shared}
            path = self.folder / 'recipes' / (key + '.json')
            path.write_text(json.dumps({'recipe': recipe, 'cost_us': cost})); os.utime(path, (moment, moment))
        return keys

    def library(self, size):
        key = secrets.token_hex(32); self.pad(self.folder / 'libraries' / (key + '.air'), size)
        return key

    def pad(self, path, size):
        # Sparse: counted at its full size without taking the disk space.
        with open(path, 'wb') as file: file.truncate(size)

    def run_helper(self, *extra, launch=False, language=None):
        # The archive is prepared after a session; a launch (with the game app) only
        # keeps what was learned and warms that app's cache.
        (self.helpers / 'calls').unlink(missing_ok=True)
        mode = [] if launch else ['--after-session']
        result = subprocess.run([str(self.helpers / 'ow2-pipeline'), *mode, str(self.root), *map(str, extra), *self.speaking(language)], capture_output=True, text=True, timeout=120)
        steps = [json.loads(line) for line in result.stdout.splitlines() if line.startswith('{')]
        calls = (self.helpers / 'calls').read_text().split('\n')[:-1] if (self.helpers / 'calls').exists() else []
        return result, steps, calls

    def prepared(self):
        return json.loads((self.folder / 'archive.json').read_text())['prepared_keys']

    def archives(self, *groups, damaged=()):
        # One archive per group of keys, in order; a damaged one's file doesn't match its hash.
        entries = []
        for keys in groups:
            data = json.dumps(keys).encode(); sha = hashlib.sha256(data).hexdigest()
            (self.folder / 'archives' / (sha + '.metallib')).write_bytes(b'damaged' if keys in damaged else data)
            entries.append({'sha256': sha, 'bytes': len(data), 'prepared_keys': keys})
        (self.folder / 'archive.json').write_text(json.dumps({'schema': 2, 'archives': entries,
            'prepared_keys': sorted({k for keys in groups for k in keys})}))

    def catalog(self):
        return json.loads((self.folder / 'archive.json').read_text())

    def record(self, name):
        # The progress record as a stand-in tool found it (PREPARE, WARM).
        return json.loads((self.helpers / name).read_text())

    def selections(self):
        path = self.helpers / 'selections'
        selections = [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []
        path.unlink(missing_ok=True)
        return selections

    def test_every_learned_pipeline_is_prepared_in_batches(self):
        # 3000 quick pipelines beside a full archive: one batch of 2048, then the rest.
        old = self.recipes(600, cost=150000, age=7 * 86400); self.archives(old)
        new = self.recipes(3000, cost=1000)
        result, steps, calls = self.run_helper()
        self.assertEqual(result.returncode, 0, result)
        self.assertEqual(calls, ['prepare 2048', 'verify 2048', 'prepare 952', 'verify 952'])
        self.assertIn('Prepared and verified 2048 learned pipelines; 2648 of 3600 ready', result.stdout)
        self.assertIn('Prepared and verified 952 learned pipelines; 3600 of 3600 ready', result.stdout)
        self.assertEqual(set(self.prepared()), set(old + new))
        self.assertEqual([len(a['prepared_keys']) for a in self.catalog()['archives']], [600, 2048, 952])
        self.assertEqual(steps[-1], {'graphics': 'done', 'ready': 3600, 'added': 3000, 'warmed': 0})
        self.assertEqual([s['graphics'] for s in steps if s['graphics'] != 'pipelines'],
                         ['learned', 'checking', 'preparing', 'verifying', 'preparing', 'verifying', 'done'])
        self.assertFalse((self.root / 'cache/preparing.json').exists())
        # While it ran, the record said how many were ready and listed the dozen built last.
        first, second = self.selections()[0::2]
        self.assertEqual(self.record('record-0'), {'ready': 2648, 'learned': 3600, 'recent': [[k[:12], 1.0, True] for k in first[-12:]]})
        self.assertEqual(self.record('record-1'), {'ready': 3600, 'learned': 3600, 'recent': [[k[:12], 1.0, True] for k in second[-12:]]})
        again, steps, calls = self.run_helper()
        self.assertEqual((again.returncode, calls), (0, []))
        self.assertIn('Learned pipelines are up to date', again.stdout)

    def test_the_list_of_the_dozen_prepared_last_carries_on_between_batches(self):
        # The main window lists the shaders just prepared (cache/preparing.json, `recent`):
        # the dozen handled last, oldest first, each as the pipelines events carry it. Three
        # fit a batch here, and a small archive is built again into the next batch, so the
        # list runs on from batch to batch and says which of them were built before.
        self.recipes(8, cost=50000000)
        result, steps, calls = self.run_helper()
        self.assertEqual(result.returncode, 0, result)
        self.assertEqual(calls, ['prepare 3', 'verify 3', 'prepare 6', 'verify 6', 'prepare 8', 'verify 8'])
        batches = self.selections()[0::2]
        handled, before = [], set()
        for number, batch in enumerate(batches):
            handled += [[key[:12], key not in before] for key in batch]; before |= set(batch)
            record = self.record('record-%d' % number)
            self.assertEqual((record['ready'], record['learned']), (len(before), 8))
            self.assertEqual([[key, new] for key, ms, new in record['recent']], handled[-12:])
            self.assertEqual({ms for key, ms, new in record['recent']}, {1.0})
        self.assertEqual([new for key, ms, new in self.record('record-2')['recent']], [False] + [True] * 3 + [False] * 6 + [True] * 2)

    def test_the_slowest_come_first_and_a_batch_holds_about_150_seconds(self):
        quick = self.recipes(100, cost=1000); slow = self.recipes(900, cost=200000)
        result, steps, calls = self.run_helper()
        self.assertEqual(result.returncode, 0, result)
        first, second = self.selections()[0::2]
        self.assertEqual(len(first), 750)  # 750 x 0.2 s
        self.assertLessEqual(set(first), set(slow))
        self.assertEqual(second[:150], [k for k in second if k in slow])
        self.assertEqual(set(self.prepared()), set(quick + slow))

    def test_small_and_damaged_archives_are_built_into_the_next_batch(self):
        # The game's own archives are small; one whose file is damaged is skipped by
        # the game. Both go into the next batch with what is new; a pipeline whose
        # recipe is gone can't be built again and leaves the pack.
        game = [self.recipes(100) for _ in range(3)]; damaged = self.recipes(700); full = self.recipes(600)
        gone = [secrets.token_hex(32) for _ in range(4)]
        self.archives(full, game[0], game[1] + gone, damaged, game[2], damaged=(damaged,))
        new = self.recipes(10)
        result, steps, calls = self.run_helper()
        self.assertEqual(result.returncode, 0, result)
        self.assertEqual(calls, ['prepare 1010', 'verify 1010'])
        self.assertEqual([len(a['prepared_keys']) for a in self.catalog()['archives']], [600, 1010])
        self.assertEqual(set(self.prepared()), set(full + sum(game, []) + damaged + new))
        self.assertEqual(sorted(p.name for p in (self.folder / 'archives').iterdir()),
                         sorted(a['sha256'] + '.metallib' for a in self.catalog()['archives']))
        # With nothing new, one small archive stays as it is, and two are merged.
        self.archives(full + damaged + new + game[0] + game[1], game[2])
        self.assertEqual(self.run_helper()[2], [])
        self.archives(full + damaged + new, game[0], game[1] + game[2])
        result, steps, calls = self.run_helper()
        self.assertEqual(calls, ['prepare 300', 'verify 300'])
        self.assertEqual([len(a['prepared_keys']) for a in self.catalog()['archives']], [1310, 300])

    def test_the_pack_is_kept_slowest_first_and_summarized_for_settings(self):
        # The game loads the pack's parts in order, as much as Shader memory allows, so a new
        # part of slower pipelines goes before one of faster pipelines (by recorded build time
        # per byte). Settings reads each part's size and count from cache/pack.json.
        fast = self.recipes(600, cost=20000)
        self.archives(fast)
        catalog = self.catalog(); catalog['archives'][0]['bytes'] = 600 * 150000
        (self.folder / 'archive.json').write_text(json.dumps(catalog))
        slow = self.recipes(600, cost=200000)
        result, steps, calls = self.run_helper()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        parts = self.catalog()['archives']
        self.assertEqual([set(part['prepared_keys']) for part in parts], [set(slow), set(fast)])
        summary = json.loads((self.root / 'cache/pack.json').read_text())
        self.assertEqual(summary, {'schema': 1, 'parts': [[600 * 150000, 600], [600 * 150000, 600]]})
        # A launch writes it as well, and with no pack there is none.
        (self.root / 'cache/pack.json').unlink()
        self.assertEqual(self.run_helper(launch=True)[0].returncode, 0)
        self.assertEqual(json.loads((self.root / 'cache/pack.json').read_text()), summary)
        (self.folder / 'archive.json').unlink()
        self.run_helper(launch=True)
        self.assertFalse((self.root / 'cache/pack.json').exists())

    def test_nothing_learned_is_forgotten_and_no_size_limit_applies(self):
        # Before 1.4, over 320 MiB learned the least recently used were forgotten, and
        # over 384 MiB in the folder no archive was saved.
        old = self.recipes(600, cost=150000, age=20 * 86400, library=1048576); self.archives(old)
        new = self.recipes(40, cost=2000, age=10 * 86400)
        self.pad(self.folder / 'padding', 900 * 1048576)
        result, steps, calls = self.run_helper(launch=True)
        self.assertEqual(result.returncode, 0, result)
        self.assertNotIn('Forgot', result.stdout)
        result, steps, calls = self.run_helper()
        self.assertEqual(result.returncode, 0, result)
        self.assertEqual(calls, ['prepare 40', 'verify 40'])
        self.assertEqual(len(list((self.folder / 'recipes').glob('*.json'))), 640)
        self.assertEqual(len(self.prepared()), 640)

    def test_an_archive_the_tool_did_not_save_keeps_the_cache(self):
        old = self.recipes(600, age=7 * 86400); self.archives(old); self.recipes(20, cost=200000)
        (self.helpers / 'nosave').write_text('')
        result, steps, calls = self.run_helper()
        self.assertEqual(result.returncode, 0, result)
        self.assertEqual(calls, ['prepare 20'])
        self.assertIn('Archive not saved; existing cache kept', result.stdout)
        self.assertEqual(self.prepared(), sorted(old))
        self.assertEqual(steps[-1], {'graphics': 'done', 'ready': 600, 'added': 0, 'warmed': 0})

    def test_a_pipeline_finished_after_the_deadline_goes_into_the_next_batch(self):
        old = self.recipes(600, age=7 * 86400); self.archives(old); self.recipes(20, cost=200000)
        (self.helpers / 'deadline').write_text('')
        result, steps, calls = self.run_helper()
        self.assertEqual(result.returncode, 0, result)
        # The batch of 19 is small, so the next one builds it again with the last.
        self.assertEqual(calls, ['prepare 20', 'verify 19', 'prepare 20', 'verify 20'])
        self.assertIn('Prepared and verified 19', result.stdout)
        self.assertEqual([len(a['prepared_keys']) for a in self.catalog()['archives']], [600, 20])
        self.assertEqual(steps[-1], {'graphics': 'done', 'ready': 620, 'added': 20, 'warmed': 0})

    def test_a_pipeline_that_fails_to_build_waits_for_the_next_session(self):
        old = self.recipes(600, age=7 * 86400); self.archives(old); new = self.recipes(20, cost=200000)
        (self.helpers / 'fail').write_text(new[0])
        result, steps, calls = self.run_helper()
        self.assertEqual(result.returncode, 0, result)
        self.assertEqual(calls, ['prepare 20', 'verify 19'])
        self.assertEqual(steps[-1], {'graphics': 'done', 'ready': 619, 'added': 19, 'warmed': 0})
        (self.helpers / 'fail').unlink()
        result, steps, calls = self.run_helper()
        self.assertEqual(calls, ['prepare 20', 'verify 20'])
        self.assertEqual(len(self.prepared()), 620)

    def test_a_launch_prepares_no_archive_and_reports_what_the_last_session_added(self):
        # Preparing takes minutes, so it happens after a session; a launch reports what
        # that added, once, without running the tool.
        old = self.recipes(600, age=7 * 86400); self.archives(old); self.recipes(20, cost=200000)
        result, steps, calls = self.run_helper(launch=True)
        self.assertEqual(result.returncode, 0, result)
        self.assertEqual(calls, [])
        self.assertIn('prepared after the session', result.stdout)
        self.assertEqual(steps, [{'graphics': 'learned', 'learned': 620, 'ready': 600},
                                 {'graphics': 'done', 'ready': 600, 'added': 0, 'warmed': 0}])
        result, steps, calls = self.run_helper()
        self.assertEqual(calls, ['prepare 20', 'verify 20'])
        self.assertEqual(steps[-1], {'graphics': 'done', 'ready': 620, 'added': 20, 'warmed': 0})
        self.assertEqual(self.run_helper(launch=True)[1][-1], {'graphics': 'done', 'ready': 620, 'added': 20, 'warmed': 0})
        self.assertEqual(self.run_helper(launch=True)[1][-1], {'graphics': 'done', 'ready': 620, 'added': 0, 'warmed': 0})

    def test_the_game_apps_shader_cache_is_warmed_once_per_app_macos_and_gpu(self):
        identifier = 'org.overwatch2mac.helper-test-' + secrets.token_hex(4)
        cache = self.caches / identifier / 'com.apple.metal'
        self.addCleanup(shutil.rmtree, self.caches / identifier, True)
        app = self.base / 'Overwatch.app'; (app / 'Contents').mkdir(parents=True)
        (app / 'Contents/Info.plist').write_bytes(plistlib.dumps({'CFBundleIdentifier': identifier}))
        keys = self.recipes(50)
        result, steps, _ = self.run_helper(app, launch=True)
        self.assertEqual(result.returncode, 0, result)
        self.assertIn('Warmed 50 learned pipelines for ' + identifier, result.stdout)
        self.assertEqual([s['graphics'] for s in steps][:3], ['learned', 'warming', 'pipelines'])
        self.assertEqual(steps[1], {'graphics': 'warming', 'target': 50})
        self.assertEqual(sum(len(s['items']) for s in steps if s['graphics'] == 'pipelines' and not s['items'][0][2]), 50)
        self.assertEqual(steps[-1]['warmed'], 50)
        self.assertEqual(sorted((cache / 'functions.data').read_text().split()), sorted(keys))
        marker = self.root / 'cache/warmed.json'
        self.assertEqual(json.loads(marker.read_text()), {'app': identifier, 'macos': self.macos, 'gpu': self.gpu})
        self.assertEqual(list((self.root / 'tmp').glob('warm-log-*')), [])
        # Warmed already: later sessions skip it.
        again, steps, _ = self.run_helper(app, launch=True)
        self.assertNotIn('warming', [s['graphics'] for s in steps])
        self.assertEqual(steps[-1]['warmed'], 0)
        # A macOS update, or macOS clearing its caches, starts it again.
        marker.write_text(json.dumps({'app': identifier, 'macos': 'Version 26.0 (Build 25A354)', 'gpu': self.gpu}))
        self.assertIn('Warmed 50', self.run_helper(app, launch=True)[0].stdout)
        shutil.rmtree(cache)
        self.assertIn('Warmed 50', self.run_helper(app, launch=True)[0].stdout)
        # Without Game Mode the game is not its own app: nothing to warm.
        marker.unlink()
        self.assertNotIn('warming', [s['graphics'] for s in self.run_helper(launch=True)[1]])

    def test_after_a_session_every_learned_pipeline_is_warmed_every_time(self):
        # The game loads only part of a large pack (pipeline_cache.c), so after each
        # session every learned pipeline also goes into the game app's own shader cache,
        # after the pack's batches, whatever the once-per-macOS marker says.
        identifier = 'org.overwatch2mac.helper-test-' + secrets.token_hex(4)
        cache = self.caches / identifier / 'com.apple.metal'
        self.addCleanup(shutil.rmtree, self.caches / identifier, True)
        app = self.base / 'Overwatch.app'; (app / 'Contents').mkdir(parents=True)
        (app / 'Contents/Info.plist').write_bytes(plistlib.dumps({'CFBundleIdentifier': identifier}))
        old = self.recipes(600, age=7 * 86400); self.archives(old); new = self.recipes(20, cost=200000)
        result, steps, calls = self.run_helper(app)
        self.assertEqual(result.returncode, 0, result)
        self.assertEqual(calls, ['prepare 20', 'verify 20'])
        self.assertIn('Warmed 620 learned pipelines for ' + identifier, result.stdout)
        self.assertLess(result.stdout.index('Prepared and verified'), result.stdout.index('Warmed'))
        self.assertEqual(sorted((cache / 'functions.data').read_text().split()), sorted(old + new))
        self.assertEqual(steps[-1], {'graphics': 'done', 'ready': 620, 'added': 20, 'warmed': 620})
        again, steps, calls = self.run_helper(app)
        self.assertEqual(calls, [])
        self.assertIn('Warmed 620', again.stdout)

    def test_the_list_of_the_dozen_prepared_last_runs_through_the_warm_up_after_a_session(self):
        # The warm-up that follows the batches goes on for a while with every pipeline
        # ready: the list keeps moving, with the ones it is putting into the game app's cache.
        identifier = 'org.overwatch2mac.helper-test-' + secrets.token_hex(4)
        self.addCleanup(shutil.rmtree, self.caches / identifier, True)
        app = self.base / 'Overwatch.app'; (app / 'Contents').mkdir(parents=True)
        (app / 'Contents/Info.plist').write_bytes(plistlib.dumps({'CFBundleIdentifier': identifier}))
        old = self.recipes(600, age=7 * 86400); self.archives(old); new = self.recipes(20, cost=200000)
        (self.helpers / 'slow').write_text('')
        result, steps, calls = self.run_helper(app)
        self.assertEqual(result.returncode, 0, result)
        self.assertIn('Warmed 620 learned pipelines for ' + identifier, result.stdout)
        self.assertEqual(self.record('record-0')['recent'], [[k[:12], 1.0, True] for k in self.selections()[0][-12:]])
        # The warm-up takes the costliest first, then by key: the last dozen are the older ones'.
        self.assertEqual(self.record('record-warm'), {'ready': 620, 'learned': 620, 'recent': [[k[:12], 1.5, False] for k in sorted(old)[-12:]]})
        self.assertFalse((self.root / 'cache/preparing.json').exists())

    def test_without_game_mode_wines_own_loaders_cache_is_warmed(self):
        # Without Game Mode the game runs as Wine's own loader (REC-51), an x86_64 program whose
        # identifier is in its own file (CrossOver's loader embeds an Info.plist); macOS keeps its
        # compiled shaders apart from the game app's.
        identifier = 'org.overwatch2mac.helper-test-' + secrets.token_hex(4)
        cache = self.caches / identifier / 'com.apple.metal'
        self.addCleanup(shutil.rmtree, self.caches / identifier, True)
        info = self.base / 'loader-Info.plist'; info.write_bytes(plistlib.dumps({'CFBundleIdentifier': identifier}))
        loader = self.base / 'engine/lib/wine/x86_64-unix/wine'; loader.parent.mkdir(parents=True)
        subprocess.run(['/usr/bin/clang', '-arch', 'x86_64', '-x', 'c', '-', '-o', str(loader), f'-Wl,-sectcreate,__TEXT,__info_plist,{info}'],
                       input='int main(void){return 0;}\n', text=True, check=True)
        keys = self.recipes(30)
        result, steps, _ = self.run_helper(loader, launch=True)
        self.assertEqual(result.returncode, 0, result)
        self.assertIn('Warmed 30 learned pipelines for ' + identifier, result.stdout)
        self.assertEqual(sorted((cache / 'functions.data').read_text().split()), sorted(keys))
        self.assertEqual(json.loads((self.root / 'cache/warmed.json').read_text())['app'], identifier)
        # Switching Game Mode on names another program, whose cache is warmed in turn.
        other = 'org.overwatch2mac.helper-test-' + secrets.token_hex(4)
        self.addCleanup(shutil.rmtree, self.caches / other, True)
        app = self.base / 'Overwatch.app'; (app / 'Contents').mkdir(parents=True)
        (app / 'Contents/Info.plist').write_bytes(plistlib.dumps({'CFBundleIdentifier': other}))
        self.assertIn('Warmed 30 learned pipelines for ' + other, self.run_helper(app, launch=True)[0].stdout)
        # A program without an identifier of its own is not warmed.
        bare = self.base / 'bare'
        subprocess.run(['/usr/bin/clang', '-arch', 'x86_64', '-x', 'c', '-', '-o', str(bare)], input='int main(void){return 0;}\n', text=True, check=True)
        (self.root / 'cache/warmed.json').unlink()
        self.assertNotIn('warming', [s['graphics'] for s in self.run_helper(bare, launch=True)[1]])

    def test_an_unusable_game_app_is_not_warmed(self):
        self.recipes(5)
        for identifier in ('../escape', '.hidden', 'a/b', ''):
            app = self.base / 'Overwatch.app'; shutil.rmtree(app, ignore_errors=True); (app / 'Contents').mkdir(parents=True)
            (app / 'Contents/Info.plist').write_bytes(plistlib.dumps({'CFBundleIdentifier': identifier}))
            result, steps, _ = self.run_helper(app, launch=True)
            self.assertEqual(result.returncode, 0, result)
            self.assertNotIn('warming', [s['graphics'] for s in steps], identifier)
        self.assertFalse((self.root / 'cache/warmed.json').exists())

    def macos_update(self):
        # The game names its folder after the macOS version, so after an update the folder of
        # the earlier macOS is one consolidate() can't match: any other name stands in for it.
        earlier = self.folder.parent / secrets.token_hex(32); self.folder.rename(earlier)
        return earlier

    def test_after_a_macos_update_launches_play_with_the_earlier_archives_until_a_session_ends(self):
        # REC-77. The folder of the earlier macOS moves into this macOS's with its archives, listed
        # as from the earlier macOS: the game tries them and builds whatever doesn't fit. A launch
        # (Play Now) keeps them and holds Battle.net back for no warm-up. The preparation after the
        # session, which Optimize Now also runs, removes them and prepares every learned pipeline
        # again, then records that the pack is complete for this macOS and GPU.
        identifier = 'org.overwatch2mac.helper-test-' + secrets.token_hex(4)
        self.addCleanup(shutil.rmtree, self.caches / identifier, True)
        app = self.base / 'Overwatch.app'; (app / 'Contents').mkdir(parents=True)
        (app / 'Contents/Info.plist').write_bytes(plistlib.dumps({'CFBundleIdentifier': identifier}))
        old = self.recipes(600, age=7 * 86400); self.archives(old); new = self.recipes(20, cost=200000)
        hashes = [a['sha256'] for a in self.catalog()['archives']]
        (self.root / 'cache/warmed.json').write_text(json.dumps({'app': identifier, 'macos': 'Version 26.5 (Build 25F71)', 'gpu': self.gpu}))
        earlier = self.macos_update()
        for attempt in range(2):
            result, steps, calls = self.run_helper(app, launch=True)
            self.assertEqual(result.returncode, 0, result)
            self.assertEqual(calls, [])
            self.assertNotIn('warming', [s['graphics'] for s in steps])
            self.assertEqual(steps[-1], {'graphics': 'done', 'ready': 600, 'added': 0, 'warmed': 0})
            self.assertEqual([a['sha256'] for a in self.catalog()['archives']], hashes)
            self.assertTrue((self.folder / 'archives' / (hashes[0] + '.metallib')).exists())
            self.assertEqual(json.loads((self.folder / 'earlier-macos.json').read_text()), {'schema': 1, 'archives': hashes})
            self.assertFalse((self.root / 'cache/optimized.json').exists())
        self.assertFalse(earlier.exists())
        result, steps, calls = self.run_helper(app)
        self.assertEqual(result.returncode, 0, result)
        self.assertIn('Archives from an earlier macOS removed', result.stdout)
        self.assertEqual(calls, ['prepare 620', 'verify 620'])
        self.assertEqual(set(self.prepared()), set(old + new))
        self.assertFalse((self.folder / 'earlier-macos.json').exists())
        self.assertFalse((self.folder / 'archives' / (hashes[0] + '.metallib')).exists())
        self.assertEqual(steps[-1], {'graphics': 'done', 'ready': 620, 'added': 620, 'warmed': 620})
        self.assertEqual(json.loads((self.root / 'cache/optimized.json').read_text()), {'macos': self.macos, 'gpu': self.gpu})
        self.assertEqual(json.loads((self.root / 'cache/warmed.json').read_text())['macos'], self.macos)

    def test_the_first_launch_after_a_macos_update_moves_the_folder_and_keeps_its_archives(self):
        old = self.recipes(600, age=7 * 86400); self.archives(old)
        self.macos_update()
        result, steps, calls = self.run_helper(launch=True)
        self.assertEqual(result.returncode, 0, result)
        self.assertIn('moved other_macos', result.stdout)
        self.assertIn('Playing with archives from an earlier macOS', result.stdout)
        self.assertEqual(steps[0], {'graphics': 'kept', 'folders': 1, 'added': 0})
        self.assertEqual(set(self.prepared()), set(old))

    def rename(self, name):
        # The learned folder under another name; the tests' own paths follow it.
        folder = self.folder.parent / name; self.folder.rename(folder); self.folder = folder

    def begun_by_the_game(self, name, learned):
        # A folder the game began for itself: what it learned, and no pack.
        folder = self.folder.parent / name
        for part in ('recipes', 'libraries', 'archives'): (folder / part).mkdir(parents=True)
        for key in learned: (folder / 'recipes' / (key + '.json')).write_text(json.dumps({'recipe': {'vertex': {}}, 'cost_us': 50000}))
        return folder

    def test_the_folder_is_the_one_the_game_opens_whatever_the_macs_language(self):
        # #104: the game gets macOS's name in the Mac's language and names its folder after it. The helper
        # got English, so on most Macs not in English the game never found the pack.
        old = self.recipes(3); self.archives(old); names = {}
        for language in LANGUAGES:
            registry, macos, gpu = self.game_names(language); names[language] = macos
            self.assertEqual((registry, gpu), (self.registry, self.gpu))
            self.rename(self.name(macos))
            for launch in (True, False):
                result, steps, calls = self.run_helper(launch=launch, language=language)
                self.assertEqual((result.returncode, calls), (0, []), (language, result))
                # The very folder: nothing kept from another, and its pack is this macOS's.
                self.assertEqual(steps[0], {'graphics': 'learned', 'learned': 3, 'ready': 3}, (language, result))
            self.assertEqual([f.name for f in self.folder.parent.iterdir()], [self.name(macos)], language)
        # The languages do differ here, or this proves nothing.
        self.assertGreater(len(set(names.values())), 20, names)
        self.assertTrue(all(self.macos.split()[1] in name for name in names.values()), names)

    def test_the_pack_an_earlier_recall_named_in_english_is_kept_and_found(self):
        # The first 2.1 on a Mac in Korean, with what 2.0 left: the pack in a folder with macOS's English
        # name and, after a session cut short, a folder the game began for itself. Also after a restart.
        # Without records the English name is worked out; the warm-up's record is another way to it.
        english, korean = self.game_names('en')[1], self.game_names('ko')[1]
        self.assertNotEqual(english, korean)
        old = self.recipes(600, age=7 * 86400); self.archives(old); self.rename(self.name(english))
        (self.root / 'cache/warmed.json').write_text(json.dumps({'app': 'x', 'macos': english, 'gpu': self.gpu}))
        pack = self.catalog()['archives']; learned = list(old)
        for restarts, begun, moved in ((0, False, 'same_macos'), (1, False, 'same_macos'), (0, True, 'pack'), (1, True, 'same_macos')):
            with self.subTest(restarts=restarts, begun=begun):
                self.rename(self.name(english, restarts))
                fresh = [secrets.token_hex(32) for _ in range(4)] if begun else []
                if begun: self.begun_by_the_game(self.name(korean, restarts), fresh + old[:2])
                learned += fresh
                result, steps, calls = self.run_helper(launch=True, language='ko')
                self.folder = self.folder.parent / self.name(korean)
                self.assertEqual((result.returncode, calls), (0, []), result)
                self.assertIn(f'moved {moved}, {len(fresh)} added', result.stdout)
                self.assertNotIn('earlier macOS', result.stdout)
                self.assertEqual([f.name for f in self.folder.parent.iterdir()], [self.name(korean)])
                self.assertEqual(self.catalog()['archives'], pack)
                self.assertTrue(all((self.folder / 'archives' / (a['sha256'] + '.metallib')).exists() for a in pack))
                self.assertEqual({f.stem for f in (self.folder / 'recipes').iterdir()}, set(learned))
                self.assertFalse((self.folder / 'earlier-macos.json').exists())
        # The preparation after the match adds only what is new, and records this macOS.
        result, steps, calls = self.run_helper(language='ko')
        self.assertEqual(calls, ['prepare 8', 'verify 8'])
        self.assertEqual(json.loads((self.root / 'cache/optimized.json').read_text()), {'macos': korean, 'gpu': self.gpu})
        # The Mac's language changes: the record has macOS's name in the old one, and the pack stays.
        self.rename(self.name(korean, 1)); (self.root / 'cache/warmed.json').unlink()
        result, steps, calls = self.run_helper(language='ja')
        self.folder = self.folder.parent / self.name(self.game_names('ja')[1])
        self.assertIn('moved same_macos, 0 added, 0 removed', result.stdout)
        self.assertEqual((calls, len(self.prepared())), ([], 608))

    def test_a_cache_warmed_before_the_language_changed_is_not_warmed_again(self):
        identifier = 'org.overwatch2mac.helper-test-' + secrets.token_hex(4)
        self.addCleanup(shutil.rmtree, self.caches / identifier, True)
        app = self.base / 'Overwatch.app'; (app / 'Contents').mkdir(parents=True)
        (app / 'Contents/Info.plist').write_bytes(plistlib.dumps({'CFBundleIdentifier': identifier}))
        self.recipes(3); (self.caches / identifier / 'com.apple.metal').mkdir(parents=True)
        for macos, warmed in ((self.game_names('en')[1], 0), ('Version 26.5 (Build 25F71)', 3)):
            (self.root / 'cache/warmed.json').write_text(json.dumps({'app': identifier, 'macos': macos, 'gpu': self.gpu}))
            result, steps, calls = self.run_helper(app, launch=True, language='ko')
            self.assertEqual(steps[-1]['warmed'], warmed, (macos, result))

    def test_archives_another_gpu_built_are_not_kept(self):
        # A folder moved from another Mac (Migration Assistant): its GPU's code can't fit this one.
        old = self.recipes(600, age=7 * 86400); self.archives(old)
        (self.root / 'cache/optimized.json').write_text(json.dumps({'macos': self.macos, 'gpu': 'Apple M9 Ultra'}))
        self.macos_update()
        result, steps, calls = self.run_helper(launch=True)
        self.assertEqual(result.returncode, 0, result)
        self.assertIn('moved other_macos', result.stdout)
        self.assertFalse((self.folder / 'archive.json').exists())
        self.assertFalse((self.folder / 'earlier-macos.json').exists())
        self.assertEqual(list((self.folder / 'archives').iterdir()), [])
        self.assertEqual(steps[-1], {'graphics': 'done', 'ready': 0, 'added': 0, 'warmed': 0})

    def test_rebuild_shaders_prepares_every_learned_pipeline_again_and_forgets_none(self):
        # Settings › Graphics › Rebuild Shaders: the worker leaves cache/rebuild-shaders; a launch
        # plays with the pack as it is, and the next preparation removes it and builds all again.
        old = self.recipes(600, age=7 * 86400); new = self.recipes(20, cost=200000); self.archives(old + new)
        hashes = [a['sha256'] for a in self.catalog()['archives']]
        request = self.root / 'cache/rebuild-shaders'; request.write_text('')
        result, steps, calls = self.run_helper(launch=True)
        self.assertEqual((calls, [a['sha256'] for a in self.catalog()['archives']]), ([], hashes))
        self.assertTrue(request.exists())
        result, steps, calls = self.run_helper()
        self.assertEqual(result.returncode, 0, result)
        self.assertIn('Rebuild requested', result.stdout)
        self.assertEqual(calls, ['prepare 620', 'verify 620'])
        self.assertEqual(set(self.prepared()), set(old + new))
        self.assertFalse((self.folder / 'archives' / (hashes[0] + '.metallib')).exists())
        self.assertFalse(request.exists())
        self.assertEqual(len(list((self.folder / 'recipes').glob('*.json'))), 620)
        self.assertEqual(steps[-1], {'graphics': 'done', 'ready': 620, 'added': 620, 'warmed': 0})
        # Done once: the next preparation finds nothing to do.
        self.assertIn('up to date', self.run_helper()[0].stdout)

    def test_only_a_completed_preparation_records_the_macos_and_gpu_it_was_for(self):
        old = self.recipes(600, age=7 * 86400); self.archives(old); self.recipes(20, cost=200000)
        record = self.root / 'cache/optimized.json'
        (self.helpers / 'nosave').write_text('')
        self.assertEqual(self.run_helper()[0].returncode, 0)
        self.assertFalse(record.exists())
        (self.helpers / 'nosave').unlink()
        self.run_helper(launch=True)
        self.assertFalse(record.exists())
        result, steps, calls = self.run_helper()
        self.assertEqual(calls, ['prepare 20', 'verify 20'])
        self.assertEqual(json.loads(record.read_text()), {'macos': self.macos, 'gpu': self.gpu})
        # Nothing new to prepare is complete too.
        record.unlink()
        self.assertIn('up to date', self.run_helper()[0].stdout)
        self.assertEqual(json.loads(record.read_text()), {'macos': self.macos, 'gpu': self.gpu})


if __name__ == '__main__':
    unittest.main()

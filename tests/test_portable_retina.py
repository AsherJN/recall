"""Run the real setup worker with a fixture registry tool; never launch a game."""
import json
import shutil
import subprocess
import sys
import time
import unittest
import test_portable_setup as setup


class RetinaSetup(unittest.TestCase):
    setUpClass = classmethod(setup.NativeSetup.setUpClass.__func__)
    tearDownClass = classmethod(setup.NativeSetup.tearDownClass.__func__)
    setUp = setup.NativeSetup.setUp
    call = setup.NativeSetup.call

    def fixture(self, registry, *, busy=False, fail=False, no_write=False):
        self.call('status')
        engine = self.root/'runtimes/v1/bin'
        engine.mkdir(parents=True)
        (engine.parent/'runtime.json').write_text('{}')
        (self.root/'state.json').write_text(json.dumps({'schema':1,'active_runtime':'v1'}))
        self.registry = self.root/'environment/user.reg'
        self.registry.parent.mkdir()
        self.registry.write_text(registry)
        server = engine/'wineserver'
        if busy:
            # A Wine server that runs, and "wineserver -w" waiting for it: the same program twice, as
            # with a real engine. macOS names a program by its own file, which a script isn't.
            source = self.base/'server.c'
            source.write_text('#include <unistd.h>\nint main(void){sleep(60);return 0;}\n')
            subprocess.run(['clang', '-o', str(server), str(source)], check=True)
            running = subprocess.Popen([str(server)])
            self.addCleanup(lambda: (running.kill(), running.wait()))
        else: server.write_text('#!/bin/sh\nexit 0\n')
        server.chmod(0o755)
        wine = engine/'wine'
        wine.write_text(f'#!{sys.executable}\n' + '''import os, sys
from pathlib import Path
p=Path(os.environ['WINEPREFIX'])/'user.reg'
expected=['reg.exe','add',r'HKCU\\Software\\Wine\\Mac Driver','/v','RetinaMode','/t','REG_SZ','/d','Y','/f']
assert sys.argv[1:]==expected, sys.argv
''' + ('sys.exit(1)\n' if fail else '' if no_write else '''text=p.read_text().replace('"RetinaMode"="N"','"RetinaMode"="Y"')
if '"RetinaMode"="Y"' not in text:
    text+='\\n[Software\\\\\\\\Wine\\\\\\\\Mac Driver] 1\\n"RetinaMode"="Y"\\n'
p.write_text(text)
'''))
        wine.chmod(0o755)

    def test_missing_setting_is_backed_up_and_migrated_idempotently(self):
        original='WINE REGISTRY Version 2\n\n[Unrelated] 1\n"Keep"="yes"\n'
        self.fixture(original)
        events=self.call('repair-retina')
        self.assertEqual(events[-1]['stage'],'retina_configured')
        self.assertIn('"Keep"="yes"',self.registry.read_text())
        backup=self.root/'settings-backup/before-retina-user.reg'
        self.assertEqual(backup.read_text(),original)
        before=self.registry.stat().st_mtime_ns
        self.assertEqual(self.call('repair-retina'),[])
        self.assertEqual(self.registry.stat().st_mtime_ns,before)
        self.assertEqual(backup.read_text(),original)

    def test_disabled_setting_is_corrected_without_changing_other_values(self):
        original='WINE REGISTRY Version 2\n\n[Software\\\\Wine\\\\Mac Driver] 1\n"RetinaMode"="N"\n"Other"="keep"\n'
        self.fixture(original)
        self.call('repair-retina')
        self.assertEqual(self.registry.read_text(),original.replace('"N"','"Y"'))

    def test_setting_in_another_section_does_not_skip_migration(self):
        self.fixture('[Unrelated]\n"RetinaMode"="Y"\n',no_write=True)
        self.assertEqual(self.call('repair-retina',success=False)[-1]['code'],'retina_configuration_failed')

    def test_busy_environment_is_preserved(self):
        original='WINE REGISTRY Version 2\n'
        self.fixture(original,busy=True)
        self.assertEqual(self.call('repair-retina',success=False)[-1]['code'],'close_game_before_setup')
        self.assertEqual(self.registry.read_text(),original)
        self.assertFalse((self.root/'settings-backup').exists())

    def test_an_engine_slow_to_start_is_not_an_open_game(self):
        # macOS checks a new engine before it runs: 14 seconds on the owner's Mac, where an update then
        # said to close Battle.net and Overwatch with neither open (December 25, 2026).
        self.fixture('WINE REGISTRY Version 2\n')
        (self.root/'runtimes/v1/bin/wineserver').write_text('#!/bin/sh\n[ "$1" = -w ] && sleep 7\nexit 0\n')
        # Another program's Wine server says nothing about this installation.
        other = self.base/'CrossOver/bin/wineserver'; other.parent.mkdir(parents=True); shutil.copy('/bin/sleep', other)
        bystander = subprocess.Popen([str(other), '60']); self.addCleanup(lambda: (bystander.kill(), bystander.wait()))
        self.assertEqual(self.call('repair-retina')[-1]['stage'], 'retina_configured')

    def test_no_answer_and_no_server_is_a_failed_check(self):
        self.fixture('WINE REGISTRY Version 2\n')
        (self.root/'runtimes/v1/bin/wineserver').write_text('#!/bin/sh\nexec /bin/sleep 60\n')
        self.binary = self.base/'impatient'/'ow2-setup'
        setup.build(self.binary, setup.ROOT/'runtime/toolchains/libarchive-3.7.7', defines=['SERVER_START_SECONDS=7'])
        began = time.monotonic()
        self.assertEqual(self.call('repair-retina', success=False)[-1]['code'], 'session_check_failed')
        self.assertLess(time.monotonic()-began, 20)

    def test_failed_registry_tool_keeps_backup_and_can_retry(self):
        original='WINE REGISTRY Version 2\n'
        self.fixture(original,fail=True)
        self.assertEqual(self.call('repair-retina',success=False)[-1]['code'],'retina_configuration_failed')
        self.assertEqual((self.root/'settings-backup/before-retina-user.reg').read_text(),original)
        wine=self.root/'runtimes/v1/bin/wine'
        wine.write_text(wine.read_text().replace('sys.exit(1)', '''p.write_text(p.read_text()+'\\n[Software\\\\\\\\Wine\\\\\\\\Mac Driver] 1\\n"RetinaMode"="Y"\\n')'''))
        self.call('repair-retina')
        self.assertEqual((self.root/'settings-backup/before-retina-user.reg').read_text(),original)

    def test_setting_follows_the_main_display(self):
        # Retina mode suits a Retina main display; on one macOS draws at a pixel a point
        # (most external monitors) it made Wine see the screen at twice its size (REC-45).
        original='WINE REGISTRY Version 2\n\n[Software\\\\Wine\\\\Mac Driver] 1\n"RetinaMode"="Y"\n"Other"="keep"\n'
        self.fixture(original)
        wine=self.root/'runtimes/v1/bin/wine'
        wine.write_text(f'#!{sys.executable}\n' + '''import os, re, sys
from pathlib import Path
p=Path(os.environ['WINEPREFIX'])/'user.reg'
value=Path(__file__).with_name('expected').read_text()
assert sys.argv[1:]==['reg.exe','add',r'HKCU\\Software\\Wine\\Mac Driver','/v','RetinaMode','/t','REG_SZ','/d',value,'/f'], sys.argv
p.write_text(re.sub(r'"RetinaMode"="[YN]"','"RetinaMode"="'+value+'"',p.read_text()))
''')
        self.addCleanup(setup.os.environ.__setitem__,'OW2_SETUP_TEST_DISPLAY_SCALE','2')
        for scale,value in (('1','N'),('1',None),('2','Y'),('2',None)):
            setup.os.environ['OW2_SETUP_TEST_DISPLAY_SCALE']=scale
            (wine.parent/'expected').write_text(value or 'unused')
            events=self.call('repair-retina')
            if value:
                self.assertEqual(events[-1],{'stage':'retina_configured','retina':value=='Y'})
                self.assertEqual(self.registry.read_text(),original.replace('"Y"',f'"{value}"'))
            else:  # already as the display wants: nothing to do
                self.assertEqual(events,[])

    def test_registry_symlink_is_rejected(self):
        self.fixture('WINE REGISTRY Version 2\n')
        external=self.base/'personal.reg'
        self.registry.rename(external)
        self.registry.symlink_to(external)
        self.assertEqual(self.call('repair-retina',success=False)[-1]['code'],'retina_configuration_failed')
        self.assertEqual(external.read_text(),'WINE REGISTRY Version 2\n')


if __name__=='__main__':
    unittest.main()

"""Settings › Advanced and the Rosetta check, through the real setup worker.

A fixture registry tool stands in for Wine's reg.exe: it edits user.reg the way Wine saves
it (escaped key names, long binary values wrapped across lines). No Wine or game runs.
"""
import base64
import hashlib
import json
import os
from pathlib import Path
import re
import select
import shutil
import signal
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unittest

import test_portable_setup as setup
from build_portable_setup import build

ROOT = Path(__file__).resolve().parents[1]
CONNECTIONS = r'Software\Microsoft\Windows\CurrentVersion\Internet Settings\Connections'
CERTIFICATE_KEY = r'Software\Microsoft\SystemCertificates\Root\Certificates\A99D5B79E9F1CDA59CDAB6373169D5353F5874C6'
ASSURED_ROOT_KEY = r'Software\Microsoft\SystemCertificates\Root\Certificates\0563B8630D62D75ABBC8AB1E4BDFB5A899B24D43'
DIRECT = bytes.fromhex('460000000100000001000000' + '00' * 24)
GAME_KEYBOARD = r'Software\Wine\AppDefaults\Overwatch.exe\Mac Driver'
BATTLENET_DEFAULTS = r'Software\Wine\AppDefaults\Battle.net.exe'
GAME_BROWSER_LIBRARIES = r'Software\Wine\AppDefaults\BlizzardBrowser.exe\DllOverrides'
WINE_BROWSER = r'Software\Wine\WineBrowser'
# What winebrowser.exe runs, the link added, for web (Browsers) and email (Mailers) links.
BROWSER_COMMAND = '/usr/bin/env -i PATH=/usr/bin:/bin /usr/bin/open'

# Wine's reg.exe, as far as Recall uses it: add a binary, string or DWORD value, delete a value or a
# key, and import a REGEDIT4 file of REG_MULTI_SZ values (saved as Wine saves them:
# str(7):"a\0b\0").
FAKE_REG = r'''import json, os, re, sys
from pathlib import Path
prefix=Path(os.environ['WINEPREFIX'])
with open(prefix.parent/'reg-calls.json','a') as log: log.write(json.dumps(sys.argv[1:])+'\n')
if sys.argv[1]!='reg.exe': sys.exit(0)  # the Battle.net installer
if (prefix.parent/'reg-fails').exists(): sys.exit(1)
args=sys.argv[2:]
path=prefix/'user.reg'
text=path.read_text()
sections=re.split(r'\n(?=\[)',text)
if args[0]=='import':
    source=Path(args[1][2:].replace('\\','/'))
    with open(prefix.parent/'reg-imports.txt','ab') as log: log.write(source.read_bytes())
    key,values=None,{}
    for line in source.read_text().splitlines():
        if line.startswith('['):
            assert line.startswith('[HKEY_CURRENT_USER\\'), line
            key=line[len('[HKEY_CURRENT_USER\\'):-1]
        elif line.startswith('"'):
            name,data=line[1:].split('"=',1)
            assert data.startswith('hex(7):'), data
            # A REGEDIT4 file's hex(7) data is its own single-byte text, as Wine reads it.
            raw=bytes.fromhex(data[7:].replace(',',''))
            assert raw.endswith(b'\0\0'), raw
            values[name]='str(7):"'+''.join(n+'\\0' for n in raw.decode('ascii').split('\0') if n)+'"'
    header='['+key.replace('\\','\\\\')+']'
    for i,s in enumerate(sections):
        if s.lower().startswith(header.lower()+' '):
            body=[l for l in s.split('\n') if not any(l.startswith('"%s"='%n) for n in values)]
            sections[i]='\n'.join(body).rstrip('\n')+'\n'+''.join('"%s"=%s\n'%item for item in values.items())
            break
    else: sections.append(header+' 1\n#time=1\n'+''.join('"%s"=%s\n'%item for item in values.items()))
    path.write_text('\n'.join(s.rstrip('\n')+'\n' for s in sections))
    sys.exit(0)
action,key=args[0],args[1]
assert key.startswith('HKCU\\'), key
key=key[5:]
header='['+key.replace('\\','\\\\')+']'
def ours(section): return section.lower().startswith(header.lower()+' ') or section.lower().startswith(header.lower()+'\n')
def below(section): return section.lower().startswith(header[:-1].lower()+'\\\\')
if action=='add':
    name=args[args.index('/v')+1]; kind=args[args.index('/t')+1]
    assert kind in ('REG_BINARY','REG_SZ','REG_DWORD'), kind
    if kind=='REG_SZ': value='"%s"="%s"'%(name,args[args.index('/d')+1])
    elif kind=='REG_DWORD': value='"%s"=dword:%08x'%(name,int(args[args.index('/d')+1],0))
    else:
        data=bytes.fromhex(args[args.index('/d')+1])
        hexed=','.join('%02x'%b for b in data)
        lines,line=[],'"%s"=hex:'%name
        for i,part in enumerate(hexed.split(',')):
            piece=part+(',' if i<len(data)-1 else '')
            if len(line)+len(piece)>79: lines.append(line+'\\'); line='  '
            line+=piece
        value='\n'.join(lines+[line])
    for i,s in enumerate(sections):
        if ours(s):
            body=[l for l in re.split(r'\n(?=\S)',s) if not l.startswith('"%s"='%name)]
            sections[i]='\n'.join(body).rstrip('\n')+'\n'+value+'\n'
            break
    else: sections.append(header+' 1\n#time=1\n'+value+'\n')
elif '/v' in args:
    name=args[args.index('/v')+1]
    for i,s in enumerate(sections):
        if ours(s):
            body=re.split(r'\n(?=\S)',s)
            kept=[l for l in body if not l.startswith('"%s"='%name)]
            if kept==body: sys.exit(1)
            sections[i]='\n'.join(kept).rstrip('\n')+'\n'
            break
    else: sys.exit(1)
else:
    kept=[s for s in sections if not ours(s) and not below(s)]
    if kept==sections: sys.exit(1)
    sections=kept
path.write_text('\n'.join(s.rstrip('\n')+'\n' for s in sections))
'''


def certificate(name='crossSignedG4'):
    """The certificate the worker embeds, decoded from its source."""
    source = (ROOT/'scripts/portable_korea.h').read_text()
    body = source.split(name + '=', 1)[1].split(';', 1)[0]
    return base64.b64decode(''.join(re.findall(r'@"([^"]*)"', body)))


def certificate_blob(der):
    return struct.pack('<III', 3, 1, 20) + hashlib.sha1(der).digest() + struct.pack('<III', 32, 1, len(der)) + der


class AdvancedSettings(unittest.TestCase):
    setUpClass = classmethod(setup.NativeSetup.setUpClass.__func__)
    tearDownClass = classmethod(setup.NativeSetup.tearDownClass.__func__)
    setUp = setup.NativeSetup.setUp
    call = setup.NativeSetup.call

    def fixture(self, registry='WINE REGISTRY Version 2\n;; All keys relative to \\\\User\\\\S-1-5-21\n\n#arch=win64\n\n'
                '[Software\\\\Wine\\\\Mac Driver] 1790620772\n#time=1dd4f78b421c0b8\n"RetinaMode"="Y"\n'):
        self.call('status')
        engine = self.root/'runtimes/v1/bin'
        engine.mkdir(parents=True)
        (engine.parent/'runtime.json').write_text('{}')
        (self.root/'state.json').write_text(json.dumps({'schema': 1, 'active_runtime': 'v1'}))
        self.registry = self.root/'environment/user.reg'
        self.registry.parent.mkdir()
        (self.registry.parent/'system.reg').write_text('WINE REGISTRY Version 2\n')
        self.registry.write_text(registry)
        (engine/'wineserver').write_text('#!/bin/sh\nexit 0\n')
        (engine/'wineserver').chmod(0o755)
        (engine/'wine').write_text(f'#!{sys.executable}\n' + FAKE_REG)
        (engine/'wine').chmod(0o755)

    def calls(self):
        log = self.root/'reg-calls.json'
        return [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []

    def client_started(self, launches):
        """A launch returns as soon as it has started Battle.net, and the stand-in notes its own start a
        moment later: a test that ends on a launch waits for that note, so nothing is still writing
        into the data folder when the folder is removed."""
        for _ in range(100):
            if sum(1 for call in self.calls() if call[0].endswith('Battle.net.exe')) >= launches:
                return
            time.sleep(0.05)

    def value(self, key, name):
        """A binary value as Wine's registry file holds it, continuation lines joined."""
        header = '[' + key.replace('\\', '\\\\') + ']'
        text = self.registry.read_text().replace('\\\n  ', '')
        for section in re.split(r'\n(?=\[)', text):
            if section.lower().startswith(header.lower()):
                found = re.search(r'^"' + re.escape(name) + r'"=hex:([0-9a-f,]*)$', section, re.M)
                return bytes.fromhex(found.group(1).replace(',', '')) if found else None
        return None

    def state(self):
        return json.loads((self.root/'state.json').read_text())

    def write_certificate_blob(self, blob, key=CERTIFICATE_KEY):
        header = '[' + key.replace('\\', '\\\\') + ']'
        sections = [s for s in re.split(r'\n(?=\[)', self.registry.read_text())
                    if not s.startswith(header)]
        sections.append(header + ' 1\n"Blob"=hex:' + ','.join('%02x' % b for b in blob) + '\n')
        self.registry.write_text('\n'.join(sections))

    def launch_fixture(self):
        self.fixture()
        engine = self.root/'runtimes/v1'
        config = engine/'config/dxmt.conf'
        config.parent.mkdir()
        config.write_text((ROOT/'config/dxmt-source60-1200.conf').read_text())
        client = self.root/'environment/drive_c/Program Files (x86)/Battle.net/Battle.net.exe'
        client.parent.mkdir(parents=True)
        client.write_text('fixture client')
        (self.root/'state.json').write_text(json.dumps({**self.state(), 'korean_support': True}))

    def test_proxy_detection_is_off_until_the_player_turns_it_on(self):
        self.fixture()
        self.assertEqual(self.call('network', '--proxy-detect', '0', '--apply', '0')[-1],
                         {'stage': 'network_proxy', 'detect': False, 'changed': True})
        events = self.call('network', '--proxy-detect', '0')
        self.assertEqual(events[-1], {'stage': 'setting_saved', 'name': 'proxy_auto_detect', 'enabled': False})
        self.assertEqual(self.value(CONNECTIONS, 'DefaultConnectionSettings'), DIRECT)
        self.assertIn('"RetinaMode"="Y"', self.registry.read_text())
        self.assertIs(self.state()['proxy_auto_detect'], False)
        # Already direct: nothing to write.
        self.assertFalse(self.call('network', '--proxy-detect', '0', '--apply', '0')[-1]['changed'])
        before = len(self.calls())
        self.call('network', '--proxy-detect', '0')
        self.assertEqual(len(self.calls()), before)
        # On: Wine's default, the value removed.
        self.call('network', '--proxy-detect', '1')
        self.assertIsNone(self.value(CONNECTIONS, 'DefaultConnectionSettings'))
        self.assertIs(self.state()['proxy_auto_detect'], True)
        self.assertFalse(self.call('network', '--proxy-detect', '1', '--apply', '0')[-1]['changed'])

    def test_left_option_key_is_alt_in_overwatch_only(self):
        self.fixture()
        self.assertEqual(self.call('keyboard', '--apply', '0')[-1], {'stage': 'keyboard', 'left_option_is_alt': True, 'changed': True})
        self.assertEqual(self.call('keyboard')[-1], {'stage': 'keyboard', 'left_option_is_alt': True, 'changed': True})
        self.assertEqual(self.calls()[-1], ['reg.exe', 'add', 'HKCU\\' + GAME_KEYBOARD, '/v', 'LeftOptionIsAlt', '/t', 'REG_SZ', '/d', 'Y', '/f'])
        sections = {s.split(']')[0] + ']': s for s in re.split(r'\n(?=\[)', self.registry.read_text()) if s.startswith('[')}
        self.assertIn('"LeftOptionIsAlt"="Y"', sections['[' + GAME_KEYBOARD.replace('\\', '\\\\') + ']'])
        # Battle.net and every other program keep Wine's default: Option types characters.
        self.assertNotIn('OptionIsAlt', sections['[Software\\\\Wine\\\\Mac Driver]'])
        # Set already: nothing to write.
        before = len(self.calls())
        self.assertEqual(self.call('keyboard')[-1], {'stage': 'keyboard', 'left_option_is_alt': True, 'changed': False})
        self.assertFalse(self.call('keyboard', '--apply', '0')[-1]['changed'])
        self.assertEqual(len(self.calls()), before)

    def test_left_option_key_failure_never_stops_the_worker(self):
        self.fixture()
        (self.root/'reg-fails').write_text('')
        self.assertEqual(self.call('keyboard')[-1], {'stage': 'keyboard', 'left_option_is_alt': True, 'changed': False, 'failed': True})
        self.assertNotIn('LeftOptionIsAlt', self.registry.read_text())

    # REC-75: every Battle.net process gets 4 GB of addresses, not 2 GB.
    def sections(self):
        return {s.split(']')[0] + ']': s for s in re.split(r'\n(?=\[)', self.registry.read_text()) if s.startswith('[')}

    def test_battlenet_gets_4_gb_and_nothing_else_does(self):
        self.fixture()
        before = len(self.calls())
        self.assertEqual(self.call('battlenet-memory', '--apply', '0')[-1], {'stage': 'battlenet_memory', 'large_address_aware': True, 'changed': True})
        self.assertEqual(len(self.calls()), before)
        self.assertEqual(self.call('battlenet-memory')[-1], {'stage': 'battlenet_memory', 'large_address_aware': True, 'changed': True})
        self.assertEqual(self.calls()[-1], ['reg.exe', 'add', 'HKCU\\' + BATTLENET_DEFAULTS, '/v', 'LargeAddressAware', '/t', 'REG_DWORD', '/d', '1', '/f'])
        sections = self.sections()
        self.assertIn('"LargeAddressAware"=dword:00000001', sections['[' + BATTLENET_DEFAULTS.replace('\\', '\\\\') + ']'])
        # Named for Battle.net.exe alone: Overwatch, the installer and the Agent keep Wine's default.
        self.assertEqual([name for name, section in sections.items() if 'LargeAddressAware' in section],
                         ['[' + BATTLENET_DEFAULTS.replace('\\', '\\\\') + ']'])
        # Set already: nothing to write.
        before = len(self.calls())
        self.assertEqual(self.call('battlenet-memory')[-1], {'stage': 'battlenet_memory', 'large_address_aware': True, 'changed': False})
        self.assertIs(self.call('battlenet-memory', '--apply', '0')[-1]['changed'], False)
        self.assertEqual(len(self.calls()), before)

    def test_battlenet_memory_turned_off_elsewhere_is_set_again(self):
        # A zero is Wine's 2 GB: written again as 1, the section's other values kept.
        key = '[' + BATTLENET_DEFAULTS.replace('\\', '\\\\') + ']'
        self.fixture('WINE REGISTRY Version 2\n\n' + key + ' 1\n#time=1\n"LargeAddressAware"=dword:00000000\n"Version"="win10"\n')
        self.assertIs(self.call('battlenet-memory', '--apply', '0')[-1]['changed'], True)
        self.call('battlenet-memory')
        section = self.sections()[key]
        self.assertIn('"LargeAddressAware"=dword:00000001', section)
        self.assertNotIn('dword:00000000', section)
        self.assertIn('"Version"="win10"', section)

    def test_battlenet_memory_failure_never_stops_the_worker(self):
        self.fixture()
        (self.root/'reg-fails').write_text('')
        self.assertEqual(self.call('battlenet-memory')[-1], {'stage': 'battlenet_memory', 'large_address_aware': True, 'changed': False, 'failed': True})
        self.assertNotIn('LargeAddressAware', self.registry.read_text())

    def test_launch_gives_battlenet_its_room_before_it_starts(self):
        self.launch_fixture()
        self.addCleanup(subprocess.run, ['pkill', '-f', f'ow2-setup watch --root {self.root}'])
        events = self.call('launch')
        stages = [e['stage'] for e in events]
        self.assertEqual(events[stages.index('battlenet_memory')], {'stage': 'battlenet_memory', 'large_address_aware': True, 'changed': True})
        self.assertLess(stages.index('battlenet_memory'), stages.index('battlenet_open'))
        for _ in range(100):
            if self.calls()[-1][0] != 'reg.exe':
                break
            time.sleep(0.05)
        calls = self.calls()
        laa = calls.index(['reg.exe', 'add', 'HKCU\\' + BATTLENET_DEFAULTS, '/v', 'LargeAddressAware', '/t', 'REG_DWORD', '/d', '1', '/f'])
        client = next(i for i, call in enumerate(calls) if call[0].endswith('Battle.net.exe'))
        self.assertLess(laa, client)
        # The next launch finds it set and leaves it.
        self.call('close-client')
        before = [c for c in self.calls() if 'LargeAddressAware' in c]
        events = {e['stage']: e for e in self.call('launch')}
        self.assertIs(events['battlenet_memory']['changed'], False)
        self.assertEqual([c for c in self.calls() if 'LargeAddressAware' in c], before)
        self.client_started(2)

    # REC-136 (GitHub #83): Overwatch's own browser finds no "Now Playing" controls, so a page that
    # plays sound never asks Wine for the picture stream it doesn't have.
    GAME_BROWSER_CALL = ['reg.exe', 'add', 'HKCU\\' + GAME_BROWSER_LIBRARIES, '/v', 'windows.media.mediacontrol', '/t', 'REG_SZ', '/d', '', '/f']

    def test_game_browser_has_no_now_playing_and_nothing_else_loses_it(self):
        self.fixture()
        before = len(self.calls())
        self.assertEqual(self.call('game-browser', '--apply', '0')[-1], {'stage': 'game_browser', 'media_controls_off': True, 'changed': True})
        self.assertEqual(len(self.calls()), before)
        self.assertEqual(self.call('game-browser')[-1], {'stage': 'game_browser', 'media_controls_off': True, 'changed': True})
        self.assertEqual(self.calls()[-1], self.GAME_BROWSER_CALL)
        sections = self.sections()
        key = '[' + GAME_BROWSER_LIBRARIES.replace('\\', '\\\\') + ']'
        self.assertIn('"windows.media.mediacontrol"=""', sections[key])
        # Named for BlizzardBrowser.exe alone: Battle.net, Overwatch and every other program keep them.
        self.assertEqual([name for name, section in sections.items() if 'windows.media.mediacontrol' in section], [key])
        # Set already: nothing to write.
        before = len(self.calls())
        self.assertEqual(self.call('game-browser')[-1], {'stage': 'game_browser', 'media_controls_off': True, 'changed': False})
        self.assertIs(self.call('game-browser', '--apply', '0')[-1]['changed'], False)
        self.assertEqual(len(self.calls()), before)

    def test_game_browser_changed_elsewhere_is_set_again(self):
        # Any other value (Wine's own library chosen) is set back to off, the section's others kept.
        key = '[' + GAME_BROWSER_LIBRARIES.replace('\\', '\\\\') + ']'
        self.fixture('WINE REGISTRY Version 2\n\n' + key + ' 1\n#time=1\n"windows.media.mediacontrol"="builtin"\n"d3d9"="builtin"\n')
        self.assertIs(self.call('game-browser', '--apply', '0')[-1]['changed'], True)
        self.call('game-browser')
        section = self.sections()[key]
        self.assertIn('"windows.media.mediacontrol"=""', section)
        self.assertNotIn('"windows.media.mediacontrol"="builtin"', section)
        self.assertIn('"d3d9"="builtin"', section)

    def test_game_browser_failure_never_stops_the_worker(self):
        self.fixture()
        (self.root/'reg-fails').write_text('')
        self.assertEqual(self.call('game-browser')[-1], {'stage': 'game_browser', 'media_controls_off': True, 'changed': False, 'failed': True})
        self.assertNotIn('windows.media.mediacontrol', self.registry.read_text())

    def test_launch_sets_the_game_browser_before_battlenet_starts(self):
        self.launch_fixture()
        self.addCleanup(subprocess.run, ['pkill', '-f', f'ow2-setup watch --root {self.root}'])
        events = self.call('launch')
        stages = [e['stage'] for e in events]
        self.assertEqual(events[stages.index('game_browser')], {'stage': 'game_browser', 'media_controls_off': True, 'changed': True})
        self.assertLess(stages.index('game_browser'), stages.index('battlenet_open'))
        for _ in range(100):
            if self.calls()[-1][0] != 'reg.exe':
                break
            time.sleep(0.05)
        calls = self.calls()
        client = next(i for i, call in enumerate(calls) if call[0].endswith('Battle.net.exe'))
        self.assertLess(calls.index(self.GAME_BROWSER_CALL), client)
        # The next launch finds it set and leaves it.
        self.call('close-client')
        before = calls.count(self.GAME_BROWSER_CALL)
        events = {e['stage']: e for e in self.call('launch')}
        self.assertIs(events['game_browser']['changed'], False)
        self.assertEqual(self.calls().count(self.GAME_BROWSER_CALL), before)
        self.client_started(2)

    # REC-84 (GitHub #69): links start the Mac's browser with an empty environment, so macOS gives
    # it the player's own HOME and USER (and keychain), not Recall's.
    def browser_link_calls(self):
        return [c for c in self.calls() if c[:3] == ['reg.exe', 'add', 'HKCU\\' + WINE_BROWSER]]

    def browser_link_call(self, name):
        return ['reg.exe', 'add', 'HKCU\\' + WINE_BROWSER, '/v', name, '/t', 'REG_SZ', '/d', BROWSER_COMMAND, '/f']

    def test_links_open_with_an_empty_environment(self):
        self.fixture()
        before = len(self.calls())
        self.assertEqual(self.call('browser-links', '--apply', '0')[-1], {'stage': 'browser_links', 'clean_environment': True, 'changed': True})
        self.assertEqual(len(self.calls()), before)
        self.assertEqual(self.call('browser-links')[-1], {'stage': 'browser_links', 'clean_environment': True, 'changed': True})
        self.assertEqual(self.browser_link_calls(), [self.browser_link_call('Browsers'), self.browser_link_call('Mailers')])
        section = self.sections()['[' + WINE_BROWSER.replace('\\', '\\\\') + ']']
        self.assertIn('"Browsers"="%s"' % BROWSER_COMMAND, section)
        self.assertIn('"Mailers"="%s"' % BROWSER_COMMAND, section)
        self.assertIn('"RetinaMode"="Y"', self.registry.read_text())
        # Set already: nothing to write.
        before = len(self.calls())
        self.assertEqual(self.call('browser-links')[-1], {'stage': 'browser_links', 'clean_environment': True, 'changed': False})
        self.assertIs(self.call('browser-links', '--apply', '0')[-1]['changed'], False)
        self.assertEqual(len(self.calls()), before)

    def test_link_command_is_one_entry_winebrowser_can_run(self):
        # A REG_SZ entry splits into candidates at commas, and winebrowser reads at most 255
        # characters. Each argument is plain (no quotes to parse), and the programs are the Mac's own.
        self.assertNotIn(',', BROWSER_COMMAND)
        self.assertLess(len(BROWSER_COMMAND), 255)
        self.assertNotIn('"', BROWSER_COMMAND)
        program, *args = BROWSER_COMMAND.split(' ')
        self.assertEqual((program, args[0], args[-1]), ('/usr/bin/env', '-i', '/usr/bin/open'))
        self.assertTrue(Path(program).is_file() and Path(args[-1]).is_file())
        # env -i passes on nothing of the caller's environment but PATH.
        shown = subprocess.run(BROWSER_COMMAND.split(' ')[:-1] + ['/usr/bin/env'], env={'HOME': '/tmp/recall', 'USER': 'player'},
                               capture_output=True, text=True, check=True).stdout
        self.assertEqual(shown, 'PATH=/usr/bin:/bin\n')

    def test_links_set_elsewhere_are_replaced_and_others_kept(self):
        # Another browser named for web links, email links already right: only Browsers is written,
        # the section's other values kept.
        key = '[' + WINE_BROWSER.replace('\\', '\\\\') + ']'
        self.fixture('WINE REGISTRY Version 2\n\n' + key + ' 1\n#time=1\n"Browsers"="firefox,/usr/bin/open"\n'
                     '"Mailers"="%s"\n"Other"="kept"\n' % BROWSER_COMMAND)
        self.assertIs(self.call('browser-links', '--apply', '0')[-1]['changed'], True)
        self.assertIs(self.call('browser-links')[-1]['changed'], True)
        self.assertEqual(self.browser_link_calls(), [self.browser_link_call('Browsers')])
        section = self.sections()[key]
        self.assertIn('"Browsers"="%s"' % BROWSER_COMMAND, section)
        self.assertNotIn('firefox', section)
        self.assertIn('"Other"="kept"', section)

    def test_browser_links_failure_never_stops_the_worker(self):
        self.fixture()
        (self.root/'reg-fails').write_text('')
        self.assertEqual(self.call('browser-links')[-1], {'stage': 'browser_links', 'clean_environment': True, 'changed': False, 'failed': True})
        self.assertNotIn('WineBrowser', self.registry.read_text())

    def test_launch_sets_browser_links_before_battlenet_starts(self):
        self.launch_fixture()
        self.addCleanup(subprocess.run, ['pkill', '-f', f'ow2-setup watch --root {self.root}'])
        events = self.call('launch')
        stages = [e['stage'] for e in events]
        self.assertEqual(events[stages.index('browser_links')], {'stage': 'browser_links', 'clean_environment': True, 'changed': True})
        self.assertLess(stages.index('browser_links'), stages.index('battlenet_open'))
        for _ in range(100):
            if self.calls()[-1][0] != 'reg.exe':
                break
            time.sleep(0.05)
        calls = self.calls()
        client = next(i for i, call in enumerate(calls) if call[0].endswith('Battle.net.exe'))
        self.assertLess(calls.index(self.browser_link_call('Browsers')), client)
        self.assertLess(calls.index(self.browser_link_call('Mailers')), client)
        # The next launch finds them set and leaves them.
        self.call('close-client')
        before = self.browser_link_calls()
        events = {e['stage']: e for e in self.call('launch')}
        self.assertIs(events['browser_links']['changed'], False)
        self.assertEqual(self.browser_link_calls(), before)
        self.client_started(2)

    def test_settings_written_by_windows_are_recognised(self):
        # Another key name case, a counter Windows advanced, the value wrapped: still direct.
        settings = bytes.fromhex('4600000007000000010000000000000000000000000000000000000000000000')
        self.fixture('WINE REGISTRY Version 2\n\n[Software\\\\Microsoft\\\\Windows\\\\CurrentVersion\\\\INTERNET SETTINGS\\\\Connections] 1\n'
                     '"DefaultConnectionSettings"=hex:' + ','.join('%02x' % b for b in settings[:20]) + ',\\\n  '
                     + ','.join('%02x' % b for b in settings[20:]) + '\n')
        self.assertEqual(self.value(CONNECTIONS, 'DefaultConnectionSettings'), settings)
        self.assertFalse(self.call('network', '--proxy-detect', '0', '--apply', '0')[-1]['changed'])
        # With the auto-detect flag it counts as on.
        self.registry.write_text(self.registry.read_text().replace('07,00,00,00,01,00', '07,00,00,00,09,00', 1))
        self.assertEqual(self.value(CONNECTIONS, 'DefaultConnectionSettings')[8], 9)
        self.assertFalse(self.call('network', '--proxy-detect', '1', '--apply', '0')[-1]['changed'])
        self.assertTrue(self.call('network', '--proxy-detect', '0', '--apply', '0')[-1]['changed'])

    def test_failed_registry_tool_keeps_the_previous_choice(self):
        self.fixture()
        (self.root/'reg-fails').write_text('')
        self.assertEqual(self.call('network', '--proxy-detect', '0', success=False)[-1]['code'], 'setting_change_failed')
        self.assertNotIn('proxy_auto_detect', self.state())
        self.assertEqual(self.call('korean-support', '--enabled', '1', success=False)[-1]['code'], 'setting_change_failed')
        self.assertNotIn('korean_support', self.state())

    def test_choice_before_setup_waits_for_the_environment(self):
        self.call('status')
        (self.root/'state.json').write_text(json.dumps({'schema': 1, 'active_runtime': 'v1'}))
        self.assertEqual(self.call('network', '--proxy-detect', '1')[-1]['stage'], 'setting_saved')
        self.assertIs(self.state()['proxy_auto_detect'], True)
        self.assertFalse((self.root/'environment').exists())

    def test_invalid_values_are_refused(self):
        self.fixture()
        self.assertEqual(self.call('network', '--proxy-detect', 'yes', success=False)[-1]['code'], 'invalid_arguments')
        self.assertEqual(self.call('korean-support', success=False)[-1]['code'], 'invalid_arguments')

    def test_korean_support_adds_and_removes_both_certificates(self):
        der = certificate()
        self.assertEqual(hashlib.sha256(der).hexdigest(), '33846b545a49c9be4903c60e01713c1bd4e4ef31ea65cd95d69e62794f30b941')
        self.assertEqual(hashlib.sha1(der).hexdigest().upper(), CERTIFICATE_KEY.rsplit('\\', 1)[1])
        self.fixture()
        self.assertTrue(self.call('korean-support', '--enabled', '1', '--apply', '0')[-1]['changed'])
        self.assertEqual(self.call('korean-support', '--enabled', '1')[-1],
                         {'stage': 'setting_saved', 'name': 'korean_support', 'enabled': True})
        # Wine's store format: the SHA-1 property (3), then the certificate (32).
        blob = self.value(CERTIFICATE_KEY, 'Blob')
        expected = ((3).to_bytes(4, 'little') + (1).to_bytes(4, 'little') + (20).to_bytes(4, 'little') + hashlib.sha1(der).digest()
                    + (32).to_bytes(4, 'little') + (1).to_bytes(4, 'little') + len(der).to_bytes(4, 'little') + der)
        self.assertEqual(blob, expected)
        self.assertEqual(len(blob), 1469)
        root_der = certificate('assuredRoot')
        self.assertEqual(len(root_der), 955)
        self.assertEqual(hashlib.sha256(root_der).hexdigest(), '3e9099b5015e8f486c00bcea9d111ee721faba355a89bcf1df69561e3dc6325c')
        self.assertEqual(hashlib.sha1(root_der).hexdigest().upper(), ASSURED_ROOT_KEY.rsplit('\\', 1)[1])
        self.assertEqual(self.value(ASSURED_ROOT_KEY, 'Blob'), certificate_blob(root_der))
        self.assertIs(self.state()['korean_support'], True)
        status = self.call('status')[-1]
        self.assertIs(status['state']['korean_support'], True)
        self.assertFalse(self.call('korean-support', '--enabled', '1', '--apply', '0')[-1]['changed'])
        # Off removes the key; turning it off again has nothing to do.
        self.call('korean-support', '--enabled', '0')
        self.assertIsNone(self.value(CERTIFICATE_KEY, 'Blob'))
        self.assertIsNone(self.value(ASSURED_ROOT_KEY, 'Blob'))
        self.assertNotIn('A99D5B79', self.registry.read_text())
        self.assertNotIn('0563B863', self.registry.read_text())
        self.assertIs(self.state()['korean_support'], False)
        before = len(self.calls())
        self.call('korean-support', '--enabled', '0')
        self.assertEqual(len(self.calls()), before)

    def test_existing_cross_signed_g4_is_migrated_with_missing_assured_root(self):
        self.fixture()
        existing = certificate_blob(certificate())
        self.write_certificate_blob(existing)
        (self.root/'state.json').write_text(json.dumps({**self.state(), 'korean_support': True}))
        self.assertTrue(self.call('korean-support', '--enabled', '1', '--apply', '0')[-1]['changed'])
        self.call('korean-support', '--enabled', '1')
        self.assertEqual(self.value(CERTIFICATE_KEY, 'Blob'), existing)
        self.assertEqual(self.value(ASSURED_ROOT_KEY, 'Blob'), certificate_blob(certificate('assuredRoot')))
        self.assertEqual(len(self.calls()), 1)
        self.assertEqual(self.calls()[0][2], 'HKCU\\' + ASSURED_ROOT_KEY)
        self.assertFalse(self.call('korean-support', '--enabled', '1', '--apply', '0')[-1]['changed'])

    def test_invalid_assured_root_is_repaired_without_rewriting_g4(self):
        self.fixture()
        self.call('korean-support', '--enabled', '1')
        self.write_certificate_blob(b'\x01', ASSURED_ROOT_KEY)
        before = len(self.calls())
        self.call('korean-support', '--enabled', '1')
        self.assertEqual(len(self.calls()), before + 1)
        self.assertEqual(self.calls()[-1][2], 'HKCU\\' + ASSURED_ROOT_KEY)
        self.assertEqual(self.value(ASSURED_ROOT_KEY, 'Blob'), certificate_blob(certificate('assuredRoot')))

    def test_status_reports_the_korean_build(self):
        self.fixture()
        self.assertIs(self.call('status')[-1]['nexon_build'], False)
        retail = self.root/'environment/drive_c/Program Files (x86)/Overwatch/_retail_'
        (retail/'grap').mkdir(parents=True)
        self.assertIs(self.call('status')[-1]['nexon_build'], True)
        (retail/'grap').rmdir()
        (retail/'grap64.dll').write_text('fixture')
        self.assertIs(self.call('status')[-1]['nexon_build'], True)

    def test_corrupt_certificate_blobs_are_repaired(self):
        self.fixture()
        self.call('korean-support', '--enabled', '1')
        expected = self.value(CERTIFICATE_KEY, 'Blob')
        for corrupt in (b'', b'\x01', expected[:-1], expected[:32], expected[32:],
                        expected[:12] + b'\x00' * 20 + expected[32:],
                        expected[:-1] + bytes([expected[-1] ^ 1]),
                        expected[:8] + b'\xff' * 4 + expected[12:]):
            with self.subTest(size=len(corrupt)):
                self.write_certificate_blob(corrupt)
                self.assertTrue(self.call('korean-support', '--enabled', '1', '--apply', '0')[-1]['changed'])
                self.call('korean-support', '--enabled', '1')
                self.assertEqual(self.value(CERTIFICATE_KEY, 'Blob'), expected)

    def test_certificate_properties_can_be_reordered_or_extended(self):
        self.fixture()
        self.call('korean-support', '--enabled', '1')
        expected = self.value(CERTIFICATE_KEY, 'Blob')
        # Wine can persist other properties, such as a UTF-16 friendly name.
        name = 'Korean support\0'.encode('utf-16le')
        extra = struct.pack('<III', 11, 1, len(name)) + name
        extended = expected[32:] + extra + expected[:32]
        self.write_certificate_blob(extended)
        self.assertFalse(self.call('korean-support', '--enabled', '1', '--apply', '0')[-1]['changed'])
        before = len(self.calls())
        self.call('korean-support', '--enabled', '1')
        self.assertEqual(len(self.calls()), before)
        self.assertEqual(self.value(CERTIFICATE_KEY, 'Blob'), extended)

    def test_disabling_removes_an_invalid_certificate_blob(self):
        self.fixture()
        self.write_certificate_blob(b'\x01')
        self.assertTrue(self.call('korean-support', '--enabled', '0', '--apply', '0')[-1]['changed'])
        (self.root/'reg-fails').write_text('')
        self.assertEqual(self.call('korean-support', '--enabled', '0', success=False)[-1]['code'], 'setting_change_failed')
        self.assertEqual(self.value(CERTIFICATE_KEY, 'Blob'), b'\x01')
        (self.root/'reg-fails').unlink()
        self.call('korean-support', '--enabled', '0')
        self.assertIsNone(self.value(CERTIFICATE_KEY, 'Blob'))

    def test_launch_stops_if_required_certificate_cannot_be_installed(self):
        self.launch_fixture()
        (self.root/'reg-fails').write_text('')
        events = self.call('launch', '--play', '1', success=False)
        self.assertEqual(events[-1]['code'], 'korean_support_failed')
        self.assertNotIn('battlenet_open', [event['stage'] for event in events])
        self.assertNotIn('battlenet_started', [event['stage'] for event in events])
        self.assertTrue(self.calls())
        self.assertTrue(all(call[0] == 'reg.exe' for call in self.calls()))
        self.assertIs(self.state()['korean_support'], True)

    def test_prepare_stops_if_required_certificate_cannot_be_installed(self):
        self.launch_fixture()
        engine = self.root/'runtimes/v1'
        names = ['lib/external/libd3dshared.dylib', 'lib/wine/x86_64-unix/winemetal.so',
                 'lib/wine/x86_64-unix/winemac.so']
        names += ['lib/wine/' + arch + '/' + name for arch in ('x86_64-windows', 'i386-windows')
                  for name in ('winemac.drv', 'mountmgr.sys', 'nsiproxy.sys', 'kernel32.dll', 'ntdll.dll')]
        for name in names:
            path = engine/name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b'fixture only')
        manifest = {'version': 'v1', 'files': {
            str(path.relative_to(engine)): {'sha256': hashlib.sha256(path.read_bytes()).hexdigest()}
            for path in engine.rglob('*') if path.is_file() and path.name != 'runtime.json'}}
        (engine/'runtime.json').write_text(json.dumps(manifest))
        (self.root/'environment-owned.json').write_text('{"schema":1,"runtime":"v1"}')
        (self.root/'reg-fails').write_text('')
        events = self.call('prepare', success=False)
        self.assertEqual(events[-1]['code'], 'korean_support_failed')
        self.assertNotIn('environment_ready', [event['stage'] for event in events])
        self.assertNotIn('prepared_runtime', self.state())
        # Setup tries the browser links (REC-84) before the certificate; their failure alone never stops it.
        stages = [event['stage'] for event in events]
        self.assertEqual(events[stages.index('browser_links')], {'stage': 'browser_links', 'clean_environment': True, 'changed': False, 'failed': True})

    def test_battlenet_installer_starts_with_a_direct_connection(self):
        self.fixture()
        installer = self.base/'Battle.net-Setup.exe'
        installer.write_bytes(b'fixture installer')
        digest = hashlib.sha256(installer.read_bytes()).hexdigest()
        events = self.call('install-battlenet', '--installer', installer, '--sha256', digest)
        self.assertEqual([e['stage'] for e in events], ['network_proxy', 'installing_battlenet', 'battlenet_installer_open'])
        self.assertEqual(self.value(CONNECTIONS, 'DefaultConnectionSettings'), DIRECT)
        # The installer runs on after the worker exits.
        for _ in range(100):
            if self.calls()[-1][0] != 'reg.exe':
                break
            time.sleep(0.05)
        self.assertEqual(self.calls()[-1], [str(installer), '--lang=enUS'])

    # REC-68: finish-installer closes the Battle.net Blizzard's installer opens.
    def session_process(self, windows_name, *, gate=None):
        """A stand-in Wine process as the worker finds one: Windows name, engine program, prefix file mapped."""
        program = self.root/'runtimes/v1/bin/session-process'
        if not program.exists():
            source = self.base/'session-process.c'
            source.write_text('#include <fcntl.h>\n#include <sys/mman.h>\n#include <unistd.h>\n'
                              'int main(int c,char**v){if(c>2)while(access(v[2],F_OK))usleep(10000);int f=open(v[1],O_RDONLY);'
                              'if(f<0||mmap(0,4096,PROT_READ,MAP_PRIVATE,f,0)==MAP_FAILED)return 1;sleep(60);return 0;}\n')
            subprocess.run(['clang', '-o', program, source], check=True)
        mapped = self.root/'environment/drive_c/Program Files (x86)/Battle.net/Battle.net.exe'
        process = subprocess.Popen([windows_name, mapped] + ([gate] if gate else []), executable=program)
        self.addCleanup(process.kill)
        threading.Thread(target=process.wait, daemon=True).start()  # reaped as soon as it ends
        time.sleep(0.3)
        return process

    def installer_watch(self, *args):
        worker = subprocess.Popen([str(self.binary), 'finish-installer', '--root', str(self.root), *args],
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        self.addCleanup(worker.kill)
        named = self.root/'cache/installer-watch.pid'
        for _ in range(200):
            if named.exists() and named.read_text() == str(worker.pid):
                break
            time.sleep(0.05)
        self.assertEqual(named.read_text(), str(worker.pid))
        return worker

    def finished(self, worker):
        stdout, _ = worker.communicate(timeout=20)
        return worker.returncode, [json.loads(line) for line in stdout.splitlines()]

    def monitor(self, *, after=0, seconds=30):
        """The pid of the session's monitor, once one other than AFTER holds the job."""
        named = self.root/'cache/monitor.pid'
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            try:
                pid = int(named.read_text())
                if pid != after:
                    return pid
            except (OSError, ValueError):
                pass
            time.sleep(0.05)
        return None

    def run_record(self, wanted, seconds=20):
        """The newest run's record, once WANTED says it is the one waited for."""
        deadline = time.monotonic() + seconds
        record = None
        while time.monotonic() < deadline:
            files = sorted((self.root/'runs').glob('2*.json'))
            record = json.loads(files[-1].read_text()) if files else None
            if record and wanted(record):
                return record
            time.sleep(0.05)
        return record

    def session_record(self, session):
        return json.loads((self.root/'logs/sessions'/session/'session.json').read_text())

    def test_opening_battlenet_again_hands_the_next_game_to_the_new_sessions_monitor(self):
        # A session's monitor waits until two minutes after Battle.net closes. Battle.net opened again
        # within them (after an engine switch, REC-176) starts another session, and the game played in
        # it must be recorded there: the old monitor took it, and the run had no numbers and no ending.
        self.launch_fixture()
        self.addCleanup(subprocess.run, ['pkill', '-f', f'ow2-setup watch --root {self.root}'])
        opened = lambda events: next(e['session'] for e in events if e['stage'] == 'battlenet_open')
        first = opened(self.call('launch'))
        last = self.monitor()
        self.assertIsNotNone(last)
        second = opened(self.call('launch'))
        self.assertNotEqual(first, second)
        current = self.monitor(after=last)
        self.assertIsNotNone(current, 'the last session\'s monitor is still the one waiting')
        self.assertIn('ended', self.session_record(first))
        # Play from the Battle.net that is open now is the same session: its monitor stays.
        client = self.session_process(r'C:\Program Files (x86)\Battle.net\Battle.net.exe')
        self.assertIn('session_existing', [e['stage'] for e in self.call('launch')])
        self.assertIsNone(client.poll())
        self.assertEqual(self.monitor(), current)
        self.session_process(r'C:\Overwatch\_retail_\Overwatch.exe')
        self.assertEqual(self.run_record(lambda record: True)['session'], second)
        self.assertEqual(len(self.session_record(second)['games']), 1)
        self.assertNotIn('games', self.session_record(first))
        self.assertEqual(self.monitor(), current)

    def test_a_monitor_ended_as_the_game_closes_still_records_the_end(self):
        # Overwatch quits, and Battle.net is opened again before the monitor's next look (every two seconds).
        self.launch_fixture()
        self.addCleanup(subprocess.run, ['pkill', '-f', f'ow2-setup watch --root {self.root}'])
        session = next(e['session'] for e in self.call('launch') if e['stage'] == 'battlenet_open')
        monitor = self.monitor()
        self.assertIsNotNone(monitor)
        game = self.session_process(r'C:\Overwatch\_retail_\Overwatch.exe')
        self.assertEqual(self.run_record(lambda record: True)['ending'], 'running')
        game.kill()
        game.wait(timeout=5)
        os.kill(monitor, signal.SIGTERM)
        record = self.run_record(lambda record: record['ending'] != 'running')
        self.assertNotEqual(record['ending'], 'running')
        self.assertIn('ended', record)
        for _ in range(100):
            if 'ended' in self.session_record(session):
                break
            time.sleep(0.05)
        kept = self.session_record(session)
        self.assertIn('ended', kept['games'][0])
        self.assertEqual(kept['ended'], kept['games'][0]['ended'])

    def test_a_look_that_fails_does_not_end_the_monitor(self):
        # ps or lsof can fail or time out on a busy Mac. One failed look used to end the monitor for good: the
        # run was never recorded and nothing was prepared after the match. Here every look fails for a while,
        # because the monitor can't write its list.
        self.launch_fixture()
        self.addCleanup(subprocess.run, ['pkill', '-f', f'ow2-setup watch --root {self.root}'])
        session = next(e['session'] for e in self.call('launch') if e['stage'] == 'battlenet_open')
        monitor = self.monitor()
        self.assertIsNotNone(monitor)
        logs = self.root/'logs'
        # Where it writes the list (session-query-<pid>.log) stands a folder it can't remove.
        blocked = logs/f'session-query-{monitor}.log'
        held = blocked/'held'
        while True:
            try:
                blocked.mkdir()
                break
            except FileExistsError:  # a look is being made just now
                time.sleep(0.02)
        held.mkdir()
        (held/'file').write_text('')
        held.chmod(0o500)
        self.addCleanup(lambda: held.exists() and held.chmod(0o700))
        failures = lambda: sum(p.read_text().count('monitor_look_failed') for p in logs.glob('client-monitor-*.log'))
        deadline = time.monotonic() + 20
        while failures() < 2 and time.monotonic() < deadline:
            time.sleep(0.1)
        seen = failures()
        held.chmod(0o700)
        shutil.rmtree(blocked, ignore_errors=True)  # the monitor's own clean-up may get there first
        self.assertGreaterEqual(seen, 2)
        self.session_process(r'C:\Overwatch\_retail_\Overwatch.exe')
        self.assertEqual((self.run_record(lambda record: True) or {}).get('session'), session)
        self.assertEqual(self.monitor(), monitor)

    def test_installer_watch_leaves_setup_free_while_it_waits(self):
        self.fixture()
        worker = self.installer_watch('--timeout', '3')
        self.assertEqual(self.call('status')[-1]['stage'], 'status')
        self.assertEqual(self.finished(worker), (0, [{'stage': 'installer_wait_ended', 'game': False}]))
        self.assertFalse((self.root/'cache/installer-watch.pid').exists())

    def test_installer_watch_closes_the_battlenet_the_installer_opens(self):
        self.launch_fixture()
        # The installer names Battle.net with forward slashes; the processes Battle.net starts use backslashes.
        clients = [self.session_process('C:/Program Files (x86)/Battle.net/Battle.net.exe'),
                   self.session_process(r'C:\Program Files (x86)\Battle.net\Battle.net.exe')]
        started = time.monotonic()
        events = self.call('finish-installer', '--timeout', '30')
        self.assertEqual(events, [{'stage': 'installer_client_closed', 'processes': 2}])
        self.assertLess(time.monotonic() - started, 5)
        for client in clients:
            client.wait(timeout=5)
            self.assertEqual(client.returncode, -15)

    def test_installer_watch_leaves_battlenet_alone_once_overwatch_runs(self):
        self.launch_fixture()
        client = self.session_process(r'C:\Program Files (x86)\Battle.net\Battle.net.exe')
        self.session_process(r'C:\Program Files (x86)\Overwatch\_retail_\Overwatch.exe')
        self.assertEqual(self.call('finish-installer', '--timeout', '30'), [{'stage': 'installer_wait_ended', 'game': True}])
        self.assertIsNone(client.poll())

    def test_installer_watch_recognizes_installation_in_non_ascii_folder(self):
        self.root = self.root.parent/'Café 한글 游戏'/'Overwatch2Mac'
        self.root.parent.mkdir()
        self.launch_fixture()
        client = self.session_process('C:/Program Files (x86)/Battle.net/Battle.net.exe')
        self.assertEqual([p['pid'] for p in self.call('session')[-1]['processes']], [client.pid])
        self.assertEqual(self.call('finish-installer', '--timeout', '5')[-1]['stage'], 'installer_client_closed')
        self.assertEqual(client.wait(timeout=5), -15)

    def test_installer_watch_checks_again_if_wine_has_not_mapped_the_prefix_yet(self):
        self.launch_fixture()
        gate = self.base/'map-now'
        client = self.session_process('C:/Program Files (x86)/Battle.net/Battle.net.exe', gate=gate)
        worker = self.installer_watch('--timeout', '6')
        time.sleep(1.2)  # multiple polls with just the engine, no prefix
        self.assertIsNone(client.poll())
        self.assertEqual(self.call('session')[-1]['processes'], [])
        gate.touch()
        self.assertEqual(self.finished(worker), (0, [{'stage': 'installer_client_closed', 'processes': 1}]))
        self.assertEqual(client.wait(timeout=5), -15)

    def first_launch_fixture(self):
        self.launch_fixture()
        (self.root/'state.json').write_text(json.dumps({**self.state(), 'stage': 'installing_battlenet'}))
        self.addCleanup(subprocess.run, ['pkill', '-f', f'ow2-setup watch --root {self.root}'])

    def test_first_launch_replaces_an_installer_client_that_arrives_after_continue(self):
        self.first_launch_fixture()
        self.assertEqual(self.call('session')[-1]['processes'], [])  # Continue checked before the client started
        client = self.session_process('C:/Program Files (x86)/Battle.net/Battle.net.exe')
        events = self.call('launch')
        self.assertIn('battlenet_open', [e['stage'] for e in events])
        self.assertEqual(client.wait(timeout=5), -15)
        self.client_started(1)
        self.assertIn('--use-angle=swiftshader', self.calls()[-1])
        self.assertEqual(self.state()['stage'], 'battlenet_started')
        # Opening again must leave the replacement alone.
        replacement = self.session_process(r'C:\Program Files (x86)\Battle.net\Battle.net.exe')
        self.assertIn('session_existing', [e['stage'] for e in self.call('launch')])
        self.assertIsNone(replacement.poll())

    def test_first_launch_checks_again_if_the_installer_client_arrives_during_graphics_setup(self):
        self.first_launch_fixture()
        helper = self.binary.parent/'ow2-pipeline'
        helper.write_text('#!/bin/bash\ntouch "$1/warming"\n'
                          'for i in {1..200}; do [ -e "$1/ready" ] && exit 0; sleep .05; done\nexit 1\n')
        helper.chmod(0o755)
        self.addCleanup(helper.unlink)
        worker = subprocess.Popen([self.binary, 'launch', '--root', self.root],
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        self.addCleanup(worker.kill)
        for _ in range(200):
            if (self.root/'warming').exists() or worker.poll() is not None:
                break
            time.sleep(0.05)
        self.assertTrue((self.root/'warming').exists())
        client = self.session_process('C:/Program Files (x86)/Battle.net/Battle.net.exe')
        (self.root/'ready').touch()
        code, events = self.finished(worker)
        self.assertEqual(code, 0, events)
        self.assertIn('battlenet_open', [e['stage'] for e in events])
        self.assertEqual(client.wait(timeout=5), -15)
        self.client_started(1)

    def waiting_launch(self):
        # First launch normally resets the Wine server for the current display.
        server = self.root/'runtimes/v1/bin/wineserver'
        server.write_text('#!/bin/sh\nif [ "$1" = -k ]; then touch "$WINEPREFIX/stopped"; fi\n')
        worker = subprocess.Popen([self.binary, 'launch', '--root', self.root],
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        self.addCleanup(worker.kill)
        self.assertTrue(select.select([worker.stdout], [], [], 10)[0], 'No installer wait event')
        self.assertEqual(json.loads(worker.stdout.readline())['stage'], 'waiting_for_setup')
        return worker

    def test_early_continue_does_not_end_wine_while_blizzard_is_updating(self):
        self.first_launch_fixture()
        installer = self.session_process(r'C:\ProgramData\Battle.net\Setup\bna_2\Battle.net-Setup.exe')
        self.assertEqual(self.call('session')[-1]['processes'], [])
        worker = self.waiting_launch()
        client = self.session_process('C:/Program Files (x86)/Battle.net/Battle.net.exe')
        time.sleep(0.8)  # both processes exist for at least one more scan
        self.assertIsNone(worker.poll())
        self.assertFalse((self.root/'environment/stopped').exists())
        self.assertIsNone(installer.poll())
        self.assertIsNone(client.poll())
        installer.terminate()
        installer.wait(timeout=5)
        code, events = self.finished(worker)
        self.assertEqual(code, 0, events)
        self.assertEqual(client.wait(timeout=5), -15)
        self.assertIn('battlenet_open', [e['stage'] for e in events])
        self.assertTrue((self.root/'environment/stopped').exists())
        self.client_started(1)

    def test_cancelling_early_continue_leaves_installer_running_and_setup_retryable(self):
        self.first_launch_fixture()
        installer = self.session_process('C:/ProgramData/Battle.net/Setup/bna_2/Battle.net-Setup-CN.exe')
        worker = self.waiting_launch()
        worker.terminate()
        self.assertEqual(self.finished(worker), (1, [{'stage': 'error', 'code': 'cancelled'}]))
        self.assertIsNone(installer.poll())
        self.assertFalse((self.root/'environment/stopped').exists())
        self.assertFalse(list((self.root/'logs').glob('session-query-*.log')))
        self.assertEqual(self.state()['stage'], 'installing_battlenet')
        installer.terminate()
        installer.wait(timeout=5)
        self.assertIn('battlenet_open', [e['stage'] for e in self.call('launch')])
        self.client_started(1)

    def test_stale_installer_stage_does_not_replace_a_previously_launched_client(self):
        self.first_launch_fixture()
        (self.root/'state.json').write_text(json.dumps({**self.state(), 'log_session': '20261215T090000Z'}))
        client = self.session_process('C:/Program Files (x86)/Battle.net/Battle.net.exe')
        self.assertIn('session_existing', [e['stage'] for e in self.call('launch')])
        self.assertIsNone(client.poll())

    def test_stale_installer_stage_does_not_replace_a_client_with_a_game_installed(self):
        self.first_launch_fixture()
        game = self.root/'environment/drive_c/Program Files (x86)/Overwatch/_retail_/Overwatch.exe'
        game.parent.mkdir(parents=True)
        game.touch()
        client = self.session_process(r'C:\Program Files (x86)\Battle.net\Battle.net.exe')
        self.assertIn('session_existing', [e['stage'] for e in self.call('launch')])
        self.assertIsNone(client.poll())

    def test_first_launch_leaves_a_running_game_and_its_client_alone(self):
        self.first_launch_fixture()
        client = self.session_process('C:/Program Files (x86)/Battle.net/Battle.net.exe')
        game = self.session_process(r'C:\Overwatch\_retail_\Overwatch.exe')
        events = self.call('launch')
        self.assertEqual([e['kind'] for e in events if e['stage'] == 'session_existing'], ['game'])
        self.assertIsNone(client.poll())
        self.assertIsNone(game.poll())

    def test_interrupted_setup_can_recover_even_if_the_app_marked_it_onboarded(self):
        self.first_launch_fixture()
        self.call('onboarded')
        client = self.session_process(r'C:\Program Files (x86)\Battle.net\Battle.net.exe')
        self.assertIn('battlenet_open', [e['stage'] for e in self.call('launch')])
        self.assertEqual(client.wait(timeout=5), -15)
        self.client_started(1)

    def test_a_launch_or_another_watch_stops_the_installer_watch(self):
        self.launch_fixture()
        first = self.installer_watch('--timeout', '60')
        second = self.installer_watch('--timeout', '60')
        self.assertEqual(self.finished(first)[1][-1], {'stage': 'error', 'code': 'cancelled'})
        # The Korean certificate fails after the launch's first step, before Battle.net would open.
        (self.root/'reg-fails').write_text('')
        self.assertEqual(self.call('launch', '--play', '1', success=False)[-1]['code'], 'korean_support_failed')
        self.assertEqual(self.finished(second)[1][-1], {'stage': 'error', 'code': 'cancelled'})
        self.assertFalse((self.root/'cache/installer-watch.pid').exists())


class MissingRosetta(unittest.TestCase):
    """A worker whose Rosetta probe fails, as on a Mac that upgraded to macOS 27."""
    @classmethod
    def setUpClass(cls):
        cls.build_temp = tempfile.TemporaryDirectory(prefix='ow2-rosetta-tests-')
        cls.binary = Path(cls.build_temp.name)/'ow2-setup'
        build(cls.binary, ROOT/'runtime/toolchains/libarchive-3.7.7', defines=['ROSETTA_PROBE=@"/usr/bin/false"'])

    @classmethod
    def tearDownClass(cls):
        cls.build_temp.cleanup()

    setUp = setup.NativeSetup.setUp
    call = setup.NativeSetup.call
    fixture = AdvancedSettings.fixture
    calls = AdvancedSettings.calls

    def test_launch_and_installer_stop_before_wine(self):
        self.fixture()
        self.assertEqual(self.call('launch', success=False)[-1]['code'], 'rosetta_required')
        self.assertEqual(self.call('launch', '--play', '1', success=False)[-1]['code'], 'rosetta_required')
        self.assertEqual(self.call('install-battlenet', '--installer', self.base/'none.exe', '--sha256', '0' * 64, success=False)[-1]['code'],
                         'rosetta_required')
        self.assertEqual(self.call('preflight', success=False)[-1]['code'], 'rosetta_required')
        self.assertEqual(self.calls(), [])


if __name__ == '__main__':
    unittest.main()

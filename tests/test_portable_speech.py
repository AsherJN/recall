"""The voices Overwatch's text to speech finds (REC-178), through the real setup worker: what each launch
registers, when, and what it leaves alone. A stand-in for the engine's recall-speech gives the voices, and
one for Wine's reg.exe imports them and saves system.reg as Wine does. No Wine or game runs; the real
program's choice of voices is tested in test_speech_voices.py, both engines in tests/engines/run.py.
"""
import json
import os
import signal
import sys
import unittest

import test_portable_compat as compat
import test_portable_setup as setup

VOICES = r'Software\Microsoft\Speech\Voices'
ENGINE_CLASS = '{C64501F6-E6E6-451F-A150-25D0839BC510}'
WINE_VOICE = VOICES + r'\Tokens\Wine Default Voice'

# reg.exe import for a UTF-16 file (keys deleted, keys set, values deleted), and Wine's own registry file
# (server/registry.c, server/unicode.c): sorted keys, \ and " escaped, \x for all beyond ASCII.
FAKE_REG = r'''import json, os, sys
from pathlib import Path
prefix=Path(os.environ['WINEPREFIX'])
with open(prefix.parent/'reg-calls.json','a') as log: log.write(json.dumps(sys.argv[1:])+'\n')
if sys.argv[1]!='reg.exe': sys.exit(0)  # Battle.net
if (prefix.parent/'reg-fails').exists(): sys.exit(1)
if sys.argv[2]!='import': sys.exit(0)  # another step of a launch
source=Path(sys.argv[3][2:].replace('\\','/')).read_bytes()
if source[:2]!=b'\xff\xfe': sys.exit(0)
def text(quoted):
    assert quoted[0]==quoted[-1]=='"', quoted
    return quoted[1:-1].replace('\\"','"').replace('\\\\','\\')
keys=json.loads((prefix/'system.json').read_text())
lines=source[2:].decode('utf-16-le').split('\r\n')
assert lines[0]=='Windows Registry Editor Version 5.00'
for line in lines[1:]:
    if line.startswith('['):
        gone=line.startswith('[-'); name=line[2 if gone else 1:-1]
        assert name.startswith('HKEY_LOCAL_MACHINE\\'), line
        key=name[len('HKEY_LOCAL_MACHINE\\'):]
        if gone: keys={k:v for k,v in keys.items() if k!=key and not k.startswith(key+'\\')}
        else: keys.setdefault(key,{})
    elif line:
        if line[0]=='@': name,value='',line[2:]
        else:
            end=line.index('"=',1); name,value=text(line[:end+1]),line[end+2:]
        if value=='-': keys[key].pop(name,None)
        else: keys[key][name]=text(value)
def wine(value,escaped):
    out=''
    for i,c in enumerate(value):
        if ord(c)>127: out+=('\\x%04x' if i+1<len(value) and value[i+1] in '0123456789abcdefABCDEF' else '\\x%x')%ord(c)
        else: out+=('\\' if c in '\\'+escaped else '')+c
    return out
(prefix/'system.json').write_text(json.dumps(keys))
out='WINE REGISTRY Version 2\n;; All keys relative to \\\\Machine\n\n#arch=win64\n'
for key in sorted(keys,key=str.lower):
    out+='\n[%s] 1766437200\n#time=1dd4f78b421c0b8\n'%wine(key,'[]')
    for name in sorted(keys[key],key=str.lower): out+=('"%s"'%wine(name,'"') if name else '@')+'="%s"\n'%wine(keys[key][name],'"')
(prefix/'system.reg').write_text(out)
'''


def voice(name, language='en-US', lcid='409', gender='Female'):
    letters = ''.join(c for c in name.split(' (')[0] if c.isascii() and c.isalnum())  # as macOS's identifiers are
    return {'id': f'com.apple.voice.compact.{language}.{letters}', 'name': name, 'language': language, 'lcid': lcid, 'gender': gender}


AMERICAN = [voice('Samantha'), voice('Daniel (United Kingdom)', 'en-GB', '809', 'Male'),
            {'id': 'com.apple.speech.synthesis.voice.BadNews', 'name': 'Bad News', 'language': 'en-US', 'lcid': '409', 'gender': ''}]


class SpeechVoices(unittest.TestCase):
    setUpClass = classmethod(setup.NativeSetup.setUpClass.__func__)
    tearDownClass = classmethod(setup.NativeSetup.tearDownClass.__func__)
    setUp = setup.NativeSetup.setUp
    call = setup.NativeSetup.call
    calls = compat.AdvancedSettings.calls
    state = compat.AdvancedSettings.state
    client_started = compat.AdvancedSettings.client_started

    def fixture(self, launch=False):
        (compat.AdvancedSettings.launch_fixture if launch else compat.AdvancedSettings.fixture)(self)
        (self.root/'state.json').write_text(json.dumps({**self.state(), 'korean_support': False}))
        self.engine = self.root/'runtimes/v1'
        wine = self.engine/'bin/wine'
        wine.write_text(f'#!{sys.executable}\n' + FAKE_REG)
        self.environment = self.root/'environment'
        self.save({WINE_VOICE: {'CLSID': ENGINE_CLASS}, r'Software\Microsoft\Windows': {'Kept': 'yes'}})

    def save(self, keys):
        """The registry as it is before Recall's part: the stand-in writes the file from this."""
        (self.environment/'system.json').write_text(json.dumps(keys))
        (self.environment/'system.reg').write_text('WINE REGISTRY Version 2\n')

    def helper(self, voices, before='', status=0, output=None, folder='x86_64-unix'):
        """The engine's recall-speech: notes the languages it was asked about and prints VOICES."""
        path = self.engine/'lib/wine'/folder/'recall-speech'
        path.parent.mkdir(parents=True, exist_ok=True)
        answer = before + (json.dumps(voices, ensure_ascii=False) if output is None else output)
        path.write_text(f'#!{sys.executable}\nimport json, sys\nopen({str(self.base/"asked.json")!r}, "w").write(json.dumps(sys.argv[1:]))\n'
                        f'sys.stdout.buffer.write({(answer + chr(10)).encode()!r})\nsys.exit({status})\n')
        path.chmod(0o755)
        return path

    def speech(self, *arguments):
        event = self.call('speech', *arguments)[-1]
        self.assertEqual(event.pop('stage'), 'speech_voices')
        return event

    def machine(self):
        """HKEY_LOCAL_MACHINE, as the stand-in for reg.exe left it."""
        return json.loads((self.environment/'system.json').read_text())

    def tokens(self):
        return {key.rsplit('Tokens\\', 1)[1]: values for key, values in self.machine().items() if r'\Tokens\RecallVoice' in key}

    def imports(self):
        return len([call for call in self.calls() if call[:2] == ['reg.exe', 'import']])

    def test_the_voices_are_registered_in_their_order(self):
        self.fixture()
        self.helper(AMERICAN)
        self.assertEqual(self.speech('--apply', 1), {'changed': True, 'voices': ['Samantha', 'Daniel (United Kingdom)', 'Bad News']})
        self.assertEqual(self.tokens(), {
            'RecallVoice01': {'': 'Samantha', 'CLSID': ENGINE_CLASS, 'MacVoice': 'com.apple.voice.compact.en-US.Samantha', 'MacLanguage': 'en-US'},
            r'RecallVoice01\Attributes': {'Name': 'Samantha', 'Language': '409', 'Age': 'Adult', 'Vendor': 'Apple', 'Gender': 'Female'},
            'RecallVoice02': {'': 'Daniel (United Kingdom)', 'CLSID': ENGINE_CLASS, 'MacVoice': 'com.apple.voice.compact.en-GB.Daniel', 'MacLanguage': 'en-GB'},
            r'RecallVoice02\Attributes': {'Name': 'Daniel (United Kingdom)', 'Language': '809', 'Age': 'Adult', 'Vendor': 'Apple', 'Gender': 'Male'},
            'RecallVoice03': {'': 'Bad News', 'CLSID': ENGINE_CLASS, 'MacVoice': 'com.apple.speech.synthesis.voice.BadNews', 'MacLanguage': 'en-US'},
            r'RecallVoice03\Attributes': {'Name': 'Bad News', 'Language': '409', 'Age': 'Adult', 'Vendor': 'Apple'}})
        # The first one is Windows' default, and nothing else in the registry changed.
        self.assertEqual(self.machine()[VOICES], {'DefaultDefaultTokenId': 'HKEY_LOCAL_MACHINE\\' + VOICES + r'\Tokens\RecallVoice01'})
        self.assertEqual(self.machine()[WINE_VOICE], {'CLSID': ENGINE_CLASS})
        self.assertEqual(self.machine()[r'Software\Microsoft\Windows'], {'Kept': 'yes'})
        self.assertEqual(list((self.root/'tmp').glob('*.reg')), [])

    def test_later_launches_change_nothing(self):
        """Read back from Wine's own file, whatever the language of the names."""
        self.fixture()
        self.helper([voice('유나', 'ko-KR', '412'), voice('Samantha (영어)'), voice('Amélie (Canada)', 'fr-CA', 'c0c'), voice('Reed (台湾)', 'zh-TW', '404'),
                     voice('Mónica 2é1'), voice("O'Neill & [Söhne] = 1")])
        self.assertTrue(self.speech('--apply', 1)['changed'])
        self.assertIn('\\xc720\\xb098', (self.environment/'system.reg').read_text())
        for _ in range(2):
            self.assertFalse(self.speech('--apply', 1)['changed'])
        self.assertEqual(self.imports(), 1)

    def test_another_list_replaces_the_first(self):
        self.fixture()
        self.helper(AMERICAN)
        self.speech('--apply', 1)
        self.helper([voice('Anna', 'de-DE', '407'), voice('Samantha (Englisch)')])
        self.assertEqual(self.speech('--apply', 1), {'changed': True, 'voices': ['Anna', 'Samantha (Englisch)']})
        self.assertEqual(sorted(self.tokens()), ['RecallVoice01', r'RecallVoice01\Attributes', 'RecallVoice02', r'RecallVoice02\Attributes'])
        self.assertEqual(self.tokens()['RecallVoice01'][''], 'Anna')

    def test_an_engine_that_cannot_speak_offers_no_voice(self):
        self.fixture()
        self.assertEqual(self.speech('--apply', 1), {'changed': False, 'voices': []})
        self.assertEqual(self.imports(), 0)
        helper = self.helper(AMERICAN)
        self.speech('--apply', 1)
        helper.unlink()
        self.assertEqual(self.speech('--apply', 1), {'changed': True, 'voices': []})
        self.assertEqual(self.tokens(), {})
        self.assertNotIn('DefaultDefaultTokenId', self.machine()[VOICES])
        self.assertIn(WINE_VOICE, self.machine())
        self.assertFalse(self.speech('--apply', 1)['changed'])

    def test_the_other_engine_offers_the_same_voices(self):
        """Each engine carries the program in its own folder; after a switch there is nothing to do."""
        self.fixture()
        self.helper(AMERICAN).rename(self.base/'kept')
        fex = self.helper(AMERICAN, folder='aarch64-unix')
        self.assertTrue(self.speech('--apply', 1)['changed'])
        fex.unlink()
        self.helper(AMERICAN)
        self.assertFalse(self.speech('--apply', 1)['changed'])

    def test_no_usable_answer_leaves_what_is_registered(self):
        self.fixture()
        self.helper(AMERICAN)
        self.speech('--apply', 1)
        before = self.machine()
        for wrong in ({'status': 1}, {'output': ''}, {'output': 'Speech is not available'}, {'output': '[{"name": "Samantha"}]'}, {'output': '["Samantha"]'},
                      {'voices': [voice('Sam"antha')]}, {'voices': [voice('Sam\\antha')]}, {'voices': [voice('Sam\nantha')]}, {'voices': [voice('')]},
                      {'voices': [dict(voice('Samantha'), id='com.apple"\r\n[-HKEY_LOCAL_MACHINE]')]}, {'voices': [voice('Samantha', lcid='en')]},
                      {'voices': [voice(f'Voice {i}') for i in range(100)]}):
            self.helper(**{'voices': AMERICAN, **wrong})
            self.assertEqual(self.speech('--apply', 1), {'changed': False, 'voices': [], 'unavailable': True}, wrong)
        self.assertEqual(self.machine(), before)
        self.assertEqual(self.imports(), 1)

    def test_what_macos_prints_beside_the_answer_is_skipped(self):
        self.fixture()
        self.helper(AMERICAN, before='2026-12-22 09:00:00.000 recall-speech[71:3] Unable to list voice folder\n[AXTTSCommon] Invalid rule\n')
        self.assertTrue(self.speech('--apply', 1)['changed'])

    def test_a_failed_registry_tool_does_not_stop_a_launch(self):
        self.fixture()
        self.helper(AMERICAN)
        (self.root/'reg-fails').write_text('')
        self.assertEqual(self.speech('--apply', 1), {'changed': False, 'voices': ['Samantha', 'Daniel (United Kingdom)', 'Bad News'], 'failed': True})
        (self.root/'reg-fails').unlink()
        self.assertTrue(self.speech('--apply', 1)['changed'])

    def test_without_apply_it_only_reports(self):
        self.fixture()
        self.helper(AMERICAN)
        self.assertEqual(self.speech()['changed'], True)
        self.assertEqual((self.tokens(), self.imports()), ({}, 0))
        (self.environment/'system.reg').unlink()
        self.assertEqual(self.speech('--apply', 1), {'changed': False, 'voices': ['Samantha', 'Daniel (United Kingdom)', 'Bad News'], 'registry': 'unreadable'})

    def test_battlenets_language_comes_before_the_macs(self):
        self.fixture()
        self.helper(AMERICAN)
        state = self.state()

        def asked(**choice):
            (self.root/'state.json').write_text(json.dumps({**state, **choice}))
            self.speech()
            return json.loads((self.base/'asked.json').read_text())
        macs = asked()
        self.assertEqual(macs[0], '--voices')
        self.assertGreater(len(macs), 1)
        self.assertEqual(asked(battlenet_region='global', battlenet_language='enUS'), macs)
        self.assertEqual(asked(battlenet_region='global', battlenet_language='koKR'), ['--voices', 'ko-KR', *macs[1:]])
        self.assertEqual(asked(korean_support=True), ['--voices', 'ko-KR', *macs[1:]])
        self.assertEqual(asked(battlenet_region='cn', battlenet_language='zhCN'), ['--voices', 'zh-CN', *macs[1:]])

    def stop_monitor(self):
        """A launch leaves a monitor behind for its session, which here never ends."""
        try:
            os.kill(int((self.root / 'cache/monitor.pid').read_text()), signal.SIGTERM)
        except (OSError, ValueError):
            pass

    def test_a_launch_registers_them_before_battlenet_starts(self):
        self.fixture(launch=True)
        self.addCleanup(self.stop_monitor)
        self.helper(AMERICAN)
        events = self.call('launch')
        self.client_started(1)
        self.assertEqual([e for e in events if e['stage'] == 'speech_voices'],
                         [{'stage': 'speech_voices', 'changed': True, 'voices': ['Samantha', 'Daniel (United Kingdom)', 'Bad News']}])
        started = next(i for i, call in enumerate(self.calls()) if call[0].endswith('Battle.net.exe'))
        self.assertIn('import', [word for call in self.calls()[:started] for word in call])


if __name__ == '__main__':
    unittest.main()

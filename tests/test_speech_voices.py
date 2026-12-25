#!/usr/bin/env python3
"""recall-speech, the program that speaks for the engines (Overwatch's text to speech, REC-178): which of a
Mac's voices it offers, in which order, and that it speaks. Its source comes out of the Wine patch, so this
runs in a fresh checkout. The voices offered are chosen from made-up Macs (a build with SPEECH_TEST_VOICES
reads them from a file); the speaking uses this Mac's own voices, into memory: nothing is heard."""
import json
import os
from pathlib import Path
import socket
import struct
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
import speech_helper  # noqa: E402

PATCH = ROOT / 'patches/wine-text-to-speech.patch'
ELOQUENCE = ['Eddy', 'Flo', 'Grandma', 'Grandpa', 'Reed', 'Rocko', 'Sandy', 'Shelley']
CLASSIC = ['Albert', 'Bad News', 'Bahh', 'Bells', 'Boing', 'Bubbles', 'Cellos', 'Fred', 'Good News', 'Jester', 'Junior',
           'Kathy', 'Organ', 'Ralph', 'Superstar', 'Trinoids', 'Whisper', 'Wobble', 'Zarvox']
ENGLISH = {'en-US': 'Samantha', 'en-GB': 'Daniel', 'en-AU': 'Karen', 'en-IE': 'Moira', 'en-IN': 'Rishi', 'en-ZA': 'Tessa'}
OTHERS = {'de-DE': 'Anna', 'fr-FR': 'Thomas', 'fr-CA': 'Amélie', 'es-ES': 'Mónica', 'es-MX': 'Paulina', 'ko-KR': 'Yuna', 'ja-JP': 'Kyoko',
          'zh-CN': 'Tingting', 'zh-TW': 'Meijia', 'yue-HK': 'Sinji', 'pt-BR': 'Luciana', 'ru-RU': 'Milena', 'ar-001': 'Majed', 'nb-NO': 'Nora'}
STANDARD, ENHANCED, PREMIUM = 1, 2, 3
JOKES = ['Bad News', 'Bubbles', 'Whisper', 'Zarvox']


def voice(name, language, quality=STANDARD, kind='compact', **more):
    return {'id': f'com.apple.voice.{kind}.{language}.{name}', 'name': name, 'language': language, 'quality': quality,
            'gender': 2, 'novelty': False, 'personal': False, **more}


def new_mac():
    """The voices a Mac has before its owner downloads any."""
    voices = [voice(name, language) for language, name in {**ENGLISH, **OTHERS}.items()]
    for language in ('en-US', 'en-GB', 'de-DE', 'fr-FR', 'fr-CA', 'es-ES', 'es-MX', 'ko-KR', 'ja-JP', 'zh-CN', 'zh-TW', 'pt-BR'):
        names = [('Jacques' if name == 'Reed' and language == 'fr-FR' else name) for name in ELOQUENCE]
        voices += [voice(name, language, id=f'com.apple.eloquence.{language}.{name}', gender=0) for name in names]
    voices += [voice(name, 'en-US', id='com.apple.speech.synthesis.voice.' + name.replace(' ', ''), gender=0,
                     novelty=name not in ('Fred', 'Junior', 'Kathy', 'Ralph')) for name in CLASSIC]
    return voices


class Helper(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory(prefix='recall-speech-')
        cls.addClassCleanup(temp.cleanup)
        cls.folder = Path(temp.name).resolve()
        source = cls.folder / 'wine'
        source.mkdir()
        names = [speech_helper.SOURCE, 'dlls/msttsengine/speech_protocol.h']
        subprocess.run(['git', 'apply', *('--include=' + name for name in names), str(PATCH)], cwd=source, check=True,
                       env=dict(os.environ, GIT_CEILING_DIRECTORIES=str(cls.folder)))
        # As the engines carry it, and one that takes a made-up Mac's voices.
        cls.program, cls.choosing = cls.folder / 'recall-speech', cls.folder / 'choosing'
        speech_helper.build(source, cls.program, '26.0', f'-ffile-prefix-map={cls.folder}=/recall', dict(os.environ))
        subprocess.run([*speech_helper.command(source, cls.choosing, '26.0', '-O0'), '-DSPEECH_TEST_VOICES'], check=True)


class Offered(Helper):
    def offered(self, voices, *languages):
        path = self.folder / 'voices.json'
        path.write_text(json.dumps(voices))
        output = subprocess.run([str(self.choosing), '--voices', *languages], check=True, capture_output=True, text=True,
                                env=dict(os.environ, RECALL_SPEECH_TEST_VOICES=str(path))).stdout
        return json.loads(output)

    def names(self, voices, *languages):
        return [entry['name'] for entry in self.offered(voices, *languages)]

    def test_an_american_player(self):
        self.assertEqual(self.names(new_mac(), 'en-US'),
                         ['Samantha', 'Daniel (United Kingdom)', 'Karen (Australia)', 'Moira (Ireland)', 'Rishi (India)', 'Tessa (South Africa)',
                          'Reed', 'Shelley', *JOKES])

    def test_the_players_own_country_comes_first(self):
        names = self.names(new_mac(), 'en-GB', 'en-US')
        self.assertEqual(names[0], 'Daniel')
        self.assertIn('Samantha (United States)', names)

    def test_another_language_is_followed_by_english_named_in_that_language(self):
        self.assertEqual(self.names(new_mac(), 'de-DE'), ['Anna', 'Reed', 'Shelley', 'Samantha (Englisch)', *(name + ' (Englisch)' for name in JOKES)])
        self.assertEqual(self.names(new_mac(), 'ko-KR')[:4], ['Yuna', 'Reed', 'Shelley', 'Samantha (영어)'])
        self.assertEqual(self.names(new_mac(), 'fr-FR')[:4], ['Thomas', 'Amélie (Canada)', 'Jacques', 'Shelley'])

    def test_each_language_the_player_uses_has_a_voice(self):
        names = self.names(new_mac(), 'en-US', 'de-DE', 'ko-KR')
        self.assertEqual(names[8:], ['Anna (German)', 'Yuna (Korean)', *JOKES])

    def test_chinese(self):
        first = {setting: self.offered(new_mac(), setting)[0]['name'] for setting in
                 ('zh-CN', 'zh-Hans-CN', 'zh-Hans-US', 'zh-TW', 'zh-Hant-TW', 'zh-Hant-HK', 'zh-Hant-MO', 'zh-HK')}
        self.assertEqual(first, {'zh-CN': 'Tingting', 'zh-Hans-CN': 'Tingting', 'zh-Hans-US': 'Tingting', 'zh-TW': 'Meijia', 'zh-Hant-TW': 'Meijia',
                                 'zh-Hant-HK': 'Meijia', 'zh-Hant-MO': 'Meijia', 'zh-HK': 'Meijia'})
        cantonese = lambda setting: [v['id'] for v in self.offered(new_mac(), setting) if v['language'] == 'yue-HK']
        self.assertEqual([len(cantonese(setting)) for setting in ('zh-Hant-HK', 'zh-Hant-MO', 'zh-Hant-TW', 'zh-Hans-CN')], [1, 1, 0, 0])

    def test_a_setting_without_a_voice_of_its_own(self):
        """German in Austria, Spanish in Latin America, English in Germany: the closest voices there are."""
        first = {setting: self.offered(new_mac(), setting)[0]['name'] for setting in ('de-AT', 'es-419', 'es-AR', 'es', 'en-DE', 'pt-PT', 'nb', 'no')}
        self.assertEqual(first, {'de-AT': 'Anna', 'es-419': 'Paulina', 'es-AR': 'Paulina', 'es': 'Mónica', 'en-DE': 'Samantha', 'pt-PT': 'Luciana',
                                 'nb': 'Nora', 'no': 'Nora'})
        # A language no voice speaks, or no language at all: English.
        for settings in (('eo',), ('', 'xx-YY'), ()):
            self.assertEqual(self.names(new_mac(), *settings)[0].split(' (')[0], 'Samantha')

    def test_a_better_version_takes_its_place(self):
        """Overwatch seems to keep a choice by its place in the list: nothing may move when a voice is downloaded."""
        mac = new_mac()
        before = self.offered(mac, 'en-US')
        mac += [voice('Samantha (Enhanced)', 'en-US', ENHANCED, 'enhanced'), voice('Daniel (Premium)', 'en-GB', PREMIUM, 'premium'),
                voice('Daniel (Enhanced)', 'en-GB', ENHANCED, 'enhanced')]
        after = self.offered(mac, 'en-US')
        self.assertEqual([v['name'] for v in after], [v['name'] for v in before])
        self.assertEqual([after[0]['id'], after[1]['id']], ['com.apple.voice.enhanced.en-US.Samantha (Enhanced)', 'com.apple.voice.premium.en-GB.Daniel (Premium)'])
        self.assertEqual(after[2:], before[2:])

    def test_downloaded_voices_go_last(self):
        mac = new_mac()
        before = self.names(mac, 'en-US')
        mac = [voice('Ava (Premium)', 'en-US', PREMIUM, 'premium'), voice('Zoe (Enhanced)', 'en-US', ENHANCED, 'enhanced'),
               voice('Petra (Premium)', 'de-DE', PREMIUM, 'premium'), *mac]
        self.assertEqual(self.names(mac, 'en-US'), [*before, 'Ava (Premium)', 'Zoe (Enhanced)'])  # Petra speaks a language the player does not use

    def test_personal_voices_are_never_offered(self):
        mac = new_mac() + [voice('Me', 'en-US', PREMIUM, id='com.apple.speech.personalvoice.1', personal=True)]
        self.assertEqual(self.names(mac, 'en-US'), self.names(new_mac(), 'en-US'))

    def test_what_the_registry_gets(self):
        numbers = {'en-US': '409', 'en-GB': '809', 'ko-KR': '412', 'zh-CN': '804', 'zh-TW': '404', 'yue-HK': 'c04', 'de-DE': '407', 'ar-001': '401',
                   'es-MX': '80a', 'pt-BR': '416', 'ja-JP': '411'}
        for language, number in numbers.items():
            setting = {'yue-HK': 'zh-Hant-HK'}.get(language, language)
            found = {v['language']: v['lcid'] for v in self.offered(new_mac(), setting)}
            self.assertEqual(found[language], number, language)
        self.assertEqual({v['gender'] for v in self.offered(new_mac(), 'en-US')}, {'Female', ''})

    def test_a_mac_without_voices(self):
        self.assertEqual(self.offered([], 'en-US'), [])


def makers():
    """macOS's own speech processes, which make the sound: {pid: priority}."""
    rows = subprocess.check_output(['/bin/ps', '-axo', 'pid=,pri=,comm='], text=True).splitlines()
    return {int(pid): int(priority) for pid, priority, path in (row.split(None, 2) for row in rows)
            if '.appex/Contents/MacOS/' in path and path.endswith(('AUSP', 'Synthesizer'))}


class Speaking(Helper):
    def setUp(self):
        self.others = makers()
        self.ours, theirs = socket.socketpair()
        self.process = subprocess.Popen([str(self.program), '--speak'], stdin=theirs)
        theirs.close()
        self.ours.settimeout(20)
        self.addCleanup(self.finish)
        self.voices = json.loads(subprocess.run([str(self.program), '--voices', 'en-US'], check=True, capture_output=True, text=True).stdout)
        if not self.voices:
            self.skipTest('this Mac has no voices')

    def finish(self):
        self.ours.close()
        self.process.kill()
        self.process.wait()

    def receive(self, count):
        data = b''
        while len(data) < count:
            piece = self.ours.recv(count - len(data))
            if not piece:
                raise EOFError
            data += piece
        return data

    def say(self, text, voice=None, language='en-US', rate=22050, speed=1.0):
        voice, language, text = (part.encode(code) for part, code in ((self.voices[0]['id'] if voice is None else voice, 'utf-8'), (language, 'utf-8'), (text, 'utf-16-le')))
        self.ours.sendall(struct.pack('<IIffIII', 0x31485053, rate, speed, 1.0, len(voice), len(language), len(text)) + voice + language + text)
        sound, self.pieces = b'', []
        while (size := struct.unpack('<i', self.receive(4))[0]) > 0:
            self.pieces.append(size / 2 / rate)
            sound += self.receive(size)
        self.assertEqual(size, 0)
        samples = struct.unpack(f'<{len(sound) // 2}h', sound)
        return len(samples) / rate, max((abs(s) for s in samples), default=0) / 32768

    def test_lines_of_chat(self):
        line = 'Reinhardt, please swap. We need more healing on the point.'
        seconds, peak = self.say(line)
        self.assertTrue(1.5 < seconds < 6 and 0.2 < peak <= 1, (seconds, peak))
        faster, _ = self.say(line, speed=3.0)
        self.assertAlmostEqual(seconds / faster, 3, delta=0.6)
        for rate in (8000, 44100, 48000):
            self.assertAlmostEqual(self.say(line, rate=rate)[0], seconds, delta=0.15)
        # A game plays from the first piece on, so that one holds enough to go on from.
        self.assertGreaterEqual(self.pieces[0], 0.3)

    def test_every_offered_voice_speaks(self):
        for offered in self.voices:
            seconds, peak = self.say('Nice shot.', offered['id'], offered['language'])
            self.assertTrue(seconds > 0.2 and peak > 0.1, (offered['name'], seconds, peak))

    def test_macos_makes_the_sound_in_the_background(self):
        """At macOS's own priority, 55, each line of chat takes the game's threads off their cores (recall_speech.m)."""
        for offered in {v['id'].rsplit('.', 1)[0]: v for v in self.voices if v['language'] == 'en-US'}.values():
            for _ in range(2):
                self.say('Nice shot.', offered['id'], offered['language'])
        ours = {pid: priority for pid, priority in makers().items() if pid not in self.others}
        self.assertTrue(ours, 'macOS speaks from other processes now: recall_speech.m looks for the wrong ones')
        self.assertEqual(set(ours.values()), {4}, ours)
        # One that ends is started again by macOS for the next line, and found again.
        ended = min(ours)
        os.kill(ended, 9)
        for offered in self.voices[:2]:
            self.say('Nice shot.', offered['id'], offered['language'])
        again = {pid: priority for pid, priority in makers().items() if pid not in self.others and pid not in ours}
        self.assertTrue(set(again.values()) <= {4}, again)

    def test_another_programs_speech_is_left_alone(self):
        """Discord can read messages aloud too, and a player may turn VoiceOver on during a game."""
        self.say('Nice shot.')
        before, label = makers(), f'org.overwatch2mac.speech-test.{os.getpid()}'
        self.addCleanup(subprocess.run, ['/bin/launchctl', 'remove', label], capture_output=True)
        # launchd starts this one, as it starts an app, so it isn't one of this test's processes. It writes to a file.
        if subprocess.run(['/bin/launchctl', 'submit', '-l', label, '--', '/usr/bin/say', '-o', str(self.folder / 'other.aiff'), 'One two three. ' * 4000]).returncode:
            self.skipTest('launchd starts nothing in this session')
        deadline = time.monotonic() + 15
        while not (theirs := makers().keys() - before.keys()) and time.monotonic() < deadline:
            time.sleep(0.02)
        self.assertTrue(theirs, 'the other program did not speak')
        for _ in range(4):
            self.say('Nice shot.')
        after = makers()
        self.assertTrue(theirs & after.keys(), 'the other program ended too soon')
        self.assertNotIn(4, [after[pid] for pid in theirs & after.keys()])
        self.assertEqual({after[pid] for pid in before.keys() & after.keys() - self.others.keys()}, {4})

    def test_a_text_with_nothing_to_say_ends(self):
        for text in ('', ' ', '\n'):
            self.assertLess(self.say(text)[0], 1, repr(text))
        self.assertGreater(self.say('Hello.')[0], 0.2)

    def test_a_voice_that_is_gone_is_replaced_by_the_macs_own(self):
        self.assertGreater(self.say('Hello.', 'com.apple.voice.premium.en-US.Nobody')[0], 0.2)

    def test_it_ends_with_the_game(self):
        self.say('Hello.')
        self.ours.close()
        self.assertEqual(self.process.wait(timeout=5), 0)

    def test_anything_else_on_the_line_ends_it(self):
        self.ours.sendall(b'\0' * 64)
        self.assertEqual(self.process.wait(timeout=5), 1)


if __name__ == '__main__':
    unittest.main()

"""tests/keyboard/session.py: what a session's own records say about the keyboard, from made-up rows."""
import json
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tests/keyboard'))
import session  # noqa: E402


def row(second, **changes):
    base = {'schema': 1, 'unix_ms': 1800000000000 + second * 1000, 'pid': 77, 'exe': 'Overwatch.exe', 'mode': 'raw', 'app_active': True,
            'key_source': 'hid', 'raw_source': 'hid', 'hid_access': 'granted', 'appkit_update_cycle': 'off',
            'key_events': 4, 'raw_moves': 900, 'moves_delivered': 900, 'hid_keys': 4 * (second + 1), 'hid_keys_refused': 0,
            'hid_keys_appkit_dropped': 4 * (second + 1), 'hid_keys_hid_dropped': 0, 'hid_keys_stale_dropped': 0, 'key_held': 0}
    base.update({name: 0 for name in session.STEPS})
    base.update(key_downs=2, key_ups=2, key_hid_downs=2, key_hid_ups=2, key_queued_downs=2, key_queued_ups=2,
                key_taken_downs=2, key_taken_ups=2, key_sent_downs=2, key_sent_ups=2, key_ups_unheld=2)
    base.update(changes)
    return base


def quiet(second, held):
    silent = {name: 0 for name in session.STEPS}
    return row(second, key_events=0, key_held=held, hid_keys=8, hid_keys_appkit_dropped=8, **silent)


class KeyboardSessionTest(unittest.TestCase):
    RECORD = {'engine': 'fex', 'runtime': 'fex-20261215.1', 'logging': 'mouse', 'mouse_input': 'high-precision', 'faster_keys': True, 'key_source': 'hid'}

    def test_the_mac_pointer_while_aiming(self):
        report = [row(0, cursor_hidden=True, cursor_hides=1), row(1, cursor_hidden=True),
                  row(2, cursor_hidden=False, cursor_unhides=1, cursor_arrows=1), row(3, mode='legacy', cursor_hidden=False, cursor_unhides=5)]
        summary = session.summarize(self.RECORD, report)
        self.assertEqual(summary['pointer'], {'seconds': 3, 'seconds_hidden': 2, 'hides': 1, 'shows': 1, 'arrows': 1})
        self.assertIn('Mac pointer while aiming: hidden in 2 of 3 s; driver hides 1, shows 1, arrows 1.', session.describe(summary))
        older = session.summarize(self.RECORD, [row(0)])
        self.assertNotIn('pointer', older)
        self.assertIn("This engine does not report the Mac pointer's state (fex-20261215.2 and later do).", session.describe(older))

    def test_the_route_the_game_used_and_every_step_of_a_key(self):
        report = [row(0), row(1), *[quiet(second, 1) for second in range(2, 16)], row(16, hid_keys=12, hid_keys_appkit_dropped=12),
                  {'exe': 'Battle.net.exe', 'mode': 'legacy', 'app_active': True, 'key_source': 'appkit', 'raw_source': 'gcmouse'}]
        summary = session.summarize(self.RECORD, report)
        self.assertEqual((summary['seconds_aiming'], summary['got']['keys'], summary['got']['mouse']), (17, ['hid'], ['hid']))
        self.assertEqual((summary['direct_keys']['hid_keys'], summary['key_events']), (12, 12))
        self.assertEqual((summary['not_taken_from_queue'], summary['not_passed_to_windows'], summary['held_most']), (0, 0, 1))
        self.assertEqual(summary['quiet_stretches'], [{'began_unix_ms': 1800000002000, 'seconds': 14, 'held_fewest': 1, 'held_most': 1}])
        text = '\n'.join(session.describe(summary))
        self.assertIn('keyboard hid, mouse hid; Input Monitoring granted', text)
        self.assertIn('12 keys delivered by the direct reader', text)
        self.assertIn('Keys that did not get through: none.', text)
        self.assertIn('Quiet keyboard with a moving mouse: 14 s', text)
        self.assertIn('keys held throughout: 1', text)

    def test_keys_that_did_not_get_through_are_named_by_step(self):
        report = [row(0), row(1, key_ups_unrouted=1, key_queued_ups=1, key_taken_ups=1, key_sent_ups=1, key_held=1),
                  row(2, key_send_failures=1, key_sent_downs=1), row(3, key_taken_downs=1, key_sent_downs=1), row(4, key_unmapped=1, key_sent_ups=1)]
        summary = session.summarize(self.RECORD, report)
        self.assertEqual((summary['steps']['key_ups_unrouted'], summary['steps']['key_send_failures']), (1, 1))
        self.assertEqual((summary['not_taken_from_queue'], summary['not_passed_to_windows'], summary['held_most']), (1, 0, 1))
        text = '\n'.join(session.describe(summary))
        self.assertIn('1 release(s) found no window to take them; Windows refused 1 key(s); 1 key(s) were never taken out', text)
        self.assertIn('No stretch of three seconds or more', text)

    def test_a_direct_route_that_delivered_nothing_and_an_older_engine(self):
        # Asked for the direct reader, and it is on, but every key was left to AppKit.
        idle = [row(second, hid_keys=0, hid_keys_refused=4 * (second + 1), hid_keys_appkit_dropped=0) for second in range(3)]
        self.assertIn('NO key came through the direct reader', '\n'.join(session.describe(session.summarize(self.RECORD, idle))))
        # An engine from before the counters, on the incident's route.
        old = [{key: value for key, value in row(second, key_source='appkit', raw_source='gcmouse', hid_access='denied').items()
                if key not in session.STEPS and key != 'key_held'} for second in range(3)]
        summary = session.summarize(dict(self.RECORD, runtime='fex-20261214.1'), old)
        self.assertFalse(summary['counts_each_step'])
        text = '\n'.join(session.describe(summary))
        self.assertIn('keyboard appkit, mouse gcmouse; Input Monitoring denied', text)
        self.assertIn('does not count keys at each step', text)
        self.assertIn('left no report of aiming', '\n'.join(session.describe(session.summarize(self.RECORD, []))))

    def test_the_newest_session_in_which_the_game_ran(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for name, exe in [('20261215T180000Z', 'Overwatch.exe'), ('20261215T190000Z', 'Battle.net.exe')]:
                (root / 'logs/sessions' / name).mkdir(parents=True)
                (root / 'logs/sessions' / name / 'session.json').write_text(json.dumps(self.RECORD))
                lines = [json.dumps(row(0, exe=exe)), '{"half":']  # a report still being written ends in half a line
                (root / 'logs/sessions' / name / 'input-77.jsonl').write_text('\n'.join(lines))
            found, record, report = session.newest(root)
            self.assertEqual((found.name, record['engine'], len(report)), ('20261215T180000Z', 'fex', 1))
            self.assertEqual(session.newest(root, '20261215T190000Z')[0].name, '20261215T190000Z')
            self.assertIsNone(session.newest(root / 'none')[0])


if __name__ == '__main__':
    unittest.main()

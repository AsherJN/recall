"""A game-only, count-only keyboard timeline. All inputs here are synthetic."""
from datetime import datetime
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent / 'keyboard'))
import evidence


def samples():
    return [dict(unix_ms=(i+1)*1000, key_events=n, raw_moves=100, moves_delivered=98,
                 app_active=True, hidden=True, clipping=True, mode='raw', activations=0, resigns=0,
                 mouselook_enters=0, mouselook_exits=0, key_source='appkit',
                 **dict.fromkeys(evidence.HID, 0)) for i, n in enumerate((2, 0, 0, 0, 2))]


EVENTS = [(0.2, 'press'), (0.6, 'repeat'), (0.7, 'release'), (4.3, 'press'), (4.8, 'release')]


class KeyboardEvidence(unittest.TestCase):
    def test_archived_system_counts_do_not_assume_game_focus_or_identify_repeats(self):
        def event(at, kind, process='Siri'):
            return f'1970-01-01 00:00:{at:09.6f}+0000 {process}: #HotKey: event modifiers ignored type: {kind}'

        lines = [event(0.2, 10), event(0.6, 10), event(0.7, 11), event(2, 10, 'Other'), event(2, 101),
                 event(4.3, 10), event(4.8, 12), event(5.1, 10)]
        result = evidence.hotkey_counts(samples(), reversed(lines))
        self.assertEqual(result['outside_report'], 1)
        self.assertEqual(result['within_report'], {'down_including_repeats': 3, 'release': 1, 'modifier': 1})
        gap, = result['gaps']
        self.assertEqual(gap['duration_s'], 3.6)
        self.assertEqual(gap['system_before'], {'down_including_repeats': 2, 'release': 1})
        self.assertEqual(gap['appkit_through_first_cutoff'], 2)

    def test_only_game_focus_and_event_types(self):
        header = '2026-11-02 13:12:13.250000-0800 WindowServer: [SkyLight:KeyboardEvent] '
        messages = ['delivery manager destinations for kCGSEventKeyDown',
                    'kCGSEventKeyDown was part of a sequence', 'kCGSEventKeyUp', 'kCGSEventFlagsChanged']
        lines = [header + text + f' <keyboardFocus; pid: {pid}>' for pid in (12345, 123) for text in messages]
        lines.append(header + 'kCGSEventKeyDown <keyboardFocus; pid: 123>')
        events = list(evidence.system_events(lines, 123))
        self.assertEqual([kind for _, kind in events], ['press', 'repeat', 'release', 'modifier'])
        self.assertEqual(events[0][0], datetime.fromisoformat('2026-11-02T13:12:13.250-08:00').timestamp())

    def test_report_time_is_the_end_of_the_interval(self):
        result = evidence.compare(samples(), EVENTS)
        self.assertEqual(result['cumulative_count_agreements'], 5)
        gap, = result['gaps']
        self.assertEqual(gap['cumulative_before'], {'press': 1, 'release': 1, 'repeat': 1})
        self.assertEqual((gap['complete_reports'], gap['duration_s'], gap['appkit_events']), (3, 3.6, 0))
        self.assertEqual((gap['raw_moves'], gap['delivered']), (300, 294))
        self.assertTrue(gap['active_aim'] and gap['mouse_every_report'])

    def test_incomplete_or_misaligned_counts(self):
        self.assertFalse(evidence.compare(samples(), [])['gaps'])
        self.assertNotIn('cumulative_before', evidence.compare(samples(), EVENTS[1:])['gaps'][0])
        rows = samples()
        rows[0]['key_events'], rows[2]['key_events'] = 0, 2
        self.assertNotIn('cumulative_before', evidence.compare(rows, EVENTS)['gaps'][0])
        del rows[1]
        gap, = evidence.compare(rows, EVENTS)['gaps']
        self.assertFalse(gap['continuous'])
        self.assertNotIn('delivered', gap)
        with self.assertRaises(ValueError):
            evidence.compare(rows[::-1], EVENTS)
        del rows[0]['key_events']
        with self.assertRaisesRegex(ValueError, 'original local'):
            evidence.compare(rows, EVENTS)

    def test_direct_counters_are_cumulative(self):
        rows = samples()
        for i, row in enumerate(rows):
            row.update(key_source='hid', hid_keys=10+i, hid_keys_refused=int(i >= 2))
        gap, = evidence.compare(rows, EVENTS)['gaps']
        self.assertEqual(gap['key_source'], 'hid')
        self.assertEqual(gap['hid_changes']['hid_keys'], 3)
        self.assertEqual(gap['hid_changes']['hid_keys_refused'], 1)
        rows[2].update(hid_keys=0, key_source='appkit', resigns=1, raw_moves=0)
        gap, = evidence.compare(rows, EVENTS)['gaps']
        self.assertIsNone(gap['hid_changes'])
        self.assertEqual(gap['key_source'], 'unknown or changed')
        self.assertFalse(gap['active_aim'] or gap['mouse_every_report'])


if __name__ == '__main__':
    unittest.main()

#!/usr/bin/env python3
"""What a play session's own records say about the keyboard and the mouse: counts, never keys.

    python3 tests/keyboard/session.py                       # the newest session of the Keyboard QA copy
    python3 tests/keyboard/session.py --root <data folder>  # another data folder
    python3 tests/keyboard/session.py --session 20261215T180000Z

Reads, on this Mac only, a session's record (session.json: what the launch asked for) and the
game's own Mouse report (input-<pid>.jsonl of Overwatch.exe: what it got, one row a second). It
needs Mouse logging. It answers, in this order:

- which engine ran, and which route the launch asked for;
- which route the game really used while aiming: the keyboard's (AppKit or direct) and the
  mouse's (GCMouse or direct), and whether the direct reader delivered keys;
- whether every key that macOS handed over went into Wine's queue, was taken out and was
  accepted by Windows (engines from fex-20261215.1 and phase2-20261215.1 count each step);
- every stretch of three seconds or more with mouse movement and no keyboard activity, with the
  number of keys the driver held through it.

Nothing is sent anywhere, and no key is ever named: the report holds counts only.
"""
import argparse
import json
from pathlib import Path

QA_ROOT = Path.home() / 'Library/Application Support/Recall Keyboard QA/Overwatch2Mac'
STEPS = ('key_downs', 'key_ups', 'key_repeats', 'key_flags', 'key_hid_downs', 'key_hid_ups',
         'key_queued_downs', 'key_queued_ups', 'key_queued_flags', 'key_recovery_ups',
         'key_taken_downs', 'key_taken_ups', 'key_unmapped', 'key_sent_downs', 'key_sent_ups', 'key_send_failures',
         'key_ups_unheld', 'key_ups_unrouted', 'key_ups_front', 'key_ups_aim', 'key_repeats_orphaned')
HID = ('hid_keys', 'hid_keys_appkit_dropped', 'hid_keys_hid_dropped', 'hid_keys_refused', 'hid_keys_stale_dropped')


def rows(path):
    found = []
    for line in path.read_text(errors='replace').splitlines():
        try:
            row = json.loads(line)
        except ValueError:
            continue  # a report still being written can end in half a line
        if isinstance(row, dict):
            found.append(row)
    return found


def aiming(row):
    return row.get('exe') == 'Overwatch.exe' and row.get('app_active') and row.get('mode') == 'raw'


def summarize(record, report):
    """The answers as a dictionary; REPORT is the game's rows, oldest first."""
    aim = [row for row in report if aiming(row)]
    counted = [row for row in aim if all(isinstance(row.get(name), int) for name in STEPS) and isinstance(row.get('key_held'), int)]
    result = {
        'engine': record.get('engine'), 'runtime': record.get('runtime'), 'logging': record.get('logging'),
        'asked': {'mouse': record.get('mouse_input'), 'faster_keys': record.get('faster_keys'), 'keys': record.get('key_source')},
        'seconds_aiming': len(aim),
        'got': {'keys': sorted({row.get('key_source') for row in aim} - {None}), 'mouse': sorted({row.get('raw_source') for row in aim} - {None}),
                'input_monitoring': sorted({row.get('hid_access') for row in aim} - {None}),
                'appkit_loop': sorted({row.get('appkit_update_cycle') for row in aim} - {None})},
        'key_events': sum(row.get('key_events', 0) for row in aim),
        'mouse_moves_delivered': sum(row.get('moves_delivered', 0) for row in aim),
        'counts_each_step': bool(counted),
    }
    # The direct reader's counters run from the process's start: the last row has the totals.
    if aim:
        result['direct_keys'] = {name: aim[-1].get(name, 0) for name in HID}
    if counted:
        total = {name: sum(row[name] for row in counted) for name in STEPS}
        result['steps'] = total
        result['held_most'] = max(row['key_held'] for row in counted)
        result['held_at_end'] = counted[-1]['key_held']
        # Every key Wine's queue got was taken out; every key taken out with a Windows key went to
        # Windows, which accepted it or refused it.
        queued = total['key_queued_downs'] + total['key_queued_ups']
        taken = total['key_taken_downs'] + total['key_taken_ups']
        sent = total['key_sent_downs'] + total['key_sent_ups']
        result['not_taken_from_queue'] = queued - taken
        result['not_passed_to_windows'] = taken - total['key_unmapped'] - sent - total['key_send_failures']
    # Stretches without keyboard activity while the mouse moved, as Save Logs marks them.
    quiet, run = [], []
    for row in aim:
        silent = row.get('key_events', 0) == 0 and row.get('key_hid_downs', 0) == 0 and row.get('key_hid_ups', 0) == 0
        if silent and row.get('raw_moves', 0) > 0 and row.get('moves_delivered', 0) > 0:
            run.append(row)
            continue
        if len(run) >= 3:
            held = [r['key_held'] for r in run if isinstance(r.get('key_held'), int)]
            quiet.append({'began_unix_ms': run[0].get('unix_ms'), 'seconds': len(run),
                          'held_fewest': min(held) if held else None, 'held_most': max(held) if held else None})
        run = []
    result['quiet_stretches'] = quiet
    # The Mac pointer while aiming, from engines that report it (fex-20261215.2 on): seconds macOS's
    # hide held it hidden, and how often the driver hid it, showed it again or put the arrow up
    # because the pointer had left the game's windows.
    pointer = [row for row in aim if isinstance(row.get('cursor_hidden'), bool)]
    if pointer:
        result['pointer'] = {'seconds': len(pointer), 'seconds_hidden': sum(1 for row in pointer if row['cursor_hidden']),
                             'hides': sum(row.get('cursor_hides', 0) for row in pointer),
                             'shows': sum(row.get('cursor_unhides', 0) for row in pointer),
                             'arrows': sum(row.get('cursor_arrows', 0) for row in pointer)}
    return result


def describe(summary):
    asked, got = summary['asked'], summary['got']
    lines = [f"Engine: {summary['engine']} ({summary['runtime']}). Logging: {summary['logging']}.",
             f"Asked for: keyboard {asked['keys'] or ('hid' if asked['faster_keys'] else 'appkit')}, mouse {asked['mouse']}."]
    if not summary['seconds_aiming']:
        return lines + ['The game left no report of aiming: Mouse logging was off, or the game never took the mouse.']
    lines.append(f"Got, over {summary['seconds_aiming']} s of aim: keyboard {' and '.join(got['keys']) or 'unknown'}, "
                 f"mouse {' and '.join(got['mouse']) or 'unknown'}; Input Monitoring {' and '.join(got['input_monitoring']) or 'unknown'}; "
                 f"AppKit's display-synchronized loop {' and '.join(got['appkit_loop']) or 'unknown'}.")
    direct = summary.get('direct_keys', {})
    if got['keys'] == ['hid']:
        lines.append(f"Direct keyboard: {direct.get('hid_keys', 0)} keys delivered by the direct reader, {direct.get('hid_keys_refused', 0)} left to AppKit, "
                     f"{direct.get('hid_keys_appkit_dropped', 0)} AppKit copies dropped as duplicates, {direct.get('hid_keys_stale_dropped', 0)} stale copies dropped."
                     + ('' if direct.get('hid_keys', 0) else ' NO key came through the direct reader: the route is AppKit in practice.'))
    lines.append(f"Keyboard events {summary['key_events']}, mouse moves delivered {summary['mouse_moves_delivered']}.")
    pointer = summary.get('pointer')
    if pointer:
        lines.append(f"Mac pointer while aiming: hidden in {pointer['seconds_hidden']} of {pointer['seconds']} s; "
                     f"driver hides {pointer['hides']}, shows {pointer['shows']}, arrows {pointer['arrows']}.")
    else:
        lines.append("This engine does not report the Mac pointer's state (fex-20261215.2 and later do).")
    if not summary['counts_each_step']:
        lines.append('This engine does not count keys at each step (older than fex-20261215.1 / phase2-20261215.1).')
    else:
        steps = summary['steps']
        lines.append(f"macOS handed over {steps['key_downs']} presses, {steps['key_ups']} releases, {steps['key_repeats']} repeats and {steps['key_flags']} modifier changes"
                     f" (direct reader: {steps['key_hid_downs']} presses, {steps['key_hid_ups']} releases).")
        lines.append(f"Wine's queue got {steps['key_queued_downs']} presses and {steps['key_queued_ups']} releases; Wine took out {steps['key_taken_downs']} and {steps['key_taken_ups']}; "
                     f"Windows accepted {steps['key_sent_downs']} and {steps['key_sent_ups']}, refused {steps['key_send_failures']}.")
        problems = []
        if steps['key_ups_unrouted']:
            problems.append(f"{steps['key_ups_unrouted']} release(s) found no window to take them")
        if steps['key_send_failures']:
            problems.append(f"Windows refused {steps['key_send_failures']} key(s)")
        if summary['not_taken_from_queue']:
            problems.append(f"{summary['not_taken_from_queue']} key(s) were never taken out of Wine's queue")
        if summary['not_passed_to_windows']:
            problems.append(f"{summary['not_passed_to_windows']} key(s) taken out of the queue never reached Windows")
        lines.append('Keys that did not get through: ' + ('; '.join(problems) if problems else 'none') + '.')
        lines.append(f"Releases by a fallback window: {steps['key_ups_front']} front, {steps['key_ups_aim']} aim. Releases the driver made itself: {steps['key_recovery_ups']}. "
                     f"Most keys held at once: {summary['held_most']}; held as the report ended: {summary['held_at_end']}.")
    if summary['quiet_stretches']:
        for stretch in summary['quiet_stretches']:
            held = '' if stretch['held_fewest'] is None else f", keys held throughout: {stretch['held_fewest']}" + (
                '' if stretch['held_most'] == stretch['held_fewest'] else f" to {stretch['held_most']}")
            lines.append(f"Quiet keyboard with a moving mouse: {stretch['seconds']} s from unix ms {stretch['began_unix_ms']}{held}.")
    else:
        lines.append('No stretch of three seconds or more with a moving mouse and a silent keyboard.')
    return lines


def newest(root, wanted=None):
    sessions = sorted((p for p in (root / 'logs/sessions').iterdir() if p.is_dir()), reverse=True) if (root / 'logs/sessions').is_dir() else []
    for folder in sessions:
        if wanted and folder.name != wanted:
            continue
        reports = [rows(path) for path in sorted(folder.glob('input-*.jsonl'))]
        game = [report for report in reports if any(row.get('exe') == 'Overwatch.exe' for row in report)]
        if game or wanted:
            record = json.loads((folder / 'session.json').read_text()) if (folder / 'session.json').exists() else {}
            return folder, record, max(game, key=len) if game else []
    return None, {}, []


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--root', type=Path, default=QA_ROOT, help='the data folder (default: the Keyboard QA copy)')
    parser.add_argument('--session', help='a session folder name; default the newest in which the game ran')
    parser.add_argument('--json', action='store_true', help='print the numbers as JSON')
    args = parser.parse_args()
    folder, record, report = newest(args.root, args.session)
    if not folder:
        raise SystemExit(f'No session with a game report under {args.root}/logs/sessions (Mouse logging must be on).')
    summary = summarize(record, report)
    print(f'Session {folder.name} in {args.root}')
    print(json.dumps(summary, indent=2) if args.json else '\n'.join(describe(summary)))


if __name__ == '__main__':
    main()

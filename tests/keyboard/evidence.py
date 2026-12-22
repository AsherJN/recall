#!/usr/bin/env python3
"""Check a local Mouse report against WindowServer's game-only counts.

Supply a saved syslog excerpt with --system, or use --mac before the Mac's
info lines expire. No key identities are parsed or reported. A partial
excerpt can show a gap but cannot establish a balance from session start.
Optionally compare a separate count of system events from a saved Siri
extract. These include repeats and do not identify the receiving app.
"""
import argparse
from bisect import bisect_left, bisect_right
from collections import Counter
from datetime import datetime
import json
from pathlib import Path
import re
import subprocess

HID = ('hid_keys', 'hid_keys_appkit_dropped', 'hid_keys_hid_dropped', 'hid_keys_stale_dropped', 'hid_keys_refused')


def system_events(lines, pid):
    for line in lines:
        if 'SkyLight:KeyboardEvent]' not in line or f'<keyboardFocus; pid: {pid}>' not in line:
            continue
        if 'kCGSEventKeyDown' in line and 'delivery manager destinations' in line:
            event = 'press'
        elif 'kCGSEventKeyDown was part of a sequence' in line:
            event = 'repeat'
        elif 'kCGSEventKeyUp' in line:
            event = 'release'
        elif 'kCGSEventFlagsChanged' in line:
            event = 'modifier'
        else:
            continue
        at = datetime.strptime(line[:31], '%Y-%m-%d %H:%M:%S.%f%z').timestamp()
        yield at, event


def hotkey_counts(rows, lines):
    """Preserved Mac-wide counts. Never infer focus or classify repeats here."""
    classes = {'10': 'down_including_repeats', '11': 'release', '12': 'modifier'}
    clocks = [row['unix_ms']/1000 for row in rows]
    events = []
    outside = 0
    for line in lines:
        if 'Siri:' not in line or '#HotKey: event modifiers' not in line:
            continue
        match = re.search(r'\btype:\s*(10|11|12)\b', line)
        if not match:
            continue
        at = datetime.strptime(line[:31], '%Y-%m-%d %H:%M:%S.%f%z').timestamp()
        if clocks[0]-1 < at <= clocks[-1]:
            events.append((at, classes[match[1]]))
        else:
            outside += 1
    events.sort(key=lambda event: event[0])
    counts, gaps = Counter(), []
    for i, (at, kind) in enumerate(events):
        counts[kind] += 1
        if i+1 == len(events) or events[i+1][0] - at < 3:
            continue
        end = bisect_left(clocks, at)
        gap = {'duration_s': round(events[i+1][0]-at, 6), 'last': kind, 'next': events[i+1][1],
               'system_before': dict(counts)}
        if clocks[end] < events[i+1][0]:
            gap['appkit_through_first_cutoff'] = sum(row['key_events'] for row in rows[:end+1])
        gaps.append(gap)
    return {'outside_report': outside, 'within_report': dict(counts), 'gaps': gaps}


def mac_command(rows):
    pid = rows[0]['pid']
    start = datetime.fromtimestamp(rows[0]['unix_ms']/1000 - 1)
    end = datetime.fromtimestamp(rows[-1]['unix_ms']/1000 + 1)
    return ['/usr/bin/log', 'show', '--style', 'syslog', '--info', '--start', f'{start:%Y-%m-%d %H:%M:%S}',
            '--end', f'{end:%Y-%m-%d %H:%M:%S}', '--predicate',
            f'process == "WindowServer" AND category == "KeyboardEvent" AND eventMessage CONTAINS "pid: {pid}>"']


def hid_changes(rows):
    """Counters are cumulative. Missing values and resets mean unknown activity."""
    changes = {}
    for field in HID:
        data = [row.get(field) for row in rows]
        if not all(type(n) is int and n >= 0 for n in data) or any(b < a for a, b in zip(data, data[1:])):
            return None
        changes[field] = data[-1] - data[0]
    return changes


def compare(rows, events):
    clocks = [row['unix_ms']/1000 for row in rows]
    if any(b <= a for a, b in zip(clocks, clocks[1:])):
        raise ValueError('Expected one time-ordered game report')
    events = sorted(((t, k) for t, k in events if clocks[0]-1 < t <= clocks[-1]), key=lambda event: event[0])
    edges = [t for t, k in events if k != 'repeat']
    driver = [row.get('key_events') for row in rows]
    if not all(type(n) is int and n >= 0 for n in driver):
        raise ValueError('Use the original local Mouse report. Save Logs removes the per-second keyboard counters.')
    total = sum(driver)
    result = {'reports': len(rows), 'appkit_events': total, 'windowserver': dict(Counter(k for _, k in events)),
              'windowserver_excluding_repeats': len(edges), 'gaps': []}
    if not events:
        result['comparison'] = 'No matching Mac events available'
        return result
    # Equal totals alone cannot show that events lined up in time.
    differences = []
    if len(edges) == total and total > 0:
        current = 0
        for n, t in zip(driver, clocks):
            current += n
            differences.append(current - bisect_right(edges, t))
        result['cumulative_count_agreements'] = differences.count(0)
        result['max_count_difference'] = max(map(abs, differences))
    else:
        result['comparison'] = 'Partial system history or different totals. Balance at gap unknown.'
    counts = Counter()
    for (before, kind), (after, next_kind) in zip(events, events[1:]):
        counts[kind] += 1
        if after - before < 3:
            continue
        # A report at t counts the interval ending at t. Exclude both partial seconds.
        start, stop = bisect_left(clocks, before), bisect_left(clocks, after)
        inside = rows[start+1:stop]
        intact = stop < len(rows) and all(0.9 <= b-a <= 1.1 for a, b in zip(clocks[start:stop], clocks[start+1:stop+1]))
        window = {'from': datetime.fromtimestamp(before).astimezone().isoformat(),
                  'until': datetime.fromtimestamp(after).astimezone().isoformat(),
                  'duration_s': round(after-before, 6), 'last': kind, 'next': next_kind,
                  'complete_reports': len(inside), 'continuous': intact}
        if differences and start < stop and differences[start] == 0 and max(map(abs, differences[:start+1])) <= 1:
            window['cumulative_before'] = dict(counts)
        if intact and inside:
            sources = {row.get('key_source') for row in rows[start:stop+1]}
            source = sources.pop() if len(sources) == 1 else None
            window.update(appkit_events=sum(row['key_events'] for row in inside),
                          key_source=source if source in ('hid', 'appkit') else 'unknown or changed',
                          hid_changes=hid_changes(rows[start:stop]),
                          raw_moves=sum(row['raw_moves'] for row in inside),
                          delivered=sum(row['moves_delivered'] for row in inside),
                          mouse_every_report=all(row['raw_moves'] > 0 and row['moves_delivered'] > 0 for row in inside),
                          active_aim=all(row['app_active'] and row['hidden'] and row['clipping'] and
                                         row['mode'] == 'raw' and not row['resigns'] and not row['activations'] and
                                         not row['mouselook_enters'] and not row['mouselook_exits']
                                         for row in inside))
        result['gaps'].append(window)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('report', type=Path)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument('--system', type=Path)
    source.add_argument('--mac', action='store_true')
    parser.add_argument('--hotkeys', type=Path, help='optional local Siri #HotKey extract, all apps including repeats')
    args = parser.parse_args()
    with args.report.open() as stream:
        rows = [json.loads(line) for line in stream if line.strip()]
    if not rows or not all(r.get('exe') == 'Overwatch.exe' and type(r.get('pid')) is int and
                           r['pid'] == rows[0]['pid'] for r in rows):
        parser.error('Expected one Overwatch.exe report')
    pid = rows[0]['pid']
    if args.mac:
        with subprocess.Popen(mac_command(rows), text=True, stdout=subprocess.PIPE) as process:
            events = list(system_events(process.stdout, pid))
        if process.returncode:
            parser.error('Could not read the Mac event history')
    else:
        with args.system.open(errors='replace') as stream:
            events = list(system_events(stream, pid))
    result = compare(rows, events)
    if args.hotkeys:
        with args.hotkeys.open(errors='replace') as stream:
            result['all_apps_including_repeats'] = hotkey_counts(rows, stream)
    print(json.dumps(result, indent=2))


if __name__ == '__main__':
    main()

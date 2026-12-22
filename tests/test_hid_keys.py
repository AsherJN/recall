"""The Mac driver's key matching and game-shortcut reclaim, compiled from source patches.

With Faster key response and Input Monitoring the driver reads keys from IOHIDManager
(WINEMAC_KEY_SOURCE=hid) and drops AppKit's copy of each. The rule that pairs the two copies is
plain C between two markers in patches/wine-winemac-activation.patch, and so is the code that
switches a macOS shortcut back on when the Wine process that switched it off is gone. Both are
compiled here with a small harness: no engine, no keyboard and no WindowServer call.

Exercise the original regression cases, then the cases where either queue runs late or
leaves an event to AppKit. Both engines' patches now carry the corrected rule (fex-20261215.1,
phase2-20261215.1); the rule as the engines shipped before (fex-20261214.1, phase2-20261213.2)
is kept in tests/keyboard/matching-before.c.in as the control, and must still show each fault.
"""
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
PATCH = ROOT / 'patches/wine-winemac-activation.patch'
PREVIEW = (PATCH, ROOT / 'patches/wine12-recall.patch')
BEFORE = ROOT / 'tests/keyboard/matching-before.c.in'
WINDOW = 'dlls/winemac.drv/cocoa_window.m'

MATCHING = r'''
#include <objc/objc.h>
#include <os/lock.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

static void *hid_key_manager = (void *)1;
static os_unfair_lock hid_key_lock = OS_UNFAIR_LOCK_INIT;
static unsigned long long hid_key_hid_ns[128][2], hid_key_appkit_ns[128][2], hid_key_posted_ns[128][2];
static const unsigned long long hid_key_match_ns = 50000000ULL;
static unsigned long long hid_key_appkit_dropped, hid_key_hid_dropped, hid_key_stale_dropped;
#ifdef EVENT_TIME
static unsigned long long hid_key_refused;
#endif

%s

#define MS(x) ((unsigned long long)((x) * 1000000.0) + 1000000000000ULL)
#define KEY 13
static int presses, releases, held, failures, nonalternating;

static void reset(void)
{
    memset(hid_key_hid_ns, 0, sizeof(hid_key_hid_ns));
    memset(hid_key_appkit_ns, 0, sizeof(hid_key_appkit_ns));
    memset(hid_key_posted_ns, 0, sizeof(hid_key_posted_ns));
#ifdef EVENT_TIME
    hid_key_appkit_seen_ns = 0;
    memset(hid_key_deferred_ns, 0, sizeof(hid_key_deferred_ns));
#endif
    presses = releases = held = nonalternating = 0;
}
static void deliver(BOOL pressed)
{
    if (held == pressed) nonalternating++;
    if (pressed) presses++; else releases++;
    held = pressed;
}
/* The HID queue sees a key 0.05 ms after the keyboard sent it, or LATE ms after. */
static void hid(BOOL pressed, double sent_ms, double late_ms)
{
    uint64_t now = MS(sent_ms + late_ms);
#ifdef EVENT_TIME
    uint64_t ticks = MS(sent_ms) * 3 / 125;  /* 24 MHz */
    now = hid_key_stamp_ns(ticks, now, 24000000);
#endif
    os_unfair_lock_lock(&hid_key_lock);
    if (hid_key_hid_copy(KEY, pressed, now)) deliver(pressed);
    os_unfair_lock_unlock(&hid_key_lock);
}
static void appkit(BOOL pressed, double sent_ms)
{
    if (hid_key_appkit_copy(KEY, pressed, MS(sent_ms))) deliver(pressed);
}
static void expect(const char *name, int want_presses, int want_releases, int want_held)
{
    BOOL ok = presses == want_presses && releases == want_releases && held == want_held;
    printf("%%s %%s: %%d presses, %%d releases, %%s\n", ok ? "ok" : "FAIL", name, presses, releases,
           held ? "held" : "released");
    if (!ok) failures++;
}

int main(void)
{
    reset(); hid(YES, 100, 0.05); appkit(YES, 100); hid(NO, 180, 0.05); appkit(NO, 180);
    expect("a key, both copies on time", 1, 1, 0);

    reset(); hid(YES, 100, 0.05); hid(NO, 200, 0.05); appkit(YES, 100); appkit(NO, 200);
    expect("a tap whose AppKit copies arrive after a stall", 1, 1, 0);

    reset(); hid(YES, 100, 0.05); hid(NO, 160, 0.05); hid(YES, 220, 0.05); hid(NO, 280, 0.05);
    appkit(YES, 100); appkit(NO, 160); appkit(YES, 220); appkit(NO, 280);
    expect("a double tap, AppKit copies after a stall", 2, 2, 0);

    reset(); hid(YES, 100, 0.05); hid(NO, 160, 0.05); hid(YES, 220, 0.05);
    appkit(YES, 100); appkit(NO, 160); appkit(YES, 220);
    expect("a tap, then held, AppKit copies after a stall", 2, 1, 1);

    reset(); appkit(YES, 100); appkit(NO, 160); appkit(YES, 220); appkit(NO, 280);
    expect("AppKit only (Command held, an F-key), after a stall", 2, 2, 0);

    reset(); appkit(YES, 100); hid(YES, 100, 8); hid(NO, 200, 0.05); appkit(NO, 200);
    expect("AppKit's copy first", 1, 1, 0);

    reset(); hid(YES, 100, 0.05); appkit(YES, 100); appkit(NO, 200);
    expect("release left to AppKit (Command went down meanwhile)", 1, 1, 0);

    reset(); hid(YES, 100, 70); hid(NO, 200, 0.05); appkit(YES, 100); appkit(NO, 200);
    expect("HID queue late, then AppKit's press after the release", 1, 1, 0);

    reset(); hid(YES, 100, 0.05); appkit(YES, 100); hid(NO, 5000, 0.05); appkit(NO, 5000);
    hid(YES, 5100, 0.05); hid(NO, 5160, 0.05); appkit(YES, 5100); appkit(NO, 5160);
    expect("held five seconds, then a tap", 2, 2, 0);

    reset();
    if (!hid_key_appkit_copy(KEY, YES, 0)) { printf("FAIL an event with no time is delivered\n"); failures++; }
    else printf("ok an event with no time is delivered\n");
    /* MORE_CASES */
    return failures != 0;
}
'''

RECLAIM = r'''
#include <dirent.h>
#include <errno.h>
#include <signal.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/wait.h>
#include <unistd.h>

static int enabled[512];
static int stub(int id, bool on) { if (on) enabled[id]++; return 0; }
static int (*gs_set_enabled)(int, bool) = stub;

%s

static void record(const char *dir, const char *name, const char *ids)
{
    char path[1024];
    FILE *f;
    snprintf(path, sizeof(path), "%%s/%%s", dir, name);
    f = fopen(path, "w");
    fputs(ids, f);
    fclose(f);
}
static int exists(const char *dir, const char *name)
{
    char path[1024];
    snprintf(path, sizeof(path), "%%s/%%s", dir, name);
    return access(path, F_OK) == 0;
}

int main(int argc, char **argv)
{
    char dead[32], own[32], parent[32];
    pid_t child = fork();
    int status, ok;

    if (!child) _exit(0);
    waitpid(child, &status, 0);
    snprintf(dead, sizeof(dead), "%%d", (int)child);
    snprintf(own, sizeof(own), "%%d", (int)getpid());
    snprintf(parent, sizeof(parent), "%%d", (int)getppid());
    record(argv[1], dead, "60\n61\n9999\n");
    record(argv[1], own, "79\n");
    record(argv[1], parent, "81\n");
    record(argv[1], "notes.txt", "82\n");
    setenv("WINEMAC_GAME_SHORTCUTS_RECORD", argv[1], 1);
    gs_reclaim();
    ok = enabled[60] == 1 && enabled[61] == 1 && !enabled[79] && !enabled[81] && !enabled[82] &&
         !exists(argv[1], dead) && exists(argv[1], own) && exists(argv[1], parent) && exists(argv[1], "notes.txt");
    printf("%%s a gone process's shortcuts are switched back on; a running one's are left\n", ok ? "ok" : "FAIL");
    unsetenv("WINEMAC_GAME_SHORTCUTS_RECORD");
    gs_reclaim();
    return !ok;
}
'''


def marked(name, patch=PATCH):
    """The patch's added lines between the two markers named NAME."""
    lines, inside = [], False
    for line in patch.read_text().splitlines():
        if not line.startswith('+') or line.startswith('+++'):
            if inside:
                raise AssertionError(f'{name}: the marked lines are not one block of added lines')
            continue
        if f'{name}: begin' in line:
            inside = True
        elif inside and f'{name}: end' in line:
            return '\n'.join(lines)
        elif inside:
            lines.append(line[1:])
    raise AssertionError(f'{patch.name} has no "{name}" markers')


def integrated_matching(patch):
    """The corrected rule as the engine's own patch carries it, with what must hold around it."""
    marker = f'diff --git a/{WINDOW} b/{WINDOW}\n'
    section = patch.read_text().split(marker, 1)[1].split('\ndiff --git ', 1)[0]
    added = ''.join(line[1:] for line in section.splitlines(keepends=True)
                    if line.startswith('+') and not line.startswith('+++'))
    # Each piece of the fix is there, and once: the device's own event time for the direct
    # copy, and one step that decides, queues and records a key for either route.
    for piece in ('hid_key_stamp_ns(IOHIDValueGetTimeStamp(value), now, hid_key_tick_rate)',
                  'deliver = hid_key_hid_copy(keyCode, pressed, stamp)', 'now / 1e9, stamp, YES, NO)',
                  'static os_unfair_lock hid_key_post_lock = OS_UNFAIR_LOCK_INIT;', 'static BOOL hid_key_post('):
        if added.count(piece) != 1:
            raise AssertionError(f'{patch.name}: expected once: {piece}')
    callback = added.split('static void hid_key_value(', 1)[1].split('static void hid_key_update_window(', 1)[0]
    if 'fprintf' in callback:
        raise AssertionError('The direct keyboard callback must not log individual keys')
    return marked('hid-key matching', patch)


class HidKeysTest(unittest.TestCase):
    def build_and_run(self, source, *arguments, expect_failure=False):
        with tempfile.TemporaryDirectory() as scratch:
            scratch = Path(scratch)
            (scratch / 'harness.c').write_text(source)
            subprocess.run(['/usr/bin/clang', '-O2', '-Wall', '-Werror', '-o', scratch / 'harness', scratch / 'harness.c'],
                           check=True)
            records = scratch / 'records'
            records.mkdir()
            result = subprocess.run([scratch / 'harness', *[str(records) if a is None else a for a in arguments]],
                                    capture_output=True, text=True)
        self.assertEqual(result.returncode, int(expect_failure), result.stdout + result.stderr)
        if not expect_failure:
            self.assertNotIn('FAIL', result.stdout)
        return result.stdout

    def test_two_copies_of_a_key_never_leave_it_held_or_doubled(self):
        # The cases 1.7 was built on: the rule as it shipped passes them, and so does the corrected one.
        self.assertEqual(self.build_and_run(MATCHING % BEFORE.read_text()).count('ok '), 10)
        for patch in PREVIEW:
            with self.subTest(patch=patch.name):
                output = self.build_and_run('#define EVENT_TIME\n' + MATCHING % integrated_matching(patch))
                self.assertEqual(output.count('ok '), 10, output)

    def test_direct_keys_when_either_queue_runs_late(self):
        cases = (ROOT / 'tests/keyboard/order.c.in').read_text()
        # The control: the rule both engines shipped with before the fix still shows each fault.
        before = self.build_and_run((MATCHING % BEFORE.read_text()).replace('/* MORE_CASES */', cases), expect_failure=True)
        self.assertIn('FAIL delayed 40 ms tap: 2 presses, 1 releases, held', before)
        self.assertIn('112944 orders, 51759 bad sequences, 5886 wrong end states', before)
        self.assertIn('12187296 handoffs, 6400050 bad sequences, 952689 wrong end states', before)
        # The rule each engine's patch carries now shows none.
        for patch in PREVIEW:
            with self.subTest(patch=patch.name):
                self.assertNotEqual(integrated_matching(patch).strip(), BEFORE.read_text().strip())
                source = '#define EVENT_TIME\n' + (MATCHING % integrated_matching(patch))
                output = self.build_and_run(source.replace('/* MORE_CASES */', cases))
                self.assertIn('112944 orders, 0 bad sequences, 0 wrong end states', output)
                self.assertIn('12187296 handoffs, 0 bad sequences, 0 wrong end states', output)

    def test_shortcuts_of_a_gone_process_are_switched_back_on(self):
        self.build_and_run(RECLAIM % marked('game-shortcut reclaim'), None)


if __name__ == '__main__':
    unittest.main()

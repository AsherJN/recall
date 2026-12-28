"""How the FEX engine's Mac driver hands raw mouse input to Wine (REC-186), compiled from its patch.

Raw input arrives on a queue of its own and goes to Wine from the Cocoa main thread. Until 2.2 every
report queued a call of its own: a main thread a second behind had a thousand of them to make, and the
keys AppKit carries waited behind them. Now one delivery at a time is under way and what arrives
meanwhile joins it, while a button change still lands exactly where the mouse was when it happened.

The real functions are taken out of patches/wine12-recall.patch and run against a main thread that this
test stops and starts: no engine, no mouse and no window.
"""
from pathlib import Path
import re
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
PATCH = ROOT / 'patches/wine12-recall.patch'
FILE = 'dlls/winemac.drv/cocoa_app.m'
FUNCTIONS = ('static void raw_flush(void)', 'static void raw_button(int button, BOOL pressed, BOOL hid)',
             'static BOOL hid_confirmed(void)')


def patched(patch, name):
    """The lines of NAME that PATCH shows, as they are after it."""
    section = re.search(r'(?ms)^diff --git a/%s b/.*?(?=^diff --git |\Z)' % re.escape(name), patch.read_text())
    if not section:
        raise AssertionError(f'{patch.name} does not change {name}')
    body = section.group(0).split('\n@@', 1)[1]
    return '\n'.join(line[1:] for line in body.splitlines() if line.startswith(('+', ' ')))


def function(source, signature):
    start = source.index(signature + '\n{')
    return source[start:source.index('\n}\n', start) + 3]


def delivery(source):
    """The state and the deliveries on the main thread: everything between these two comments."""
    start = source.index('/* Motion on its way to the Cocoa main thread')
    return source[start:source.index('/* Cocoa-thread input statistics', start)]


HARNESS = r'''
#import <Foundation/Foundation.h>
#include <os/lock.h>
#include <pthread.h>
#include <stdio.h>
#include <stdlib.h>
#include <Block.h>

typedef void *HWND;
typedef unsigned int UINT, DWORD;
typedef struct WineWindow WineWindow;
enum { INPUT_REAL_TIME = 1, INPUT_RAW_BUTTONS = 16, RAW_BUTTONS = 5 };
enum { MOUSEEVENTF_LEFTDOWN = 2, MOUSEEVENTF_LEFTUP = 4, MOUSEEVENTF_RIGHTDOWN = 8, MOUSEEVENTF_RIGHTUP = 16,
       MOUSEEVENTF_MIDDLEDOWN = 32, MOUSEEVENTF_MIDDLEUP = 64, MOUSEEVENTF_XDOWN = 128, MOUSEEVENTF_XUP = 256,
       MOUSEEVENTF_MOVE_NOCOALESCE = 0x2001 };
enum { BUTTON_OBSERVED, BUTTON_RAW };
#define MACDRV_STAT_ADD(field, value) do { (void)(value); } while (0)
#define MACDRV_STAT_MAX(field, value) do { (void)(value); } while (0)
#define MS 1000000ULL

/* What the driver keeps elsewhere. */
static unsigned long long clock_ns = 1000 * MS;
static unsigned long long raw_clock(void) { return __atomic_load_n(&clock_ns, __ATOMIC_RELAXED); }
static unsigned long long macdrv_stat_clock(void) { return 0; }
static int macdrv_input_stats_on;
static int input_flags(void) { return INPUT_REAL_TIME | INPUT_RAW_BUTTONS; }
static os_unfair_lock mouselook_lock = OS_UNFAIR_LOCK_INIT;
static WineWindow *raw_window = (WineWindow *)16;
static int raw_on = 1;
static HWND macdrv_get_window_hwnd(WineWindow *window) { return window; }
static void mouselook_move_position(int x, int y) {}
static double raw_pending_x, raw_pending_y;
static unsigned long long raw_pending_first, raw_last_post;
static BOOL raw_flush_armed;
static struct { unsigned long long posted; long long posted_x, posted_y; } raw_stats;
struct button_change { int matched; };
static struct { unsigned long long raw_duplicates, raw_posted; } button_stats;
static struct button_change *button_copy(unsigned long long now, int button, BOOL pressed, BOOL appkit, BOOL hid) { return NULL; }
static BOOL button_repeat(unsigned long long now, int button, BOOL pressed) { return NO; }
static void button_remember(unsigned long long now, int button, BOOL pressed, int how, BOOL hid) {}
static unsigned long long macos_mouse_last, hid_unconfirmed_since;
static const unsigned long long hid_confirm_window = 50 * MS, hid_hold_limit = 500 * MS;
static struct { unsigned long long behind; } hid_stats;
@interface WineApplicationController : NSObject
+ (instancetype) sharedController;
- (unsigned long) ticksForEventTime:(double)seconds;
@end
@implementation WineApplicationController
+ (instancetype) sharedController { static WineApplicationController *one; if (!one) one = [self new]; return one; }
- (unsigned long) ticksForEventTime:(double)seconds { return seconds * 1000; }
@end

/* The main thread's queue, which runs only when the test says so. */
static os_unfair_lock queue_lock = OS_UNFAIR_LOCK_INIT;
static dispatch_block_t *queued;
static long queue_first, queue_last, queue_room;
static void queue_block(dispatch_block_t block)
{
    os_unfair_lock_lock(&queue_lock);
    if (queue_last == queue_room) queued = realloc(queued, (queue_room = queue_room ? queue_room * 2 : 1024) * sizeof(*queued));
    queued[queue_last++] = Block_copy(block);
    os_unfair_lock_unlock(&queue_lock);
}
static long waiting(void) { return queue_last - queue_first; }
static BOOL run_one(void)
{
    dispatch_block_t block = NULL;
    os_unfair_lock_lock(&queue_lock);
    if (queue_first < queue_last) block = queued[queue_first++];
    if (queue_first == queue_last) queue_first = queue_last = 0;
    os_unfair_lock_unlock(&queue_lock);
    if (!block) return NO;
    block();
    Block_release(block);
    return YES;
}
static void run_all(void) { while (run_one()); }
#define dispatch_async(queue, ...) queue_block(__VA_ARGS__)

/* What Wine is given. */
enum { TAKEN = 1 << 20 };
static struct { UINT flags; int x, y; long long at_x, at_y; } taken[TAKEN];
static long taken_count;
static long long at_x, at_y;
static void macdrv_send_mouse_input(HWND hwnd, UINT flags, int x, int y, DWORD data, unsigned long time_ms, void *extra)
{
    if (flags == MOUSEEVENTF_MOVE_NOCOALESCE) { at_x += x; at_y += y; }
    if (taken_count < TAKEN)
    {
        taken[taken_count].flags = flags; taken[taken_count].x = x; taken[taken_count].y = y;
        taken[taken_count].at_x = at_x; taken[taken_count].at_y = at_y;
    }
    taken_count++;
}

%s

static int failures;
static void expect(const char *name, BOOL ok)
{
    printf("%%s %%s\n", ok ? "ok" : "FAIL", name);
    if (!ok) failures++;
}
static void reset(void)
{
    run_all();
    taken_count = 0;
    at_x = at_y = 0;
    raw_pending_x = raw_pending_y = 0;
    raw_hop_merged = 0;
    raw_hop_since = hid_unconfirmed_since = 0;
    memset(&hid_stats, 0, sizeof(hid_stats));
}
static void report(double x, double y) { raw_pending_x += x; raw_pending_y += y; raw_flush(); }

/* Milliseconds a mouse that keeps moving counts while the main thread stands still, with a click every CLICKS ms. */
static int counted_while_stuck(int clicks)
{
    int ms, counted = 0;
    BOOL down = NO;

    reset();
    macos_mouse_last = raw_clock();
    for (ms = 1; ms <= 1200; ms++)
    {
        clock_ns += MS;
        if (!hid_confirmed()) break;
        report(1, 0);
        counted = ms;
        if (clicks && ms %% clicks == 0) raw_button(0, down = !down, YES);
    }
    return counted;
}

static void *drain_elsewhere(void *context) { run_all(); return NULL; }
static int feeding;
static void *feed(void *context)
{
    long i;
    for (i = 0; i < 200000; i++)
    {
        report(1, -2);
        if (i %% 97 == 0) raw_button(i %% 5, YES, YES);
        if (i %% 97 == 40) raw_button(i %% 5, NO, YES);
    }
    __atomic_store_n(&feeding, 0, __ATOMIC_RELEASE);
    return NULL;
}

int main(void)
{
    static struct { UINT flags; long long x, y; } wanted[TAKEN];
    pthread_t thread;
    long i, buttons, most;
    long long x, y;
    BOOL right;

    for (i = 0; i < 1000; i++) { report(3, -1); run_all(); }
    expect("a main thread that keeps up gets every report by itself",
           taken_count == 1000 && at_x == 3000 && at_y == -1000 && !raw_hop_merged);

    reset();
    for (i = 0; i < 1000; i++) report(3, -1);
    expect("a thousand reports it is behind on wait as one delivery", waiting() == 1);
    run_all();
    expect("and all of their motion is in it", taken_count == 1 && at_x == 3000 && at_y == -1000 && raw_hop_merged == 999);
    run_all();
    report(1, 1); run_all();
    expect("the next report goes by itself again", taken_count == 2 && taken[1].x == 1 && taken[1].y == 1);

    reset();
    for (i = 0; i < 5; i++) report(1.5, 0);
    raw_button(0, YES, YES);
    for (i = 0; i < 4; i++) report(0, 2);
    raw_button(0, NO, YES);
    report(-1, -1);
    run_all();
    expect("a click made while it is behind lands between the motion around it",
           taken_count == 5 && taken[0].x == 7 && taken[1].flags == MOUSEEVENTF_LEFTDOWN && taken[2].y == 8 &&
           taken[3].flags == MOUSEEVENTF_LEFTUP && taken[4].x == 0 && taken[4].y == -1 && at_x == 7 && raw_pending_x == -0.5);

    /* Any order of reports, button changes and turns of the main thread. */
    reset();
    srandom(186);
    x = y = 0; buttons = most = 0;
    for (i = 0; i < 400000; i++)
    {
        long what = random() %% 100;
        if (what < 60) { int dx = random() %% 41 - 20, dy = random() %% 41 - 20; x += dx; y += dy; report(dx, dy); }
        else if (what < 64)
        {
            BOOL down = random() & 1;
            wanted[buttons].flags = down ? MOUSEEVENTF_RIGHTDOWN : MOUSEEVENTF_RIGHTUP;
            wanted[buttons].x = x; wanted[buttons++].y = y;
            raw_button(1, down, YES);
        }
        else if (what < 70) run_all();
        else run_one();
        if (waiting() > most) most = waiting();
    }
    run_all();
    right = taken_count < TAKEN;
    for (i = 0, most = 0; i < taken_count && right; i++)
        if (taken[i].flags != MOUSEEVENTF_MOVE_NOCOALESCE)
        {
            right = taken[i].flags == wanted[most].flags && taken[i].at_x == wanted[most].x && taken[i].at_y == wanted[most].y;
            most++;
        }
    expect("in any order every button change lands exactly where the mouse was", right && most == buttons);
    expect("and no motion is lost or doubled", at_x == x && at_y == y);

    /* With the mouse and the main thread on threads of their own. */
    reset();
    feeding = 1;
    pthread_create(&thread, NULL, feed, NULL);
    while (__atomic_load_n(&feeding, __ATOMIC_ACQUIRE)) run_one();
    pthread_join(thread, NULL);
    run_all();
    expect("the same holds while both run at once", at_x == 200000 && at_y == -400000);

    /* Wine has ended the Cocoa main thread: what is left runs on a thread Wine does not know. */
    reset();
    report(5, 5); raw_button(0, YES, YES); report(5, 5);
    pthread_create(&thread, NULL, drain_elsewhere, NULL);
    pthread_join(thread, NULL);
    expect("nothing reaches Wine from another thread as the game ends", taken_count == 0 && !waiting());

    i = counted_while_stuck(0);
    printf("motion counts for %%ld ms of a main thread that stands still\n", i);
    expect("motion goes on counting while the main thread stands still", i >= 500 && i < 600);
    i = counted_while_stuck(30);
    printf("with a click every 30 ms it counts for %%ld ms\n", i);
    expect("clicks do not cut that short", i >= 500 && i < 600);
    run_all();
    expect("nothing waits once it has caught up", !raw_hop_since);
    /* macOS gives this process no mouse input, and the main thread is fine: another program has the mouse. */
    hid_unconfirmed_since = 0;
    for (i = 0; i < 200; i++) { clock_ns += MS; if (!hid_confirmed()) break; report(1, 0); run_all(); }
    expect("a mouse that macOS gives to another program stops counting after 50 ms, as before", i >= 49 && i <= 51);
    return failures != 0;
}
'''


class RawDelivery(unittest.TestCase):
    def harness(self, *flags):
        source = patched(PATCH, FILE)
        code = delivery(source) + '\n' + '\n'.join(function(source, name) for name in FUNCTIONS)
        with tempfile.TemporaryDirectory(prefix='ow2-delivery-') as scratch:
            scratch = Path(scratch)
            (scratch / 'harness.m').write_text(HARNESS % code)
            subprocess.run(['/usr/bin/clang', '-O2', '-Wall', '-Werror', '-Wno-unused-variable', *flags, '-framework', 'Foundation',
                            '-o', scratch / 'harness', scratch / 'harness.m'], check=True)
            return subprocess.run([scratch / 'harness'], capture_output=True, text=True)

    def test_raw_input_reaches_wine_whole_and_in_order(self):
        result = self.harness()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertNotIn('FAIL', result.stdout)
        self.assertEqual(result.stdout.count('ok '), 13, result.stdout)


if __name__ == '__main__':
    unittest.main()

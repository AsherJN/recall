/* Offline only. Exercise the Windows half of the Mac driver's keyboard path.
 * No SendInput, physical devices, visible windows or Mac driver. Test values
 * are synthetic. Only counts and the pass/fail result leave this process. */
#include <windows.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

/* Private Wine ABI in include/ntuser.h of these two Preview engines. */
typedef ULONG_PTR (WINAPI *call_hwnd_param)(HWND, ULONG_PTR, DWORD);
typedef ULONG_PTR (WINAPI *call_one_param)(ULONG_PTR, DWORD);
enum { SEND_HARDWARE_INPUT = 26, SET_KEYBOARD_AUTO_REPEAT = 11, GAP_MS = 14460 };
struct hardware_params { UINT flags; const INPUT *input; LPARAM extra; };
static call_hwnd_param wine_input;
static HWND target;
static LONG stopping;
static unsigned sent_moves, failures, sent_up, sent_down, moves, checks;
static const struct { WORD vk, scan; } keys[] = {{'A', 0x1e}, {'D', 0x20}, {'W', 0x11}, {'S', 0x1f}};
struct stream { unsigned presses, releases, repeats, mask, unmatched; };
static struct stream raw, messages;
static unsigned expected, unmatched;

static BOOL hardware(const INPUT *input)
{
    struct hardware_params p = {0, input, 0};
    return !wine_input(target, (ULONG_PTR)&p, SEND_HARDWARE_INPUT);
}

/* The FEX mouse can bypass the window's key queue. Inject relative
 * motion concurrently on another thread, paced at 1,500 reports/s. */
static DWORD WINAPI motion(void *unused)
{
    INPUT m = {0};
    ULONGLONG start = GetTickCount64();
    (void)unused;
    m.type = INPUT_MOUSE;
    m.mi.dwFlags = MOUSEEVENTF_MOVE | MOUSEEVENTF_MOVE_NOCOALESCE;
    while (!InterlockedCompareExchange(&stopping, 0, 0))
    {
        ULONGLONG due = (GetTickCount64() - start) * 3 / 2;
        while (sent_moves < due)
        {
            m.mi.dx = (sent_moves & 1) ? -3 : 3;
            if (!hardware(&m)) return 1;
            sent_moves++;
        }
        Sleep(1);
    }
    return 0;
}

static void account(struct stream *s, UINT vk, BOOL up)
{
    for (unsigned i = 0; i < ARRAYSIZE(keys); i++)
    {
        if (keys[i].vk != vk) continue;
        unsigned bit = 1u << i;
        if (up)
        {
            if (!(s->mask & bit)) s->unmatched++;
            s->releases++;
            s->mask &= ~bit;
        }
        else if (s->mask & bit) s->repeats++;
        else { s->presses++; s->mask |= bit; }
        return;
    }
    failures++;
}

static void pump(void)
{
    MSG msg;
    while (PeekMessageW(&msg, NULL, 0, 0, PM_REMOVE))
    {
        if (msg.message == WM_INPUT)
        {
            RAWINPUT r;
            UINT n = 0;
            if (GetRawInputData((HRAWINPUT)msg.lParam, RID_INPUT, NULL, &n, sizeof(r.header)) ||
                n > sizeof(r) || n < sizeof(r.header) ||
                GetRawInputData((HRAWINPUT)msg.lParam, RID_INPUT, &r, &n, sizeof(r.header)) != n)
                failures++;
            else if (r.header.dwType == RIM_TYPEKEYBOARD)
                account(&raw, r.data.keyboard.VKey, r.data.keyboard.Flags & RI_KEY_BREAK);
            else if (r.header.dwType == RIM_TYPEMOUSE) moves++;
        }
        if (msg.message == WM_KEYDOWN || msg.message == WM_KEYUP)
            account(&messages, msg.wParam, msg.message == WM_KEYUP);
        DispatchMessageW(&msg);
    }
}

static BOOL state_matches(unsigned want)
{
    unsigned async = 0, sync = 0;
    pump();
    for (unsigned i = 0; i < ARRAYSIZE(keys); i++)
    {
        if (GetAsyncKeyState(keys[i].vk) < 0) async |= 1u << i;
        if (GetKeyState(keys[i].vk) < 0) sync |= 1u << i;
    }
    checks++;
    return raw.mask == want && messages.mask == want && async == want && sync == want;
}

static void key(unsigned i, BOOL up)
{
    INPUT k = {0};
    k.type = INPUT_KEYBOARD;
    k.ki.wVk = keys[i].vk;
    k.ki.wScan = keys[i].scan;
    k.ki.dwFlags = up ? KEYEVENTF_KEYUP : 0;
    k.ki.time = GetTickCount();
    if (!hardware(&k)) failures++;
    if (up) { sent_up++; expected &= ~(1u << i); }
    else if (!(expected & (1u << i))) { sent_down++; expected |= 1u << i; }
    if (!state_matches(expected)) failures++;
}

static void interval(unsigned ms, BOOL appkit_repeats)
{
    ULONGLONG start = GetTickCount64(), next = 500;
    do
    {
        Sleep(8);
        if (appkit_repeats && GetTickCount64() - start >= next)
        {
            key(0, FALSE);
            next += 40;
        }
        if (!state_matches(expected)) failures++;
    } while (GetTickCount64() - start < ms);
}

/* Synthetic overlapping presses. Preserve only aggregate counts, never
 * actual key choices or timing from anyone's session. */
static void pairs(unsigned count)
{
    for (unsigned i = 0; i < count; i++)
    {
        key(i % 4, FALSE);
        if (i) key((i - 1) % 4, TRUE);
        interval(10, FALSE);
    }
    key((count - 1) % 4, TRUE);
}

int main(int argc, char **argv)
{
    if (argc < 5 || (argc-2)%3 || (strcmp(argv[1], "fex") && strcmp(argv[1], "rosetta")) ||
        !getenv("RECALL_SCRATCH_INPUT_TEST") || GetModuleHandleA("winemac.drv")) return 2;
    BOOL fex = !strcmp(argv[1], "fex");
    HMODULE win32u = GetModuleHandleA("win32u.dll");
    wine_input = (call_hwnd_param)GetProcAddress(win32u, "NtUserCallHwndParam");
    target = CreateWindowExW(0, L"STATIC", L"", 0, 0, 0, 1, 1, HWND_MESSAGE, NULL, NULL, NULL);
    if (!wine_input || !target || GetModuleHandleA("winemac.drv")) return 3;
    /* Overwatch's mouse registration and its per-event size query.
     * Register the keyboard as well so the test checks both Windows input APIs. */
    RAWINPUTDEVICE dev[] = {{1, 2, RIDEV_NOLEGACY, NULL}, {1, 6, RIDEV_INPUTSINK, target}};
    if (!RegisterRawInputDevices(dev, ARRAYSIZE(dev), sizeof(*dev))) return 4;
    SetFocus(target);
    if (GetFocus() != target) return 5;
    if (fex)
    {
        call_one_param call = (call_one_param)GetProcAddress(win32u, "NtUserCallOneParam");
        if (!call) return 6;
        call(TRUE, SET_KEYBOARD_AUTO_REPEAT);  /* returns the previous setting */
    }
    HANDLE mouse = CreateThread(NULL, 0, motion, NULL, 0, NULL);
    if (!mouse) return 7;
    pairs(82);
    unsigned before = moves;
    interval(GAP_MS, FALSE);  /* balanced edges, no keys during motion */
    unsigned quiet_moves = moves - before;
    pairs(109);
    key(0, FALSE);
    interval(GAP_MS, !fex);   /* a real hold must survive the same gap */
    key(0, TRUE);
    interval(500, FALSE);     /* catch repeats reasserting after release */
    /* Replay the single-key streams produced by tests/keyboard/route.py.
     * Each original should leave all four observations stuck (or clear
     * too early for the handoff). Then verify the corrected state. */
    unsigned reproduced = 0, corrected = 0, cases = (argc - 2) / 3;
    for (unsigned i = 0; i < cases; i++)
    {
        const char *name = argv[2 + 3*i];
        BOOL should_hold = !strcmp(name, "handoff");
        for (int fixed = 0; fixed < 2; fixed++)
        {
            const char *directions = argv[3 + 3*i + fixed];
            if (!*directions || expected) return 9;
            for (const char *p = directions; *p; p++)
            {
                if (*p != '+' && *p != '-') return 10;
                if (*p == '-' && !expected)
                {
                    /* Only the old cross-queue race starts with a release. */
                    if (fixed || p != directions || strcmp(name, "race")) failures++;
                    unmatched++;
                }
                key(1, *p == '-');
                interval(15, FALSE);
            }
            interval(500, FALSE);
            unsigned intended = should_hold ? 1u << 1 : 0;
            if (fixed) corrected += state_matches(intended);
            else reproduced += state_matches(intended ^ (1u << 1));
            if (expected) key(1, TRUE);
        }
    }
    interval(500, FALSE);
    InterlockedExchange(&stopping, 1);
    DWORD status;
    if (WaitForSingleObject(mouse, 5000) || !GetExitCodeThread(mouse, &status) || status) return 8;
    CloseHandle(mouse);
    if (!state_matches(0) || reproduced != cases || corrected != cases || sent_up != sent_down + unmatched ||
        raw.unmatched != unmatched || messages.unmatched != unmatched ||
        sent_up != messages.releases ||
        sent_down != messages.presses || sent_up != raw.releases || sent_down != raw.presses ||
        !messages.repeats || !raw.repeats || sent_moves != moves || quiet_moves < GAP_MS * 1.2) failures++;
    printf("keys=%u/%u raw=%u/%u repeats=%u/%u mouse=%u/%u quiet_mouse=%u checks=%u reproduced=%u corrected=%u errors=%u\n",
           messages.presses, messages.releases, raw.presses, raw.releases, messages.repeats, raw.repeats,
           moves, sent_moves, quiet_moves, checks, reproduced, corrected, failures);
    DestroyWindow(target);
    return failures != 0;
}

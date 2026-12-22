/* Offline only. A key release that reaches Wine a few milliseconds after it happened must not carry
 * an earlier time than the repeat Wine's server queued just before it. No SendInput, physical
 * devices, visible windows or Mac driver. Only counts leave this process.
 *
 * Wine 12's Mac driver turns on the server's own key repeat; the server stamps a repeat when it makes
 * it, while a key event from the driver carries the time the key moved. On fex-20261215.4 a release
 * was then stamped earlier than the repeat ahead of it in the queue, and Overwatch, which orders its
 * input by message time, kept the key held (REC-168). */
#include <windows.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

/* Private Wine ABI in include/ntuser.h of the FEX engines (as tests/engines/keyboard.c). */
typedef ULONG_PTR (WINAPI *call_hwnd_param)(HWND, ULONG_PTR, DWORD);
typedef ULONG_PTR (WINAPI *call_one_param)(ULONG_PTR, DWORD);
enum { SEND_HARDWARE_INPUT = 26, SET_KEYBOARD_AUTO_REPEAT = 11, CYCLES = 40, LATE_MS = 8 };
struct hardware_params { UINT flags; const INPUT *input; LPARAM extra; };
static call_hwnd_param wine_input;
static HWND target;
static DWORD last_down;
static unsigned downs, ups, repeats, inversions, worst;

static BOOL key(BOOL up, DWORD time)
{
    INPUT input = {0};
    struct hardware_params p = {0, &input, 0};
    input.type = INPUT_KEYBOARD;
    input.ki.wVk = 'S';
    input.ki.wScan = 0x1f;
    input.ki.dwFlags = up ? KEYEVENTF_KEYUP : 0;
    input.ki.time = time;
    return !wine_input(target, (ULONG_PTR)&p, SEND_HARDWARE_INPUT);
}

static void pump(DWORD ms)
{
    DWORD end = GetTickCount() + ms;
    MSG msg;
    do
    {
        while (PeekMessageW(&msg, NULL, 0, 0, PM_REMOVE))
        {
            if (msg.message == WM_KEYDOWN && msg.wParam == 'S')
            {
                downs++;
                if (msg.lParam & (1 << 30)) repeats++;
                last_down = msg.time;
            }
            else if (msg.message == WM_KEYUP && msg.wParam == 'S')
            {
                ups++;
                if ((int)(msg.time - last_down) < 0)
                {
                    inversions++;
                    if (last_down - msg.time > worst) worst = last_down - msg.time;
                }
            }
            DispatchMessageW(&msg);
        }
        Sleep(1);
    } while ((int)(end - GetTickCount()) > 0);
}

int main(void)
{
    HMODULE win32u = GetModuleHandleA("win32u.dll");
    call_one_param call = (call_one_param)GetProcAddress(win32u, "NtUserCallOneParam");
    if (!getenv("RECALL_SCRATCH_INPUT_TEST") || GetModuleHandleA("winemac.drv")) return 2;
    wine_input = (call_hwnd_param)GetProcAddress(win32u, "NtUserCallHwndParam");
    target = CreateWindowExW(0, L"STATIC", L"", 0, 0, 0, 1, 1, HWND_MESSAGE, NULL, NULL, NULL);
    if (!wine_input || !call || !target) return 3;
    SetFocus(target);
    if (GetFocus() != target) return 4;
    /* The shortest repeat Windows offers: first after 250 ms, then every 12 ms. */
    if (!SystemParametersInfoW(SPI_SETKEYBOARDDELAY, 0, NULL, 0) || !SystemParametersInfoW(SPI_SETKEYBOARDSPEED, 31, NULL, 0)) return 5;
    call(TRUE, SET_KEYBOARD_AUTO_REPEAT);
    for (unsigned i = 0; i < CYCLES; i++)
    {
        if (!key(FALSE, GetTickCount())) return 6;
        pump(290 + i % 13);                               /* held into the repeats */
        if (!key(TRUE, GetTickCount() - LATE_MS)) return 6; /* let go LATE_MS ago, arriving now */
        pump(30);
    }
    printf("cycles=%u presses_and_repeats=%u releases=%u repeats=%u releases_stamped_before_their_repeat=%u worst_ms=%u\n",
           (unsigned)CYCLES, downs, ups, repeats, inversions, worst);
    DestroyWindow(target);
    return (ups != CYCLES || !repeats) ? 7 : 0;
}

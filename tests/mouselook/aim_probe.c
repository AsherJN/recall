/* Does a game get the mouse while it aims?  For tests/mouselook/aim_run.py.
 *
 * Takes the foreground and aims the way a shooter does: cursor hidden,
 * confined to the window, moved back to the centre every frame, motion read
 * as raw input (WM_INPUT).  Every 100 ms it prints what has arrived so far as
 * one JSON line: raw reports and their summed motion, WM_MOUSEMOVE messages
 * and button presses.  The runner moves the pointer meanwhile and compares.
 *
 *   aim_probe.exe [seconds]      default 8
 */
#include <windows.h>
#include <stdio.h>
#include <stdlib.h>

static long raw_reports, raw_x, raw_y, moves, presses;

static LRESULT CALLBACK window_proc(HWND hwnd, UINT msg, WPARAM wparam, LPARAM lparam)
{
    switch (msg)
    {
    case WM_INPUT:
    {
        RAWINPUT input;
        UINT size = sizeof(input);

        if (GetRawInputData((HRAWINPUT)lparam, RID_INPUT, &input, &size, sizeof(RAWINPUTHEADER)) != (UINT)-1 &&
            input.header.dwType == RIM_TYPEMOUSE && !(input.data.mouse.usFlags & MOUSE_MOVE_ABSOLUTE))
        {
            raw_reports++;
            raw_x += input.data.mouse.lLastX;
            raw_y += input.data.mouse.lLastY;
        }
        break;
    }
    case WM_MOUSEMOVE:
        moves++;
        return 0;
    case WM_LBUTTONDOWN:
        presses++;
        return 0;
    case WM_SETCURSOR:
        SetCursor(NULL);
        return TRUE;
    case WM_ERASEBKGND:
    {
        RECT client;
        HBRUSH brush = CreateSolidBrush(RGB(32, 96, 160));

        GetClientRect(hwnd, &client);
        FillRect((HDC)wparam, &client, brush);
        DeleteObject(brush);
        return 1;
    }
    }
    return DefWindowProcW(hwnd, msg, wparam, lparam);
}

static void pump(void)
{
    MSG msg;
    while (PeekMessageW(&msg, 0, 0, 0, PM_REMOVE))
    {
        TranslateMessage(&msg);
        DispatchMessageW(&msg);
    }
}

int main(int argc, char **argv)
{
    WNDCLASSW cls = {0};
    RAWINPUTDEVICE device = {1, 2, 0, 0};   /* generic desktop, mouse */
    RECT client, clip;
    POINT origin = {0, 0}, center;
    CURSORINFO info;
    DWORD start, next = 0, seconds = argc > 1 ? atoi(argv[1]) : 8;
    HWND hwnd;

    cls.lpfnWndProc = window_proc;
    cls.hInstance = GetModuleHandleW(NULL);
    cls.lpszClassName = L"RecallAimProbe";
    RegisterClassW(&cls);
    hwnd = CreateWindowExW(WS_EX_TOPMOST, cls.lpszClassName, L"Recall aim probe", WS_POPUP | WS_VISIBLE,
                           200, 150, 900, 600, 0, 0, cls.hInstance, NULL);
    if (!hwnd) return 2;
    SetForegroundWindow(hwnd);
    SetFocus(hwnd);
    device.hwndTarget = hwnd;
    if (!RegisterRawInputDevices(&device, 1, sizeof(device))) return 3;

    for (start = GetTickCount(); GetTickCount() - start < 1000;) { pump(); Sleep(5); }

    GetClientRect(hwnd, &client);
    ClientToScreen(hwnd, &origin);
    center.x = origin.x + client.right / 2;
    center.y = origin.y + client.bottom / 2;
    clip.left = origin.x; clip.top = origin.y;
    clip.right = origin.x + client.right; clip.bottom = origin.y + client.bottom;
    while (ShowCursor(FALSE) >= 0);
    SetCursor(NULL);
    ClipCursor(&clip);

    raw_reports = raw_x = raw_y = moves = presses = 0;
    start = GetTickCount();
    while (GetTickCount() - start < seconds * 1000)
    {
        DWORD now = GetTickCount() - start;

        pump();
        SetCursorPos(center.x, center.y);   /* a frame's re-centre */
        if (now >= next)
        {
            info.cbSize = sizeof(info);
            GetCursorInfo(&info);
            printf("{\"t_ms\":%lu,\"raw_reports\":%ld,\"raw_x\":%ld,\"raw_y\":%ld,\"moves\":%ld,\"presses\":%ld,"
                   "\"cursor_showing\":%s,\"foreground\":%s}\n",
                   (unsigned long)now, raw_reports, raw_x, raw_y, moves, presses,
                   info.flags & CURSOR_SHOWING ? "true" : "false", GetForegroundWindow() == hwnd ? "true" : "false");
            fflush(stdout);
            next = now + 100;
        }
        Sleep(4);
    }

    ClipCursor(NULL);
    while (ShowCursor(TRUE) < 0);
    for (start = GetTickCount(); GetTickCount() - start < 300;) { pump(); Sleep(5); }
    printf("{\"done\":true,\"raw_reports\":%ld,\"raw_x\":%ld,\"raw_y\":%ld,\"moves\":%ld,\"presses\":%ld}\n",
           raw_reports, raw_x, raw_y, moves, presses);
    fflush(stdout);
    DestroyWindow(hwnd);
    return 0;
}

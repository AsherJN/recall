/* Recall's controller check (app/Sources/ControllerCheck.swift; PR #89, @Seglats): what a Windows
 * game gets from the player's controllers, as lines. Overwatch reads an Xbox controller, and any
 * that Wine presents as one, through XInput; a PlayStation one it reads itself, from the
 * controller's own HID reports. So does this (REC-185: until then it knew XInput only, and never
 * found a PlayStation controller). Shipped in Recall.app/Contents/Resources and run by the worker
 * (controller-check, scripts/portable_controller.h) with the active engine's Wine in a prefix of its
 * own, never the game's; the worker passes each line on to the app as an event.
 *
 *   waiting             no controller yet (repeated every 2 s)
 *   slot N              a controller in XInput slot N; the lines below are about it
 *   pad ps4|ps5 usb|bluetooth
 *                       a PlayStation controller; the lines below are about it
 *   state B LT RT LX LY RX RY
 *                       buttons (hex wButtons), triggers (0-255) and sticks (-32768 to 32767, up
 *                       and right positive) changed: at once for a button or trigger, and for a
 *                       stick once it has moved more than a little (STICK_STEP), at most every
 *                       16 ms, so a stick at rest doesn't flood the worker with its noise. A
 *                       PlayStation controller's buttons are the XInput ones in the same places:
 *                       cross is A, circle B, square X, triangle Y, L1 LB, R1 RB, Share or Create
 *                       View, and Options Menu.
 *   rate N              updates in the last second: XInput's packet numbers, so polling slower than
 *                       the controller reports doesn't lower it, or the reports read
 *   lost                the controller went away; back to waiting, or to another that is there
 *
 * With several controllers the lines are about the first one found, then about the one whose button
 * was pressed last. Runs until the worker ends it. */
#include <windows.h>
#include <setupapi.h>
#include <hidsdi.h>
#include <xinput.h>
#include <stdio.h>
#include <stdlib.h>

/* How far a stick must move, of its 32768 each way, before its new position is reported. */
#define STICK_STEP 1200
#define PLAYSTATION_PADS 4

struct pad
{
    BOOL there;
    BOOL pressed;             /* a button went down since the last look */
    DWORD updates;            /* so far */
    XINPUT_GAMEPAD now;       /* what it reports */
    /* A PlayStation controller's own; the first XUSER_MAX_COUNT pads are XInput's slots. */
    const char *model;
    char path[MAX_PATH];
    HANDLE device;
    OVERLAPPED reading;
    PHIDP_PREPARSED_DATA format;
    ULONG length;             /* of a report, with its number */
    char report[1024];
};

static struct pad pads[XUSER_MAX_COUNT + PLAYSTATION_PADS];

static BOOL is_xinput(const struct pad *pad)
{
    return pad < pads + XUSER_MAX_COUNT;
}

static void update(struct pad *pad, const XINPUT_GAMEPAD *now)
{
    if (now->wButtons & ~pad->now.wButtons) pad->pressed = TRUE;
    pad->now = *now;
}

/* ---- XInput ---- */

static void look_at_slot(struct pad *pad)
{
    XINPUT_STATE state;

    if (XInputGetState(pad - pads, &state) != ERROR_SUCCESS)
    {
        pad->there = FALSE;
        return;
    }
    if (!pad->there) memset(&pad->now, 0, sizeof(pad->now));
    pad->there = TRUE;
    pad->updates = state.dwPacketNumber;
    update(pad, &state.Gamepad);
}

/* ---- PlayStation controllers ---- */

/* The ones Overwatch reads itself, by the product number in a device path; Wine leaves the same ones
 * raw (winebus.sys, unixlib.h). A path with "ig_" is one that Wine presents as an Xbox controller. */
static const char *playstation_model(const char *path)
{
    static const struct { const char *product, *model; } models[] =
    {
        {"pid_05c4", "ps4"}, {"pid_09cc", "ps4"}, {"pid_0ba0", "ps4"}, /* DualShock 4, and its USB adapter */
        {"pid_0ce6", "ps5"}, {"pid_0df2", "ps5"},                     /* DualSense, DualSense Edge */
    };
    char lower[MAX_PATH];
    unsigned int i;

    lstrcpynA(lower, path, sizeof(lower));
    _strlwr(lower);
    if (!strstr(lower, "vid_054c") || strstr(lower, "ig_")) return NULL;
    for (i = 0; i < ARRAYSIZE(models); i++) if (strstr(lower, models[i].product)) return models[i].model;
    return NULL;
}

static void let_go(struct pad *pad)
{
    if (pad->device) CloseHandle(pad->device);
    if (pad->reading.hEvent) CloseHandle(pad->reading.hEvent);
    if (pad->format) HidD_FreePreparsedData(pad->format);
    memset(pad, 0, sizeof(*pad));
}

static void ask_for_report(struct pad *pad)
{
    HANDLE event = pad->reading.hEvent;

    memset(&pad->reading, 0, sizeof(pad->reading));
    pad->reading.hEvent = event;
    ResetEvent(event);
    if (!ReadFile(pad->device, pad->report, pad->length, NULL, &pad->reading) && GetLastError() != ERROR_IO_PENDING)
        let_go(pad);
}

static void take(struct pad *pad, const char *path, const char *model)
{
    HIDP_CAPS caps;

    lstrcpynA(pad->path, path, sizeof(pad->path));
    pad->model = model;
    pad->device = CreateFileA(path, GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_WRITE, NULL, OPEN_EXISTING, FILE_FLAG_OVERLAPPED, NULL);
    if (pad->device == INVALID_HANDLE_VALUE) pad->device = NULL;
    if (!pad->device || !HidD_GetPreparsedData(pad->device, &pad->format) || HidP_GetCaps(pad->format, &caps) != HIDP_STATUS_SUCCESS ||
        caps.UsagePage != HID_USAGE_PAGE_GENERIC || caps.Usage != HID_USAGE_GENERIC_GAMEPAD ||
        caps.InputReportByteLength > sizeof(pad->report) || !(pad->reading.hEvent = CreateEventA(NULL, TRUE, FALSE, NULL)))
    {
        let_go(pad);
        return;
    }
    pad->length = caps.InputReportByteLength;
    pad->there = TRUE;
    ask_for_report(pad);
}

static void look_for_playstation_pads(void)
{
    SP_DEVICE_INTERFACE_DATA iface = {sizeof(iface)};
    struct pad *pad, *room;
    HDEVINFO set;
    GUID guid;
    DWORD i;

    HidD_GetHidGuid(&guid);
    set = SetupDiGetClassDevsA(&guid, NULL, NULL, DIGCF_PRESENT | DIGCF_DEVICEINTERFACE);
    if (set == INVALID_HANDLE_VALUE) return;
    for (i = 0; SetupDiEnumDeviceInterfaces(set, NULL, &guid, i, &iface); i++)
    {
        char buffer[1024];
        SP_DEVICE_INTERFACE_DETAIL_DATA_A *detail = (void *)buffer;
        const char *model;

        detail->cbSize = sizeof(*detail);
        if (!SetupDiGetDeviceInterfaceDetailA(set, &iface, detail, sizeof(buffer), NULL, NULL)) continue;
        if (!(model = playstation_model(detail->DevicePath))) continue;
        for (room = NULL, pad = pads + XUSER_MAX_COUNT; pad < pads + ARRAYSIZE(pads); pad++)
        {
            if (!pad->there) { if (!room) room = pad; }
            else if (!lstrcmpiA(pad->path, detail->DevicePath)) break;
        }
        if (pad == pads + ARRAYSIZE(pads) && room) take(room, detail->DevicePath, model);
    }
    SetupDiDestroyDeviceInfoList(set);
}

/* One of the report's numbers, by its usage on the Generic Desktop page. */
static LONG value(struct pad *pad, USAGE usage, LONG otherwise)
{
    ULONG got;

    return HidP_GetUsageValue(HidP_Input, HID_USAGE_PAGE_GENERIC, 0, usage, &got, pad->format, pad->report, pad->length) == HIDP_STATUS_SUCCESS
           ? (LONG)got : otherwise;
}

/* A stick's 0 to 255, 128 at rest, as XInput's -32768 to 32767. */
static SHORT axis(LONG at)
{
    return at < 128 ? (at - 128) * 256 : (at - 128) * 32767 / 127;
}

/* PlayStation reports a stick pushed up as 0; XInput's up is positive. */
static SHORT up_axis(LONG at)
{
    return at > 128 ? (128 - at) * 32768 / 127 : (128 - at) * 32767 / 128;
}

/* The report as an XInput state, read by the controller's own description of it. Over Bluetooth these
 * controllers can send a longer report that their description doesn't cover; Wine turns it into the
 * described one, number 1, for programs that didn't ask for it. */
static void read_state(struct pad *pad)
{
    static const WORD buttons[] = {0, XINPUT_GAMEPAD_X, XINPUT_GAMEPAD_A, XINPUT_GAMEPAD_B, XINPUT_GAMEPAD_Y, XINPUT_GAMEPAD_LEFT_SHOULDER,
                                   XINPUT_GAMEPAD_RIGHT_SHOULDER, 0, 0, XINPUT_GAMEPAD_BACK, XINPUT_GAMEPAD_START, XINPUT_GAMEPAD_LEFT_THUMB,
                                   XINPUT_GAMEPAD_RIGHT_THUMB};
    static const WORD hat[] = {XINPUT_GAMEPAD_DPAD_UP, XINPUT_GAMEPAD_DPAD_UP | XINPUT_GAMEPAD_DPAD_RIGHT, XINPUT_GAMEPAD_DPAD_RIGHT,
                               XINPUT_GAMEPAD_DPAD_DOWN | XINPUT_GAMEPAD_DPAD_RIGHT, XINPUT_GAMEPAD_DPAD_DOWN,
                               XINPUT_GAMEPAD_DPAD_DOWN | XINPUT_GAMEPAD_DPAD_LEFT, XINPUT_GAMEPAD_DPAD_LEFT,
                               XINPUT_GAMEPAD_DPAD_UP | XINPUT_GAMEPAD_DPAD_LEFT};
    XINPUT_GAMEPAD now = {0};
    USAGE held[32];
    ULONG count = ARRAYSIZE(held), i;
    LONG at;

    /* Another report than the one with the buttons and sticks. */
    if (HidP_GetUsages(HidP_Input, HID_USAGE_PAGE_BUTTON, 0, held, &count, pad->format, pad->report, pad->length) != HIDP_STATUS_SUCCESS) return;
    for (i = 0; i < count; i++) if (held[i] < ARRAYSIZE(buttons)) now.wButtons |= buttons[held[i]];
    at = value(pad, HID_USAGE_GENERIC_HATSWITCH, 8);
    if (at >= 0 && at < (LONG)ARRAYSIZE(hat)) now.wButtons |= hat[at];
    now.sThumbLX = axis(value(pad, HID_USAGE_GENERIC_X, 128));
    now.sThumbLY = up_axis(value(pad, HID_USAGE_GENERIC_Y, 128));
    now.sThumbRX = axis(value(pad, HID_USAGE_GENERIC_Z, 128));
    now.sThumbRY = up_axis(value(pad, HID_USAGE_GENERIC_RZ, 128));
    now.bLeftTrigger = value(pad, HID_USAGE_GENERIC_RX, 0);
    now.bRightTrigger = value(pad, HID_USAGE_GENERIC_RY, 0);
    pad->updates++;
    update(pad, &now);
}

static void read_reports(struct pad *pad)
{
    DWORD got;

    while (pad->there)
    {
        if (!GetOverlappedResult(pad->device, &pad->reading, &got, FALSE))
        {
            if (GetLastError() != ERROR_IO_INCOMPLETE) let_go(pad);
            return;
        }
        read_state(pad);
        ask_for_report(pad);
    }
}

/* ---- the lines ---- */

static void print_pad(const struct pad *pad)
{
    if (is_xinput(pad)) printf("slot %d\n", (int)(pad - pads));
    /* Over USB both kinds send 64 bytes, over Bluetooth more. */
    else printf("pad %s %s\n", pad->model, pad->length == 64 ? "usb" : "bluetooth");
}

static void print_state(const XINPUT_GAMEPAD *s)
{
    printf("state %04x %u %u %d %d %d %d\n", s->wButtons, s->bLeftTrigger, s->bRightTrigger, s->sThumbLX, s->sThumbLY, s->sThumbRX, s->sThumbRY);
}

static int sticks_moved(const XINPUT_GAMEPAD *a, const XINPUT_GAMEPAD *b)
{
    return abs(a->sThumbLX - b->sThumbLX) > STICK_STEP || abs(a->sThumbLY - b->sThumbLY) > STICK_STEP ||
           abs(a->sThumbRX - b->sThumbRX) > STICK_STEP || abs(a->sThumbRY - b->sThumbRY) > STICK_STEP;
}

int main(void)
{
    DWORD now, slots_looked = 0, playstation_looked = 0, waiting_since, printed_at = 0, second_start = 0, updates_at_second = 0;
    struct pad *shown = NULL, *pad, *next;
    XINPUT_GAMEPAD printed = {0};
    BOOL first = TRUE;

    setvbuf(stdout, NULL, _IONBF, 0);
    printf("waiting\n");
    waiting_since = GetTickCount();
    for (;; Sleep(1))
    {
        now = GetTickCount();
        /* The controllers that are there every time; empty places now and then. */
        for (pad = pads; pad < pads + XUSER_MAX_COUNT; pad++) if (pad->there || first || now - slots_looked >= 200) look_at_slot(pad);
        if (first || now - slots_looked >= 200) slots_looked = now;
        for (; pad < pads + ARRAYSIZE(pads); pad++) read_reports(pad);
        if (first || now - playstation_looked >= (shown ? 2000 : 1000))
        {
            look_for_playstation_pads();
            playstation_looked = GetTickCount();
        }
        first = FALSE;

        if (shown && !shown->there)
        {
            printf("lost\n");
            shown = NULL;
            waiting_since = now - 2000;
        }
        for (next = shown, pad = pads; pad < pads + ARRAYSIZE(pads); pad++)
        {
            if (!pad->there) continue;
            if (!next || (pad != shown && pad->pressed)) next = pad;
            pad->pressed = FALSE;
        }
        if (next != shown)
        {
            shown = next;
            print_pad(shown);
            print_state(&shown->now);
            printed = shown->now;
            printed_at = second_start = now;
            updates_at_second = shown->updates;
        }
        if (!shown)
        {
            if (now - waiting_since >= 2000)
            {
                printf("waiting\n");
                waiting_since = now;
            }
            continue;
        }
        /* printed is what was printed last: the sticks are compared with where they were reported. */
        if (shown->now.wButtons != printed.wButtons || shown->now.bLeftTrigger != printed.bLeftTrigger ||
            shown->now.bRightTrigger != printed.bRightTrigger || (sticks_moved(&shown->now, &printed) && now - printed_at >= 16))
        {
            print_state(&shown->now);
            printed = shown->now;
            printed_at = now;
        }
        if (now - second_start >= 1000)
        {
            printf("rate %lu\n", shown->updates - updates_at_second);
            second_start = now;
            updates_at_second = shown->updates;
        }
    }
}

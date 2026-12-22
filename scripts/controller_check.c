/* Recall's controller check (app/Sources/ControllerCheck.swift; PR #89, @Seglats): what a Windows
 * game reading XInput sees, as lines. Shipped in Recall.app/Contents/Resources and run by the worker
 * (controller-check, scripts/portable_controller.h) with the active engine's Wine in a prefix of its
 * own, never the game's; the worker passes each line on to the app as an event.
 *
 *   waiting             no controller in any XInput slot yet (repeated every 2 s)
 *   slot N              a controller in slot N; the lines below are about it
 *   state B LT RT LX LY RX RY
 *                       buttons (hex wButtons), triggers (0-255) and sticks (-32768 to 32767, up
 *                       and right positive) changed: at once for a button or trigger, and for a
 *                       stick once it has moved more than a little (STICK_STEP), at most every
 *                       16 ms, so a stick at rest doesn't flood the worker with its noise
 *   rate N              XInput updates in the last second, from the packet numbers, so polling
 *                       slower than the pad reports doesn't lower it
 *   lost                the controller went away; back to waiting
 *
 * Runs until the worker ends it. */
#include <windows.h>
#include <xinput.h>
#include <stdio.h>
#include <stdlib.h>

/* How far a stick must move, of its 32768 each way, before its new position is reported. */
#define STICK_STEP 1200

static void print_state(const XINPUT_STATE *s)
{
    printf("state %04x %u %u %d %d %d %d\n", s->Gamepad.wButtons, s->Gamepad.bLeftTrigger, s->Gamepad.bRightTrigger,
           s->Gamepad.sThumbLX, s->Gamepad.sThumbLY, s->Gamepad.sThumbRX, s->Gamepad.sThumbRY);
}

static int sticks_moved(const XINPUT_STATE *a, const XINPUT_STATE *b)
{
    return abs(a->Gamepad.sThumbLX - b->Gamepad.sThumbLX) > STICK_STEP || abs(a->Gamepad.sThumbLY - b->Gamepad.sThumbLY) > STICK_STEP ||
           abs(a->Gamepad.sThumbRX - b->Gamepad.sThumbRX) > STICK_STEP || abs(a->Gamepad.sThumbRY - b->Gamepad.sThumbRY) > STICK_STEP;
}

int main(void)
{
    XINPUT_STATE state, last;
    DWORD slot, second_start, packets_at_second, waiting_since, printed_at;

    setvbuf(stdout, NULL, _IONBF, 0);
    for (;;)
    {
        printf("waiting\n");
        waiting_since = GetTickCount();
        for (;;)
        {
            for (slot = 0; slot < XUSER_MAX_COUNT; slot++)
                if (XInputGetState(slot, &state) == ERROR_SUCCESS) break;
            if (slot < XUSER_MAX_COUNT) break;
            Sleep(200);
            if (GetTickCount() - waiting_since >= 2000)
            {
                printf("waiting\n");
                waiting_since = GetTickCount();
            }
        }
        printf("slot %lu\n", slot);
        print_state(&state);
        last = state;
        printed_at = GetTickCount();
        second_start = GetTickCount();
        packets_at_second = state.dwPacketNumber;
        for (;;)
        {
            Sleep(1);
            if (XInputGetState(slot, &state) != ERROR_SUCCESS)
            {
                printf("lost\n");
                break;
            }
            /* last is what was printed last: the sticks are compared with where they were reported. */
            if (state.Gamepad.wButtons != last.Gamepad.wButtons ||
                state.Gamepad.bLeftTrigger != last.Gamepad.bLeftTrigger ||
                state.Gamepad.bRightTrigger != last.Gamepad.bRightTrigger ||
                (sticks_moved(&state, &last) && GetTickCount() - printed_at >= 16))
            {
                print_state(&state);
                last = state;
                printed_at = GetTickCount();
            }
            if (GetTickCount() - second_start >= 1000)
            {
                printf("rate %lu\n", state.dwPacketNumber - packets_at_second);
                second_start = GetTickCount();
                packets_at_second = state.dwPacketNumber;
            }
        }
    }
}

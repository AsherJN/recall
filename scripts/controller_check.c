/* Recall's controller check (app/Sources/ControllerCheck.swift): what a Windows game reading XInput
 * sees, streamed to the app as lines. Shipped in Recall.app/Contents/Resources and run with the
 * active runtime's Wine in a prefix of its own, never the game's.
 *
 *   waiting             no controller in any XInput slot yet (repeated every 2 s)
 *   slot N              a controller in slot N; the lines below are about it
 *   state B LT RT       buttons (hex wButtons) and triggers (0-255) changed; sticks are left out
 *   rate N              XInput updates in the last second, from the packet numbers, so polling
 *                       slower than the pad reports doesn't lower it
 *   lost                the controller went away; back to waiting
 *
 * Runs until the app ends it. */
#include <windows.h>
#include <xinput.h>
#include <stdio.h>

int main(void)
{
    XINPUT_STATE state, last;
    DWORD slot, second_start, packets_at_second, waiting_since;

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
        printf("state %04x %u %u\n", state.Gamepad.wButtons, state.Gamepad.bLeftTrigger, state.Gamepad.bRightTrigger);
        last = state;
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
            if (state.Gamepad.wButtons != last.Gamepad.wButtons ||
                state.Gamepad.bLeftTrigger != last.Gamepad.bLeftTrigger ||
                state.Gamepad.bRightTrigger != last.Gamepad.bRightTrigger)
                printf("state %04x %u %u\n", state.Gamepad.wButtons, state.Gamepad.bLeftTrigger, state.Gamepad.bRightTrigger);
            last = state;
            if (GetTickCount() - second_start >= 1000)
            {
                printf("rate %lu\n", state.dwPacketNumber - packets_at_second);
                second_start = GetTickCount();
                packets_at_second = state.dwPacketNumber;
            }
        }
    }
}

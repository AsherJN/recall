/* Guided controller check, run in a terminal through Wine (tests/controllers/guide.py).
 *
 * Names one input at a time (buttons and triggers; the sticks are ignored, so drift can't count),
 * waits until the pad is back at rest and then for the first button or trigger, and says what a game reading XInput got. At the
 * end, every input that arrived as something else or as nothing. Ctrl-C stops it. */
#include <windows.h>
#include <xinput.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define ARRAY_SIZE(a) (sizeof(a) / sizeof((a)[0]))

static const struct { WORD bit; const char *name; } buttons[] = {
    {XINPUT_GAMEPAD_A, "A"}, {XINPUT_GAMEPAD_B, "B"}, {XINPUT_GAMEPAD_X, "X"}, {XINPUT_GAMEPAD_Y, "Y"},
    {XINPUT_GAMEPAD_LEFT_SHOULDER, "LB"}, {XINPUT_GAMEPAD_RIGHT_SHOULDER, "RB"},
    {XINPUT_GAMEPAD_DPAD_UP, "D-pad up"}, {XINPUT_GAMEPAD_DPAD_DOWN, "D-pad down"},
    {XINPUT_GAMEPAD_DPAD_LEFT, "D-pad left"}, {XINPUT_GAMEPAD_DPAD_RIGHT, "D-pad right"},
    {XINPUT_GAMEPAD_START, "Start (menu)"}, {XINPUT_GAMEPAD_BACK, "Back (view)"},
    {XINPUT_GAMEPAD_LEFT_THUMB, "left stick click"}, {XINPUT_GAMEPAD_RIGHT_THUMB, "right stick click"},
};

static const char *expected[] = {
    "A", "B", "X", "Y", "LB", "RB", "LT", "RT",
    "D-pad up", "D-pad down", "D-pad left", "D-pad right",
    "Start (menu)", "Back (view)", "left stick click", "right stick click",
};

#define TRIGGER_REST 40
#define TRIGGER_PULL 200

static BOOL at_rest(const XINPUT_GAMEPAD *g)
{
    return !g->wButtons && g->bLeftTrigger < TRIGGER_REST && g->bRightTrigger < TRIGGER_REST;
}

/* The first button pressed or trigger pulled, or NULL. */
static const char *what(const XINPUT_GAMEPAD *g)
{
    unsigned int i;
    for (i = 0; i < ARRAY_SIZE(buttons); i++)
        if (g->wButtons & buttons[i].bit) return buttons[i].name;
    if (g->bLeftTrigger > TRIGGER_PULL) return "LT";
    if (g->bRightTrigger > TRIGGER_PULL) return "RT";
    return NULL;
}

int main(void)
{
    const char *wrong[ARRAY_SIZE(expected)], *got_for[ARRAY_SIZE(expected)];
    unsigned int i, n_wrong = 0;
    XINPUT_STATE state;
    DWORD slot, waited;

    setvbuf(stdout, NULL, _IONBF, 0);
    printf("Looking for a controller");
    for (waited = 0;; waited++)
    {
        for (slot = 0; slot < XUSER_MAX_COUNT; slot++)
            if (XInputGetState(slot, &state) == ERROR_SUCCESS) break;
        if (slot < XUSER_MAX_COUNT) break;
        if (waited % 10 == 0) printf(".");
        Sleep(200);
    }
    printf("\nController in XInput slot %lu.\n\n", slot);
    printf("Press each input when it is named (sticks are ignored).\n");
    printf("Triggers: pull all the way. Ctrl-C stops.\n\n");

    for (i = 0; i < ARRAY_SIZE(expected); i++)
    {
        const char *got = NULL;
        printf("%2u/%u  %-20s ", i + 1, (unsigned int)ARRAY_SIZE(expected), expected[i]);
        /* Back at rest first, so a held input from the last step doesn't count. */
        do { Sleep(1); } while (XInputGetState(slot, &state) != ERROR_SUCCESS || !at_rest(&state.Gamepad));
        printf("-> ");
        while (!got)
        {
            Sleep(1);
            if (XInputGetState(slot, &state) == ERROR_SUCCESS) got = what(&state.Gamepad);
        }
        got_for[i] = got;
        if (!strcmp(got, expected[i])) printf("%-20s OK\n", got);
        else
        {
            printf("%-20s WRONG\n", got);
            wrong[n_wrong++] = expected[i];
        }
    }

    printf("\n");
    if (!n_wrong) printf("All %u inputs arrived as themselves.\n", (unsigned int)ARRAY_SIZE(expected));
    else
    {
        printf("%u of %u arrived as something else:\n", n_wrong, (unsigned int)ARRAY_SIZE(expected));
        for (i = 0; i < ARRAY_SIZE(expected); i++)
            if (strcmp(got_for[i], expected[i])) printf("  %-20s -> %s\n", expected[i], got_for[i]);
    }
    return n_wrong ? 1 : 0;
}

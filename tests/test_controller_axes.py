"""Test how Wine reads the axes of a gamepad that SDL has no mapping for (PR #107, @jxyz2298).

The tests use simulated input and run without Wine or a physical controller. On the engines
themselves, tests/controllers/simulated.py does.
"""
import subprocess
import tempfile
import unittest
from pathlib import Path

if __package__:
    from .patch_source import marked
else:
    from patch_source import marked

PATCHES = Path(__file__).resolve().parents[1] / 'patches'

AXES = r'''
#include <assert.h>
typedef int BOOL;
enum { SDL_JOYSTICK_TYPE_UNKNOWN, SDL_JOYSTICK_TYPE_GAMECONTROLLER, SDL_JOYSTICK_TYPE_WHEEL,
       SDL_JOYSTICK_TYPE_FLIGHT_STICK };
typedef struct { unsigned char axis; short value; } SDL_JoyAxisEvent;
typedef struct { SDL_JoyAxisEvent jaxis; } SDL_Event;
struct device_desc { BOOL is_gamepad; };
struct unix_device { int axes[6], reports; };
struct sdl_device { struct unix_device unix_device; short sdl_joystick[6]; BOOL invert_joystick_y; };

#define pSDL_JoystickGetAxis(stick, axis) ((stick)[axis])
#define bus_event_queue_input_report(queue, device, buf, len) ((device)->reports++)

static BOOL hid_device_set_abs_axis(struct unix_device *device, unsigned int axis, int value)
{
    if (axis >= 6) return 0;
    device->axes[axis] = value;
    return 1;
}

%s

static int move_axis(struct sdl_device *impl, int axis, int value)
{
    struct unix_device *iface = &impl->unix_device;
    SDL_Event motion = {{axis, value}}, *event = &motion;

    /* The loop lets the motion handler use break to skip a report. */
    iface->reports = 0;
    do
    {
        %s
    } while (0);
    return iface->reports;
}

static void check(int type, int pad, int generic, int expect_flip)
{
    int absolute_axis_usages[6], custom[6];
    const int *absolute_usages = generic ? absolute_axis_usages : custom;
    struct device_desc device = {pad}, *desc = &device;
    struct sdl_device joystick = {0}, *impl = &joystick;
    int axis_count = 6, i;

    %s

    /* Test all signed 16-bit values.
       Give each axis a different value to detect a read from the wrong axis. */
    for (int value = -32768; value <= 32767; ++value)
    {
        for (i = 0; i < axis_count; ++i) impl->sdl_joystick[i] = value ^ i;

        %s

        /* The generic HID layout uses LX, LY, LT, RX, RY and RT in that order.
           Reverse each input so the test detects a missed motion event. */
        for (i = 0; i < axis_count; ++i)
        {
            int raw = impl->sdl_joystick[i];
            int expected = expect_flip && (i == 1 || i == 4) ? ~raw : raw;
            assert(impl->unix_device.axes[i] == expected);
            assert(move_axis(impl, i, ~raw) == 1);
            assert(impl->unix_device.axes[i] == ~expected);
        }
    }
    assert(move_axis(impl, axis_count, 0) == 0);
}

int main(void)
{
    check(SDL_JOYSTICK_TYPE_UNKNOWN, 1, 1, 1);
    check(SDL_JOYSTICK_TYPE_GAMECONTROLLER, 1, 1, 1);
    check(SDL_JOYSTICK_TYPE_UNKNOWN, 0, 1, 0);
    check(SDL_JOYSTICK_TYPE_UNKNOWN, 1, 0, 0);
    check(SDL_JOYSTICK_TYPE_WHEEL, 1, 1, 0);
    check(SDL_JOYSTICK_TYPE_FLIGHT_STICK, 1, 1, 0);
}
'''


def build_and_run(source):
    with tempfile.TemporaryDirectory() as folder:
        binary = Path(folder) / 'controller'
        subprocess.run(['/usr/bin/clang', '-std=c11', '-Wall', '-Werror', '-x', 'c', '-', '-o', binary],
                       input=source, text=True, check=True)
        subprocess.run([binary], check=True)


class ControllerAxes(unittest.TestCase):
    def test_fallback_gamepad_sticks(self):
        for name in ('wine-winebus-xinput-any-pad.patch', 'wine12-recall.patch'):
            with self.subTest(patch=name):
                patch = PATCHES / name
                build_and_run(AXES % (marked('joystick axes', patch),
                                      marked('joystick motion', patch),
                                      marked('joystick layout', patch),
                                      marked('joystick initial axes', patch)))


if __name__ == '__main__':
    unittest.main()

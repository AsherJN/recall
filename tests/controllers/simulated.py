#!/usr/bin/env python3
"""Every kind of controller on an engine, without owning one and without the game (REC-185).

Recall 2.0 sent Xbox controllers on Bluetooth to Overwatch the wrong way: up and down reversed,
buttons and triggers mixed up, or not there at all. Only a real one showed it, and nobody tried one
before the release. This tries each kind on a copy of an engine in which one simulated controller
stands in for the Mac's own (fakepad.c). Recall's controller check (scripts/controller_check.c),
the program behind Settings › Controls › Check a Controller, says what Windows gets:

- Xbox controllers on Bluetooth, in the layouts of their older and newer firmware, and one on USB;
- another maker's on USB in its Xbox 360 mode, which Wine reads itself (PR #89);
- a Switch Pro Controller on Bluetooth;
- a maker's that SDL has no mapping for, which Wine presents as an Xbox controller by its shape (PR #107);
- PS4 and PS5 controllers on USB and Bluetooth, in both of the reports they can send there;

each with every button, both triggers and both sticks in every direction, one at a time. Then:

- each is switched off and on again while the program that reads it runs, as Bluetooth ones do by
  themselves when nobody touches them, and has to come back and be right again (not the Xbox 360 mode's);
- rumble reaches the Xbox controllers on Bluetooth;
- a controller that Windows sees for the first time while that program already runs works;
- a controller that Windows first knew as something else, as 2.0 and 2.1 left some behind, works.

The report descriptors here are written for this test from what each controller sends; they are not
the makers' own. Engines are folders (an unpacked engine, not its archive) and are only read. Nothing
appears on screen. Wine does not run inside the command sandbox.

  python3 tests/controllers/simulated.py <engine folder> [<engine folder> ...] [--only xbox-series-bluetooth]
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import shutil
import struct
import subprocess
import tempfile
import threading
import time

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
MINGW = ROOT / 'runtime/toolchains/llvm-mingw-20251216-ucrt-macos-universal/bin/x86_64-w64-mingw32-clang'
IOKIT = '/System/Library/Frameworks/IOKit.framework/Versions/A/IOKit'
WINEBUS = r'HKLM\System\CurrentControlSet\Services\WineBus\Devices'

# ---- report descriptors, item by item (Device Class Definition for HID 1.11, 6.2.2) ----
PAGE, USAGE, FIRST, LAST, LOW, HIGH, SIZE, COUNT, REPORT = 0x04, 0x08, 0x18, 0x28, 0x14, 0x24, 0x74, 0x94, 0x84
INPUT, OUTPUT, FEATURE, COLLECTION, END = 0x80, 0x90, 0xB0, 0xA0, b'\xc0'
GENERIC, SIMULATION, BUTTON, CONSUMER, FORCE_FEEDBACK, VENDOR = 0x01, 0x02, 0x09, 0x0C, 0x0F, 0xFF00
X, Y, Z, RX, RY, RZ, HAT = 0x30, 0x31, 0x32, 0x33, 0x34, 0x35, 0x39
BRAKE, ACCELERATOR = 0xC5, 0xC4


def item(kind, value):
    signed = kind in (LOW, HIGH)
    for code, size in ((1, 1), (2, 2), (3, 4)):
        top = 1 << (8 * size - signed)
        if (-top if signed else 0) <= value < top:
            return bytes([kind | code]) + value.to_bytes(size, 'little', signed=signed)
    raise ValueError(value)


def numbers(page, usages, bits, low, high, unused=0, kind=INPUT, none=False):
    """One number for each usage, of BITS bits, then UNUSED bits. NONE: a value outside LOW to HIGH says nothing."""
    out = item(PAGE, page)
    if isinstance(usages, range):
        out += item(FIRST, usages[0]) + item(LAST, usages[-1])
    else:
        out += b''.join(item(USAGE, usage) for usage in usages)
    out += item(LOW, low) + item(HIGH, high) + item(SIZE, bits) + item(COUNT, len(usages)) + item(kind, 0x42 if none else 0x02)
    return out + (item(SIZE, unused) + item(COUNT, 1) + item(kind, 0x03) if unused else b'')


def bytes_of(size, usage, kind=INPUT):
    """SIZE bytes only the maker knows."""
    return (item(PAGE, VENDOR) + item(USAGE, usage) + item(LOW, 0) + item(HIGH, 255) + item(SIZE, 8) + item(COUNT, size) + item(kind, 0x02))


def gamepad(*reports):
    return item(PAGE, GENERIC) + item(USAGE, 0x05) + item(COLLECTION, 0x01) + b''.join(reports) + END


# What rumble looks like in every Bluetooth Xbox controller's description: the force feedback page.
RUMBLE = (item(REPORT, 3) + numbers(FORCE_FEEDBACK, [0x97], 4, 0, 1, unused=4, kind=OUTPUT)
          + numbers(FORCE_FEEDBACK, [0x70] * 4, 8, 0, 100, kind=OUTPUT) + numbers(FORCE_FEEDBACK, [0x50, 0xA7, 0x7C], 8, 0, 255, kind=OUTPUT))
XBOX_HAT = numbers(GENERIC, [HAT], 4, 1, 8, unused=4, none=True)
XBOX_OLDER = gamepad(item(REPORT, 1), numbers(GENERIC, [X, Y, RX, RY], 16, 0, 65535), numbers(GENERIC, [Z], 10, 0, 1023, unused=6),
                     numbers(GENERIC, [RZ], 10, 0, 1023, unused=6), XBOX_HAT, numbers(BUTTON, range(1, 11), 1, 0, 1, unused=6), RUMBLE)
XBOX_NEWER = gamepad(item(REPORT, 1), numbers(GENERIC, [X, Y, Z, RZ], 16, 0, 65535), numbers(SIMULATION, [BRAKE], 10, 0, 1023, unused=6),
                     numbers(SIMULATION, [ACCELERATOR], 10, 0, 1023, unused=6), XBOX_HAT, numbers(BUTTON, range(1, 16), 1, 0, 1, unused=1),
                     numbers(CONSUMER, [0xB2], 1, 0, 1, unused=7), RUMBLE)
XBOX_WIRED = gamepad(item(REPORT, 0x20) + bytes_of(63, 0x20), item(REPORT, 5) + bytes_of(63, 0x05, OUTPUT))
SWITCH_PRO = gamepad(item(REPORT, 0x21) + bytes_of(48, 0x21), item(REPORT, 0x30) + bytes_of(48, 0x30),
                     item(REPORT, 0x3F) + numbers(BUTTON, range(1, 17), 1, 0, 1) + numbers(GENERIC, [HAT], 4, 0, 7, unused=4, none=True)
                     + numbers(GENERIC, [X, Y, Z, RZ], 16, 0, 65535),
                     *(item(REPORT, number) + bytes_of(48, number, OUTPUT) for number in (0x01, 0x10, 0x11, 0x12)))
# The plain layout, two sticks and two triggers in the order of their usages, 14 buttons.
UNKNOWN = gamepad(item(REPORT, 1) + numbers(GENERIC, [X, Y, Z, RX, RY, RZ], 8, 0, 255) + numbers(GENERIC, [HAT], 4, 0, 7, unused=4, none=True)
                  + numbers(BUTTON, range(1, 15), 1, 0, 1, unused=2))
UNKNOWN_INPUTS = ([(GENERIC, usage, 8 + 8 * place, 8, 255) for place, usage in enumerate((X, Y, Z, RX, RY, RZ))] + [(GENERIC, HAT, 56, 4, 7)]
                  + [(BUTTON, 1 + place, 64 + place, 1, 1) for place in range(14)])
STICKS, PS_HAT = numbers(GENERIC, [X, Y, Z, RZ], 8, 0, 255), numbers(GENERIC, [HAT], 4, 0, 7, none=True)
PS_SHORT = (item(REPORT, 1) + STICKS + PS_HAT + numbers(BUTTON, range(1, 15), 1, 0, 1) + numbers(VENDOR, [0x20], 6, 0, 63)
            + numbers(GENERIC, [RX, RY], 8, 0, 255))
PS4_USB = gamepad(PS_SHORT + bytes_of(54, 0x21), item(REPORT, 5) + bytes_of(31, 0x22, OUTPUT))
PS4_BLUETOOTH = gamepad(PS_SHORT, item(REPORT, 0x11) + bytes_of(77, 0x31), item(REPORT, 0x19) + bytes_of(546, 0x39),
                        item(REPORT, 0x15) + bytes_of(333, 0x35, OUTPUT))
PS5_USB = gamepad(item(REPORT, 1) + numbers(GENERIC, [X, Y, Z, RZ, RX, RY], 8, 0, 255) + bytes_of(1, 0x20) + PS_HAT
                  + numbers(BUTTON, range(1, 16), 1, 0, 1) + numbers(VENDOR, [0x21], 13, 0, 1) + bytes_of(52, 0x22),
                  item(REPORT, 2) + bytes_of(47, 0x23, OUTPUT))
PS5_BLUETOOTH = gamepad(PS_SHORT, item(REPORT, 0x31) + bytes_of(77, 0x31), item(REPORT, 0x31) + bytes_of(77, 0x32, OUTPUT))

# ---- what each controller sends: sticks from -1 to 1 (up and right positive), triggers from 0 to 1, the
# D-pad's direction in eighths of a turn from up (None: at rest), and the buttons held, by their Xbox names ----


def middle(value, half, top):
    return max(0, min(top, round(half + value * half)))


def bits(held, places):
    return sum(1 << places[name] for name in held)


def order(*names):
    return {name: place for place, name in enumerate(names) if name}


def xbox_older(lx=0, ly=0, rx=0, ry=0, lt=0, rt=0, hat=None, held=()):
    sticks = [middle(v, 32768, 65535) for v in (lx, -ly, rx, -ry)]
    return struct.pack('<B6HBH', 1, *sticks, round(lt * 1023), round(rt * 1023), 0 if hat is None else hat + 1,
                       bits(held, order('A', 'B', 'X', 'Y', 'LB', 'RB', 'View', 'Menu', 'LS', 'RS')))


def xbox_newer(lx=0, ly=0, rx=0, ry=0, lt=0, rt=0, hat=None, held=()):
    sticks = [middle(v, 32768, 65535) for v in (lx, -ly, rx, -ry)]
    return struct.pack('<B6HBHB', 1, *sticks, round(lt * 1023), round(rt * 1023), 0 if hat is None else hat + 1,
                       bits(held, order('A', 'B', '', 'X', 'Y', '', 'LB', 'RB', '', '', 'View', 'Menu', '', 'LS', 'RS')), 0)


def dpad(hat):
    """Up, right, down, left."""
    return [hat is not None and hat in near for near in ((7, 0, 1), (1, 2, 3), (3, 4, 5), (5, 6, 7))]


def xbox_wired(lx=0, ly=0, rx=0, ry=0, lt=0, rt=0, hat=None, held=()):
    up, right, down, left = dpad(hat)
    first = bits(held & {'Menu', 'View', 'A', 'B', 'X', 'Y'}, {'Menu': 2, 'View': 3, 'A': 4, 'B': 5, 'X': 6, 'Y': 7})
    second = up | down << 1 | left << 2 | right << 3 | bits(held & {'LB', 'RB', 'LS', 'RS'}, {'LB': 4, 'RB': 5, 'LS': 6, 'RS': 7})
    return struct.pack('<6B2H4h', 0x20, 0, 1, 14, first, second, round(lt * 1023), round(rt * 1023), *(round(v * 32767) for v in (lx, ly, rx, ry)))


def xbox_360(lx=0, ly=0, rx=0, ry=0, lt=0, rt=0, hat=None, held=()):
    """The wired Xbox 360 protocol's own report: XInput's state, up positive."""
    buttons = sum(XINPUT[name] for name in held) | (HATS[hat] if hat is not None else 0)
    return struct.pack('<BBHBB4h', 0, 20, buttons, round(lt * 255), round(rt * 255), *(round(v * 32767) for v in (lx, ly, rx, ry))) + bytes(6)


def switch_pro(lx=0, ly=0, rx=0, ry=0, lt=0, rt=0, hat=None, held=()):
    """Its full report, which SDL asks for: up is positive here, twelve bits a number."""
    up, right, down, left = dpad(hat)
    right_side = bits(held & {'Y', 'X', 'B', 'A', 'RB'}, {'Y': 0, 'X': 1, 'B': 2, 'A': 3, 'RB': 6}) | (rt > 0.5) << 7
    both = bits(held & {'View', 'Menu', 'RS', 'LS'}, {'View': 0, 'Menu': 1, 'RS': 2, 'LS': 3})
    left_side = down | up << 1 | right << 2 | left << 3 | ('LB' in held) << 6 | (lt > 0.5) << 7
    sticks = b''.join((round(2048 + x * 1536) | round(2048 + y * 1536) << 12).to_bytes(3, 'little') for x, y in ((lx, ly), (rx, ry)))
    return bytes([0x30, 0, 0x8E, right_side, both, left_side]) + sticks + bytes(37)


PS_BUTTONS = order('X', 'A', 'B', 'Y', 'LB', 'RB', 'L2', 'R2', 'View', 'Menu', 'LS', 'RS')


def playstation(lx, ly, rx, ry, lt, rt, hat, held):
    """The four sticks, the three bytes with the D-pad and buttons, the two triggers."""
    held = held | ({'L2'} if lt else set()) | ({'R2'} if rt else set())
    buttons = (8 if hat is None else hat) | bits(held, PS_BUTTONS) << 4
    return bytes(middle(v, 128, 255) for v in (lx, -ly, rx, -ry)), buttons.to_bytes(3, 'little'), bytes([round(lt * 255), round(rt * 255)])


def ps4_usb(lx=0, ly=0, rx=0, ry=0, lt=0, rt=0, hat=None, held=()):
    sticks, buttons, triggers = playstation(lx, ly, rx, ry, lt, rt, hat, held)
    return b'\x01' + sticks + buttons + triggers + bytes(54)


def ps_short(**pose):
    """What both send over Bluetooth until a program asks for more."""
    return ps4_usb(**pose)[:10]


def ps4_long(**pose):
    return b'\x11\xc0\x00' + ps4_usb(**pose)[1:] + bytes(12)


def ps5_usb(lx=0, ly=0, rx=0, ry=0, lt=0, rt=0, hat=None, held=()):
    sticks, buttons, triggers = playstation(lx, ly, rx, ry, lt, rt, hat, held)
    return b'\x01' + sticks + triggers + b'\x00' + buttons + bytes(53)


def ps5_long(**pose):
    return b'\x31\x01' + ps5_usb(**pose)[1:] + bytes(13)


def unknown(lx=0, ly=0, rx=0, ry=0, lt=0, rt=0, hat=None, held=()):
    left, right = [[middle(v, 128, 255) for v in stick] for stick in ((lx, -ly), (rx, -ry))]
    return struct.pack('<8BH', 1, *left, round(lt * 255), *right, round(rt * 255), 8 if hat is None else hat,
                       bits(held, order('A', 'B', 'X', 'Y', 'LB', 'RB', 'View', 'Menu', 'LS', 'RS')))


class Pad:
    """INPUTS: its inputs as SDL lists them, for a pad that SDL doesn't know (fakepad.c, elements.txt)."""

    def __init__(self, identity, descriptor, report, found, rumbles=False, inputs=()):
        self.identity, self.descriptor, self.report, self.found, self.rumbles, self.inputs = identity, descriptor, report, found, rumbles, inputs


PADS = {
    'xbox-one-s-bluetooth': Pad('45e|2e0|903|Bluetooth|64|Xbox Wireless Controller|Microsoft|0c1d2e3f4a5b', XBOX_OLDER, xbox_older, 'slot 0', True),
    'xbox-series-bluetooth': Pad('45e|b13|509|Bluetooth Low Energy|64|Xbox Wireless Controller|Microsoft|0c1d2e3f4a5c', XBOX_NEWER, xbox_newer, 'slot 0', True),
    # Newer firmware on a One S controller: a product number Wine's own list of Xbox controllers lacks.
    'xbox-one-newer-bluetooth': Pad('45e|b20|511|Bluetooth Low Energy|64|Xbox Wireless Controller|Microsoft|0c1d2e3f4a5e', XBOX_NEWER, xbox_newer, 'slot 0', True),
    # Another maker's, as an Xbox controller (8BitDo's and GuliKit's have the older layout).
    'other-xbox-bluetooth': Pad('45e|2e0|903|Bluetooth|64|8BitDo SN30 Pro|8BitDo|0c1d2e3f4a5d', XBOX_OLDER, xbox_older, 'slot 0', True),
    'xbox-series-usb': Pad('45e|b12|509|USB|64|Controller|Microsoft|3039373132333332', XBOX_WIRED, xbox_wired, 'slot 0'),
    'other-xbox-360-usb': Pad('2dc8|3106|114|Xbox 360|20|8BitDo Ultimate Wired Controller|8BitDo|', b'', xbox_360, 'slot 0'),
    'switch-pro-bluetooth': Pad('57e|2009|1|Bluetooth|49|Pro Controller|Nintendo|a1b2c3d4e5f8', SWITCH_PRO, switch_pro, 'slot 0'),
    'unknown-bluetooth': Pad('1209|1|100|Bluetooth|64|Gamepad|Nobody|0c1d2e3f4a60', UNKNOWN, unknown, 'slot 0', inputs=UNKNOWN_INPUTS),
    'ps4-usb': Pad('54c|9cc|100|USB|64|Wireless Controller|Sony Interactive Entertainment|', PS4_USB, ps4_usb, 'pad ps4 usb'),
    'ps4-bluetooth': Pad('54c|9cc|100|Bluetooth|547|DUALSHOCK 4 Wireless Controller|Sony|a1b2c3d4e5f6', PS4_BLUETOOTH, ps_short, 'pad ps4 bluetooth'),
    'ps4-bluetooth-long': Pad('54c|9cc|100|Bluetooth|547|DUALSHOCK 4 Wireless Controller|Sony|a1b2c3d4e5f6', PS4_BLUETOOTH, ps4_long, 'pad ps4 bluetooth'),
    'ps5-usb': Pad('54c|ce6|100|USB|64|DualSense Wireless Controller|Sony Interactive Entertainment|', PS5_USB, ps5_usb, 'pad ps5 usb'),
    'ps5-bluetooth': Pad('54c|ce6|100|Bluetooth|78|DualSense Wireless Controller|Sony|a1b2c3d4e5f7', PS5_BLUETOOTH, ps_short, 'pad ps5 bluetooth'),
    'ps5-bluetooth-long': Pad('54c|ce6|100|Bluetooth|78|DualSense Wireless Controller|Sony|a1b2c3d4e5f7', PS5_BLUETOOTH, ps5_long, 'pad ps5 bluetooth'),
}
AS_PLAIN_HID, LATE = 'known to Windows as plain HID before', 'new to Windows while the game runs'
XINPUT = {'A': 0x1000, 'B': 0x2000, 'X': 0x4000, 'Y': 0x8000, 'LB': 0x0100, 'RB': 0x0200, 'View': 0x0020, 'Menu': 0x0010, 'LS': 0x0040, 'RS': 0x0080}
HATS = (0x1, 0x9, 0x8, 0xA, 0x2, 0x6, 0x4, 0x5)
POSES = ([(f'{side} stick {way}', {axis: value}) for side, x, y in (('left', 'lx', 'ly'), ('right', 'rx', 'ry'))
          for way, axis, value in (('up', y, 1), ('down', y, -1), ('right', x, 1), ('left', x, -1))]
         + [('left trigger', {'lt': 1}), ('right trigger', {'rt': 1})]
         + [(f'D-pad {way}', {'hat': hat}) for way, hat in (('up', 0), ('up and right', 1), ('right', 2), ('down', 4), ('left', 6))]
         + [(name, {'held': {name}}) for name in XINPUT])


def wrong(state, pose):
    """What a state line has that POSE doesn't, or None. Sticks and triggers may be a little off."""
    if not state:
        return 'it is gone'
    names = ('buttons', 'left trigger', 'right trigger', 'left stick across', 'left stick up', 'right stick across', 'right stick up')
    got = [int(state[0], 16), *map(int, state[1:])]
    buttons = sum(XINPUT[name] for name in pose.get('held', ())) | (HATS[pose['hat']] if 'hat' in pose else 0)
    want = [buttons] + [255 * pose.get(name, 0) for name in ('lt', 'rt')] + [32767 * pose.get(name, 0) for name in ('lx', 'ly', 'rx', 'ry')]
    off = [f'{name} {g:04x}, not {w:04x}' if name == 'buttons' else f'{name} {g}, not {w}'
           for name, g, w, room in zip(names, got, want, (0, 3, 3, 1500, 1500, 1500, 1500)) if abs(g - w) > room]
    return ', '.join(off) or None


def run(*arguments, **options):
    return subprocess.run([str(a) for a in arguments], check=True, capture_output=True, text=True, **options)


class Engine:
    """A copy of an engine with the simulated controller in place of the Mac's, and a Windows folder for each controller."""

    def __init__(self, folder, work, programs):
        self.name, self.work, self.programs = folder.name, work / folder.name, programs
        self.engine = self.work / 'engine'
        self.work.mkdir(parents=True)
        self.copy(folder, self.engine)
        winebus = next(self.engine.glob('lib/wine/*-unix/winebus.so'))
        sdl = next(path for path in (winebus.parent / 'libSDL2-2.0.0.dylib', self.engine / 'lib/libSDL2-2.0.0.dylib') if path.exists())
        for path in (winebus, sdl):
            fake = path.parent / 'libFakePad.dylib'
            shutil.copy(programs / 'libFakePad.dylib', fake)
            run('install_name_tool', '-change', IOKIT, '@loader_path/libFakePad.dylib', path)
            for changed in (fake, path):
                run('codesign', '--force', '--sign', '-', changed)
        self.base = self.work / 'windows'
        self.base.mkdir()
        run(self.engine / 'bin/wine', 'wineboot.exe', '-u', env=self.environment(self.base), timeout=300)
        run(self.engine / 'bin/wineserver', '-w', env=self.environment(self.base), timeout=120)

    @staticmethod
    def copy(source, target):
        """A clone where the disk can make one (APFS, one volume), else a copy."""
        if subprocess.run(['cp', '-c', '-R', str(source), str(target)], capture_output=True).returncode:
            shutil.rmtree(target, ignore_errors=True)
            run('cp', '-R', source, target)

    def environment(self, prefix, pad=None):
        return {'PATH': '/usr/bin:/bin:/usr/sbin:/sbin', 'HOME': str(self.work), 'USER': 'player', 'TMPDIR': str(self.work), 'WINEPREFIX': str(prefix),
                'WINEARCH': 'win64', 'WINESERVER': str(self.engine / 'bin/wineserver'), 'WINELOADER': str(self.engine / 'bin/wine'), 'WINEDEBUG': '-all',
                'WINEDLLOVERRIDES': 'mscoree,mshtml=;winemac.drv=d', 'FAKE_PAD': str(pad or self.work / 'none')}

    def problems(self, name, how=''):
        """What is wrong with this controller on this engine; empty when nothing is. HOW: AS_PLAIN_HID or LATE."""
        pad = PADS[name]
        label = name + ('-first-plain' if how == AS_PLAIN_HID else '-late' if how == LATE else '')
        prefix, folder = self.work / f'windows-{label}', self.work / f'pad-{label}'
        self.copy(self.base, prefix)
        folder.mkdir()
        (folder / 'pad.txt').write_text(pad.identity + '\n')
        (folder / 'desc.bin').write_bytes(pad.descriptor)
        if pad.inputs:
            (folder / 'elements.txt').write_text(''.join('%x|%x|%d|%d|%d\n' % entry for entry in pad.inputs))
        self.send(folder, pad)
        env, wine, server = self.environment(prefix, folder), self.engine / 'bin/wine', self.engine / 'bin/wineserver'
        try:
            if how == AS_PLAIN_HID:
                # As 2.0 and 2.1 did by themselves: Windows gets the raw copy, and keeps a record of it as plain HID.
                key = rf'{WINEBUS}\{int(pad.identity.split("|")[0], 16):04X}'
                run(wine, 'reg.exe', 'add', key, '/v', 'Hidraw', '/t', 'REG_DWORD', '/d', '1', '/f', env=env, timeout=120)
                self.end(server, env)
                with Check(wine, self.programs, env) as check:
                    if check.found(12):
                        return ['the raw copy was found as an Xbox controller, so this tries nothing']
                self.end(server, env)
                run(wine, 'reg.exe', 'delete', key, '/f', env=env, timeout=120)
                self.end(server, env)
            off = folder / 'off'
            if how == LATE:
                off.touch()
            with Check(wine, self.programs, env) as check:
                if how == LATE:
                    if check.found(12):
                        return ['found while it was off, so this tries nothing']
                    off.unlink()
                if not check.found(40):
                    return ['not found']
                found = self.tried(check, folder, pad)
                if pad.descriptor and not found:
                    off.touch()
                    if not check.gone(20):
                        found.append('still there after it was switched off')
                    off.unlink()
                    if not check.found(20):
                        found.append('not found again after it was switched off and on')
                    else:
                        found += [f'switched off and on, {problem}' for problem in self.tried(check, folder, pad)]
            if pad.rumbles and not how:
                run(wine, self.programs / 'probe.exe', '1', 'rumble', env=env, timeout=120)
                log = (folder / 'log.txt').read_text().splitlines()
                # report 3: which motors, how strong each is (0 to 100), for how long
                if not any(line.startswith('SDL wrote report 3,') and any(int(b, 16) for b in line.split(':')[1].split()[2:6]) for line in log):
                    found.append('rumble never reached it')
            return found
        finally:
            self.end(server, env)
            # Wine's server keeps a folder in /tmp for each Windows folder it served, by the folder's own number.
            shutil.rmtree('/tmp/.wine-%d/server-%x-%x' % (os.getuid(), prefix.stat().st_dev, prefix.stat().st_ino), ignore_errors=True)
            shutil.rmtree(prefix, ignore_errors=True)

    def tried(self, check, folder, pad):
        """What is wrong with its name, a button, a trigger or a direction."""
        found = [] if check.name == pad.found else [f'found as "{check.name}", not "{pad.found}"']
        if pad.report is switch_pro:
            # Its triggers are buttons. SDL sends nothing for the first press of each: it only learns there
            # that they move (SDL_PrivateJoystickAxis), on every engine and with a real one too.
            self.send(folder, pad, lt=1, rt=1)
            time.sleep(0.3)
        for what, pose in POSES:
            self.send(folder, pad)
            if problem := check.settles({}):
                found.append(f'let go before {what}: {problem}')
            self.send(folder, pad, **pose)
            if problem := check.settles(pose):
                found.append(f'{what}: {problem}')
        self.send(folder, pad)
        return found

    @staticmethod
    def end(server, env):
        subprocess.run([str(server), '-k'], env=env, capture_output=True, timeout=60)
        subprocess.run([str(server), '-w'], env=env, capture_output=True, timeout=60)

    @staticmethod
    def send(folder, pad, **pose):
        new = folder / 'report.new'
        new.write_bytes(pad.report(**{'held': set(), **pose}))
        new.replace(folder / 'report.bin')


class Check:
    """The controller check, running: the controller it is about now, and the state it printed last."""

    def __init__(self, wine, programs, env):
        self.process = subprocess.Popen([str(wine), str(programs / 'controller_check.exe')], env=env, stdin=subprocess.DEVNULL,
                                        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
        self.name, self.state = None, None
        threading.Thread(target=self.read, daemon=True).start()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.process.terminate()

    def read(self):
        for line in self.process.stdout:
            words = line.split()
            if words and words[0] in ('slot', 'pad'):
                self.name = line.strip()
            elif words == ['lost']:
                self.name, self.state = None, None
            elif len(words) == 8 and words[0] == 'state':
                self.state = words[1:]

    def found(self, seconds):
        until = time.monotonic() + seconds
        while time.monotonic() < until and not (self.name and self.state):
            time.sleep(0.05)
        return self.name is not None

    def gone(self, seconds):
        until = time.monotonic() + seconds
        while time.monotonic() < until and self.name:
            time.sleep(0.05)
        return self.name is None

    def settles(self, pose):
        """None once the state is POSE's; what is wrong with it if it still isn't after a second and a half."""
        until = time.monotonic() + 1.5
        while (problem := wrong(self.state, pose)) and time.monotonic() < until:
            time.sleep(0.01)
        return problem


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('engines', nargs='+', type=Path, help='engine folders (the one with bin/wine)')
    parser.add_argument('--only', action='append', choices=sorted(PADS), help='only this controller; repeat for more')
    parser.add_argument('--check-program', type=Path, help="a controller_check.exe to use, for instance the app's; built from scripts/ otherwise")
    parser.add_argument('--jobs', type=int, default=4)
    args = parser.parse_args()
    failed = 0
    with tempfile.TemporaryDirectory(prefix='recall-pads-', dir=os.environ.get('TMPDIR')) as work:
        work = Path(work).resolve()
        programs = work / 'programs'
        programs.mkdir()
        run('/usr/bin/clang', '-dynamiclib', '-arch', 'arm64', '-arch', 'x86_64', '-mmacosx-version-min=15.0', '-O1', '-w', HERE / 'fakepad.c',
            '-install_name', '@loader_path/libFakePad.dylib', '-Wl,-reexport_framework,IOKit', '-framework', 'CoreFoundation', '-o', programs / 'libFakePad.dylib',
            env=dict(os.environ, TMPDIR=str(work)))  # clang leaves empty folders there
        run(MINGW, '-O2', '-Wall', HERE / 'probe.c', '-lsetupapi', '-lhid', '-lxinput1_4', '-o', programs / 'probe.exe')
        if args.check_program:
            shutil.copy(args.check_program, programs / 'controller_check.exe')
        else:
            run(MINGW, '-O2', '-Wall', ROOT / 'scripts/controller_check.c', '-lxinput1_4', '-lsetupapi', '-lhid', '-o', programs / 'controller_check.exe')
        for folder in args.engines:
            print(f'== {folder.resolve().name}', flush=True)
            engine = Engine(folder.resolve(), work, programs)
            tries = [(name, '') for name in args.only or PADS]
            tries += [(name, LATE) for name in ('xbox-series-bluetooth', 'switch-pro-bluetooth', 'ps5-bluetooth') if name in (args.only or PADS)]
            # The one kind that was left without a driver for Xbox controllers.
            tries += [(name, AS_PLAIN_HID) for name in ('xbox-one-newer-bluetooth',) if name in (args.only or PADS)]
            with ThreadPoolExecutor(args.jobs) as pool:
                for (name, how), found in zip(tries, pool.map(lambda t: engine.problems(*t), tries)):
                    failed += bool(found)
                    print(('FAILED ' if found else 'ok     ') + name + (f', {how}' if how else ''), flush=True)
                    for problem in found[:12]:
                        print('         ' + problem)
                    if len(found) > 12:
                        print(f'         and {len(found) - 12} more')
            shutil.rmtree(engine.work, ignore_errors=True)
    raise SystemExit(bool(failed))


if __name__ == '__main__':
    main()

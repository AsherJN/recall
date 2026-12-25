#!/usr/bin/env python3
"""Build the native Wine components that v1.0 changes in the Phase 2 runtime.

  build_wine_native.py wineserver|ntdll|win32u|winemac|winebus|mmdevapi|winecoreaudio|...|media|speech|xinput [--base]

Developer tool only. Compiles a component from its experiment tree with the exact
compiler and linker commands recorded in the Phase 2 Wine Makefile, applies the
assemble_portable_runtime.py strip and rpath treatment and signs the result ad hoc. It
never modifies the Phase 2 tree, the runtime archive or an installed runtime; replay
engines take the result with `replay.py variant --wineserver/--ntdll/--win32u/--winemac`.

--base builds the unmodified sources through the same steps, as the control for
experiments, and requires the result to match the Phase 2 link output and the shipped
file (Developer ID signature removed) byte for byte apart from LC_UUID, which ld64
derives from its inputs, including where the object files were.

Experiments (each tree is a git repository whose first commit is the unmodified source):
  wineserver  runtime/source/wine-server (wine-v1's server/, identical to Phase 2's).
              The periodic registry save is written by a forked copy of the server, so
              client requests no longer wait ~0.1 s every 30 s while system.reg is
              written; WINESERVER_REGISTRY_LOG=<file> logs changes to saved keys.
  ntdll       runtime/source/wine-ntdll (the Phase 2 tree's dlls/ntdll, which carries
              wine-portable-directory-boolean.patch). A DLL's Unix library is loaded
              without holding virtual_mutex. WINE_SYSCALL_LOG=<file> writes, every 100 ms,
              the busiest Windows system calls, BSD/Mach call counts, page faults, signal
              and fault counters, virtual_mutex waits and holds, the busiest threads and
              rare calls, plus a line per slow call; WINE_IO_ERROR_LOG=<file> logs failed
              file reads. Under msync a thread's alert index is not a descriptor: Wine closed
              it at thread exit, shutting whichever file had that number (Overwatch's game
              archives, #40/#50); it no longer does (tests/thread_exit/run.py).
  win32u      runtime/source/wine-win32u (the Phase 2 tree's dlls/win32u).
              WINE_DISPLAY_LOG=<file> logs every display-device update: forced or not,
              why, from where, and how long it took.
              A font's instance id that outlives the font is refused (1.6.7): a freed
              entry of the font handle table links the free list, and win32u took it for
              a font, so NtGdiGetFontFileData faulted with the font lock held and the lock
              was never released. Wine's DirectWrite keeps such ids for fonts a program
              loads from memory; Battle.net froze on every game's Install (#80, #81;
              tests/font_handles/run.py).
  winebus     runtime/source/wine-controllers (the Phase 2 tree's dlls/winebus.sys and the XInput
              DLLs), compiled with SDL2 (1.2). Wine's configure did not find SDL2's headers,
              so the shipped controller bus has no SDL support: winebus passes PlayStation
              pads through as raw HID and leaves every other pad to SDL, so Xbox pads gave no
              input at all. bus_sdl.c gets the defines configure would have written
              (HAVE_SDL_H, SONAME_LIBSDL2 as @rpath/libSDL2-2.0.0.dylib) and the headers of
              the SDL2 that build_portable_dependencies.py builds; the manifest records that
              SDL2 library, which the runtime must ship beside this file. Through 1.6 the
              sources were unmodified. From 1.7 (PR #89, @Seglats) CrossOver's Xbox 360 bus
              (bus_xbox360.c), which switched itself off on macOS 15 and later, runs there too
              and takes any pad with an Xbox 360 wired interface (USB class 255, subclass 93,
              protocol 1), not only Microsoft's: third-party pads in XInput mode (8BitDo's and
              many others) are not HID devices, so neither macOS nor SDL sees them. Microsoft's
              own pads stay with SDL. The pad is a standard winebus gamepad, as bus_sdl.c's
              controllers are; only its input reports reach the game; its interrupt pipes are
              looked up. The bus watches for that interface, not for every USB device (it asked
              each device on the Mac for three string descriptors before looking for a pad), and
              starting a pad cannot hold the thread that starts every device.
  xinput      runtime/source/wine-controllers' dlls/xinput1_3/main.c, which xinput1_1, 1_2, 1_3,
              1_4 and xinputuap all compile; "xinput" builds the five DLLs in both
              architectures (xinput9_1_0, the one Overwatch names, forwards to xinput1_4).
              A game that asks about an empty slot now has XInput look for a new controller
              when the device classes changed since it last looked (PR #89, @Seglats, 1.7):
              Wine's XInput learns of one from a device notification that arrives just after
              the WM_DEVICECHANGE broadcast games react to, so a game that checks empty slots
              once per broadcast missed a controller switched on while it ran.
  winemac     runtime/source/wine-winemac (the shipped mouselook driver, i.e.
              runtime/source/wine-mouselook). macOS re-announces the game as active on
              every left click; the driver re-synchronised Wine's display list each
              time (~16 ms on the game's main thread). It now does so only after the
              application had actually resigned active. The fullscreen canvas keeps its
              letterbox bars black, caps its drawable at the screen's own pixels, and
              answers the game's window moves with the canvas frame, so Wine's window stays
              where the canvas draws it (cursor clipping and pointer positions depend on it).
              Raw input and key presses have variants (WINEMAC_INPUT_VARIANT). Recall's
              launch settings choose "precise" from 1.5.0: mouse buttons come from GCMouse
              in order with its motion, pointer events stand in at GCMouse's scale while it
              is silent, and its handlers are set again when macOS replaces or drops them.
              Without the variable the driver keeps Recall 1.4's behaviour; "classic"
              (1.6, Settings › General › Mouse, Classic) keeps it with the stand-in and
              re-arming. WINEMAC_RAW_SOURCE=hid (1.6, Mouse, High-precision) has raw input
              read the mouse's own reports through IOHID instead of GCMouse, with the app's
              Input Monitoring permission, while macOS still gives the process mouse input
              (movement it is late to confirm waits for it up to 0.5 s, 1.6.1); GCMouse's
              input is then only counted. Korean and other input methods get the
              key after the window's input context is made current (PR #41, @sookcha).
              A keyboard layout chosen while the game runs reaches it (macOS's notice of a
              new selection, and becoming active, without a current input context); keys
              held across the switch are released (#46, 1.6.2).
              While the player is away from the game in fullscreen its window stays
              fullscreen: the game's request to leave it and its minimize are held, and a
              return restores the game and makes it the foreground window, without the
              fullscreen and Dock animations; the exit is applied 3 s after the return if
              the game has not asked for fullscreen again. Coming back re-synchronises the
              display list only when the displays changed while the player was away (PR #53,
              @Seglats, 1.6.3): the re-sync had the game's window thread force a display-device
              rebuild and wait, untimed, for explorer's desktop window to answer
              WM_DISPLAYCHANGE (no broadcast); every return paused drawing ~0.27 s (0.09 s
              without it), and on Seglats's Mac about one return in seven drew nothing for
              8-13 s. WINEMAC_APPKIT_UPDATE_CYCLE=0 turns AppKit's display-synchronized
              event loop off (PR #73, @Seglats, 1.6.4; Recall's experimental Faster key
              response, off by default): Wine is built with the macOS 26.5 SDK, so AppKit
              hands key presses, clicks and pointer motion over once per display refresh;
              the driver then registers NSApplicationUpdateCycleEnabled=NO before
              NSApplication starts. Keys reached the main thread 0.85-3 ms sooner at 144 Hz,
              but every pointer event does too: a 4,000 Hz pointer in the game's menus cost
              the main thread 517 ms a second instead of 43. The input statistics time each
              key event from the keyboard to the main thread (key_delays_ms) and say which
              loop it was (appkit_update_cycle). A minimize asked for while the
              window does leave fullscreen in the background waits for the animation to
              end (macOS brought the window back when it ended), at most 3 s, and a window
              minimized for Wine but still on screen is restored when it becomes key
              (REC-55, 1.6). Diablo III (`Diablo III64.exe` only) asks for exclusive
              fullscreen before macOS first activates it; the driver now applies that
              first mode at once instead of reporting success and waiting for the first
              click, which shrank or cropped its 4K picture (PR #79, @keeneye7, 1.6.5).
              After its first activation it defers background requests as before.
              PR #89 (@Seglats, 1.7): a screen-parameter notice that changes nothing Wine's
              display list holds (a MacBook display's EDR headroom steps 10-20 times a second
              while its brightness adapts) no longer rebuilds the display devices; the
              presentation options are left alone while the application is inactive (changing
              them from the background brought the game to the front again 20-30 ms after a
              Cmd-Tab). WINEMAC_KEY_SOURCE=hid (Recall's Faster key response, with Input
              Monitoring) reads keys from IOHIDManager on its own queue and drops AppKit's copy
              of each; the two copies are paired by when the keyboard sent the key, and the top
              row, a key with fn or Command held and a key macOS has as an enabled shortcut stay
              with AppKit (tests/test_hid_keys.py). WINEMAC_GAME_SHORTCUTS="ctrl+space,ctrl+up"
              (Recall's Key combos) switches the macOS shortcuts with those combinations off in
              WindowServer while a Wine program is frontmost and back on when it resigns; what a
              process switched off is recorded under WINEMAC_GAME_SHORTCUTS_RECORD, and the next
              Wine process to become active, or the worker, switches back on what a gone process
              left off.
  mmdevapi    runtime/source/wine-audio (the Phase 2 tree's dlls/mmdevapi and
  winecoreaudio dlls/winecoreaudio.drv; one patch for both, 1.6). Wine listed the Mac's sound
              devices once, when a program started, so headphones connected later never
              reached the game. The Mac driver now watches Core Audio's device list and
              defaults; mmdevapi lists the devices again and tells programs what changed, as
              Windows does (device added, state changed, default changed). The default
              microphone stays the Mac's own while a Bluetooth headset is the default one
              (portable_voice.h's launch rule, kept during play). mmdevapi.dll is a PE file:
              built with the Makefile's LLVM-MinGW commands and stripped of debug information
              as the assembler strips it, not signed.
              Headphone surround (PR #89, @Seglats, 1.7): with WINE_HEADPHONE_SURROUND=1 a
              stereo output that is headphones (marked in WINE_HEADPHONE_OUTPUTS, or detected
              from macOS) is offered as 7.1, and the driver renders each speaker channel for
              the two ears through the filters in WINE_HEADPHONE_SURROUND_FILTERS (MIT's KEMAR
              head responses, baked by scripts/surround_preview.c) with a short reverb tail;
              without a readable, in-range filter file it stays off. A device with more than
              two channels is a surround setup only when macOS names its speakers: eight
              unnamed channels were offered as 7.1, so a studio interface's line outputs got
              the game's centre, bass and surround channels (#91); such a device is now offered
              as stereo, which the output unit plays on its preferred stereo pair.
              WINE_SPEAKER_SETUP=stereo offers stereo everywhere and turns headphone surround
              off; =surround counts unnamed channels as speakers, as before
              (tests/audio_devices/run.py, --loopback for where the sound lands).
  media       runtime/source/wine-media (the Phase 2 tree's dlls/mfreadwrite, dlls/mfh264enc and
              loader/wine.inf.in, plus the new dlls/winemacmf; one patch, 1.6.4). Programs save
              MP4 files through Media Foundation's sink writer, which needs an H.264 encoder, an AAC
              encoder and an MPEG-4 sink. Wine keeps the first and the last in GStreamer, which the
              engine is built without, and has no AAC encoder. winemacmf.dll and its Unix library
              winemacmf.so provide the three: H.264 on VideoToolbox, AAC on AudioToolbox and an
              MPEG-4 writer of its own (mp4_writer.c; until 1.6.6 AVFoundation's writer, which
              could hold a save forever) (mfh264enc.dll and mfmp4srcsnk.dll create its classes, as
              they would winegstreamer's); the sink writer gets the encoder insertion, encoding, draining and
              Finalize it lacked; mfh264enc registers the RGB input the macOS encoder takes; and
              wine.inf registers winemacmf.dll. Overwatch saves its highlights this way (REC-53).
              winemacmf is not in the Phase 2 Makefile: its commands are those of mfh264enc (PE)
              and winedmo and winemac.drv (Unix library), pointed at its sources. "media" builds
              all five files (mfreadwrite, mfh264enc, winemacmf, winemacmf-unix, wine-inf).
  speech      runtime/source/wine-speech (the Phase 2 tree's dlls/msttsengine, dlls/sapi and
              dlls/winmm; two patches, 2.0). Overwatch reads chat aloud through Windows' speech system, but Wine
              has no voice, so its Voice menu offered only "Disabled" (#97, REC-178). msttsengine
              now speaks with the Mac's own voices: its Unix library hands the text to
              recall-speech, a program beside it, because macOS's speech code would otherwise run
              on the game's main thread (scripts/speech_helper.py builds it). Recall registers
              the voices (scripts/portable_speech.h). While more lines wait to be spoken the game
              asks for the voice's status without a pause, which kept a processor busy; sapi now
              lets such a program wait for its answer. Both engines take that patch
              (wine-text-to-speech). wine-speech-status is what later Wine has and this one lacks:
              the two sapi fixes Overwatch needs (Bohdan Tkachenko, Wine 11.10; the game gives a
              voice up when SetPriority fails, and learns from GetStatus that a line has been
              spoken), and winmm's fixed list of sound formats (Giovanni Mascellani, Wine 11.5): the first
              line of a session waited 4 to 5 s while 20 formats were tried on every sound device.
              In the experiment's history the tag "unmodified" is Wine as it was and "upstream" is
              sapi with only Wine's own fixes. "speech" builds all five files (sapi, winmm,
              msttsengine, msttsengine-unix, recall-speech).
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import re
import shutil
import struct
import subprocess

from build_mouselook_driver import (BASE, ENV, LDFLAGS, PHASE2, PRISTINE, ROOT, TREE, expand, links, recipe,
                                    rpaths, run, sha, unsigned_copy, variable, without_linkedit_vmsize)
import speech_helper

ARTIFACT = PHASE2 / 'artifacts/phase2-20260927.1'
COMPONENTS = {
    'wineserver': dict(rule='server/wineserver', directory='server', pristine=PRISTINE,
                       source=ROOT / 'runtime/source/wine-server', archived='bin/wineserver',
                       rpaths=['@loader_path', '@loader_path/../lib', '@loader_path/../lib/wine/x86_64-unix'],
                       patch=ROOT / 'patches/wine-server-registry-save.patch'),
    'ntdll': dict(rule='dlls/ntdll/ntdll.so', directory='dlls/ntdll', pristine=BASE,
                  source=ROOT / 'runtime/source/wine-ntdll', archived='lib/wine/x86_64-unix/ntdll.so',
                  rpaths=['@loader_path', '@loader_path/../..'],
                  patch=ROOT / 'patches/wine-ntdll-syscall-log.patch'),
    'win32u': dict(rule='dlls/win32u/win32u.so', directory='dlls/win32u', pristine=BASE,
                   source=ROOT / 'runtime/source/wine-win32u', archived='lib/wine/x86_64-unix/win32u.so',
                   rpaths=['@loader_path', '@loader_path/../..'],
                   patch=ROOT / 'patches/wine-win32u-display-log.patch'),
    # The shipped driver is the mouselook build, not the Phase 2 tree's link output, so
    # --base checks the packaged file against the shipped one only.
    'winemac': dict(rule='dlls/winemac.drv/winemac.so', directory='dlls/winemac.drv',
                    pristine=ROOT / 'runtime/source/wine-mouselook', raw_check=False,
                    source=ROOT / 'runtime/source/wine-winemac', archived='lib/wine/x86_64-unix/winemac.so',
                    rpaths=['@loader_path', '@loader_path/../..'],
                    patch=ROOT / 'patches/wine-winemac-activation.patch'),
    # Built with SDL2 (see SDL2 below); --base builds the shipped 1.0 file, which had none.
    'winebus': dict(rule='dlls/winebus.sys/winebus.so', directory='dlls/winebus.sys', pristine=BASE,
                    source=ROOT / 'runtime/source/wine-controllers', archived='lib/wine/x86_64-unix/winebus.so',
                    rpaths=['@loader_path', '@loader_path/../..'],
                    patch=ROOT / 'patches/wine-winebus-xinput-any-pad.patch', sdl2=True),
    # One experiment, two files: mmdevapi.dll talks to the driver through mmdevapi/unixlib.h.
    'mmdevapi': dict(rule='dlls/mmdevapi/x86_64-windows/mmdevapi.dll', directory='dlls/mmdevapi', pristine=BASE,
                     source=ROOT / 'runtime/source/wine-audio', archived='lib/wine/x86_64-windows/mmdevapi.dll',
                     pe=True, patch=ROOT / 'patches/wine-audio-devices.patch',
                     patch_directories=['dlls/mmdevapi', 'dlls/winecoreaudio.drv']),
    'winecoreaudio': dict(rule='dlls/winecoreaudio.drv/winecoreaudio.so', directory='dlls/winecoreaudio.drv',
                          pristine=BASE, source=ROOT / 'runtime/source/wine-audio',
                          archived='lib/wine/x86_64-unix/winecoreaudio.so',
                          rpaths=['@loader_path', '@loader_path/../..'],
                          patch=ROOT / 'patches/wine-audio-devices.patch',
                          patch_directories=['dlls/mmdevapi', 'dlls/winecoreaudio.drv']),
    # One experiment, three files: the service manager (services.exe) and its client, sechost.dll,
    # in both architectures (Battle.net's update agent is a 32-bit program).
    'services': dict(rule='programs/services/x86_64-windows/services.exe', directory='programs/services',
                     pristine=BASE, source=ROOT / 'runtime/source/wine-services',
                     archived='lib/wine/x86_64-windows/services.exe', pe=True,
                     patch=ROOT / 'patches/wine-service-security.patch',
                     patch_directories=['dlls/sechost', 'programs/services']),
    'sechost': dict(rule='dlls/sechost/x86_64-windows/sechost.dll', directory='dlls/sechost', pristine=BASE,
                    source=ROOT / 'runtime/source/wine-services', archived='lib/wine/x86_64-windows/sechost.dll',
                    pe=True, patch=ROOT / 'patches/wine-service-security.patch',
                    patch_directories=['dlls/sechost', 'programs/services']),
    'sechost32': dict(rule='dlls/sechost/i386-windows/sechost.dll', directory='dlls/sechost', pristine=BASE,
                      source=ROOT / 'runtime/source/wine-services', archived='lib/wine/i386-windows/sechost.dll',
                      pe=True, patch=ROOT / 'patches/wine-service-security.patch',
                      patch_directories=['dlls/sechost', 'programs/services']),
}
MEDIA_SOURCE = ROOT / 'runtime/source/wine-media'
MEDIA_PATCH = ROOT / 'patches/wine-media-foundation.patch'
MEDIA_DIRECTORIES = ['dlls/mfreadwrite', 'dlls/mfh264enc', 'dlls/winemacmf', 'loader']
COMPONENTS.update({
    'mfreadwrite': dict(rule='dlls/mfreadwrite/x86_64-windows/mfreadwrite.dll', directory='dlls/mfreadwrite',
                        pristine=BASE, source=MEDIA_SOURCE, archived='lib/wine/x86_64-windows/mfreadwrite.dll',
                        pe=True, patch=MEDIA_PATCH, patch_directories=MEDIA_DIRECTORIES),
    'mfh264enc': dict(rule='dlls/mfh264enc/x86_64-windows/mfh264enc.dll', directory='dlls/mfh264enc',
                      pristine=BASE, source=MEDIA_SOURCE, archived='lib/wine/x86_64-windows/mfh264enc.dll',
                      pe=True, patch=MEDIA_PATCH, patch_directories=MEDIA_DIRECTORIES),
    # Not in the Phase 2 Makefile: built from its siblings' commands (synthesize below).
    'winemacmf': dict(synthesized='pe', name='winemacmf.dll', directory='dlls/winemacmf', source=MEDIA_SOURCE,
                      archived=None, pe=True, patch=MEDIA_PATCH, patch_directories=MEDIA_DIRECTORIES),
    'winemacmf-unix': dict(synthesized='unix', name='winemacmf.so', directory='dlls/winemacmf', source=MEDIA_SOURCE,
                           archived=None, rpaths=['@loader_path', '@loader_path/../..'], patch=MEDIA_PATCH,
                           patch_directories=MEDIA_DIRECTORIES),
    'wine-inf': dict(synthesized='inf', name='wine.inf', directory='loader', source=MEDIA_SOURCE,
                     archived='share/wine/wine.inf', patch=MEDIA_PATCH, patch_directories=MEDIA_DIRECTORIES),
})
MEDIA_COMPONENTS = ['mfreadwrite', 'mfh264enc', 'winemacmf', 'winemacmf-unix', 'wine-inf']
# One source file, five DLLs, two architectures: each compiles dlls/xinput1_3/main.c (PARENTSRC).
XINPUT_MODULES = ['xinput1_1', 'xinput1_2', 'xinput1_3', 'xinput1_4', 'xinputuap']
XINPUT_DIRECTORIES = ['dlls/' + module for module in XINPUT_MODULES]
COMPONENTS.update({
    module + suffix: dict(rule=f'dlls/{module}/{arch}-windows/{module}.dll', directory='dlls/' + module,
                          parent='dlls/xinput1_3', pristine=BASE, source=ROOT / 'runtime/source/wine-controllers',
                          archived=f'lib/wine/{arch}-windows/{module}.dll', pe=True,
                          patch=ROOT / 'patches/wine-xinput-hotplug-check.patch',
                          patch_directories=XINPUT_DIRECTORIES)
    for module in XINPUT_MODULES for arch, suffix in (('x86_64', ''), ('i386', '-32'))})
XINPUT_COMPONENTS = [module + suffix for module in XINPUT_MODULES for suffix in ('', '-32')]
# Text to speech: 64-bit only, as Overwatch is. Later Wine's own fixes are one patch (this engine only), Recall's
# changes the other (both engines). sapi has some of each: patch_parts names what a patch holds, by directory and
# the tags its changes lie between in the experiment's history (the last None: up to the tree as it is).
SPEECH_SOURCE = ROOT / 'runtime/source/wine-speech'
SPEECH = dict(pristine=BASE, source=SPEECH_SOURCE, patch=ROOT / 'patches/wine-text-to-speech.patch',
              patch_directories=['dlls/msttsengine', 'dlls/sapi'],
              patch_parts=[('dlls/msttsengine', 'unmodified', None), ('dlls/sapi', 'upstream', None)])
SPEECH_UPSTREAM = dict(patch=ROOT / 'patches/wine-speech-status.patch', patch_directories=['dlls/sapi', 'dlls/winmm'],
                       patch_parts=[('dlls/sapi', 'unmodified', 'upstream'), ('dlls/winmm', 'unmodified', None)])
COMPONENTS.update({
    'winmm': dict({**SPEECH, **SPEECH_UPSTREAM}, rule='dlls/winmm/x86_64-windows/winmm.dll', directory='dlls/winmm',
                  archived='lib/wine/x86_64-windows/winmm.dll', pe=True),
    'sapi': dict(SPEECH, rule='dlls/sapi/x86_64-windows/sapi.dll', directory='dlls/sapi',
                 archived='lib/wine/x86_64-windows/sapi.dll', pe=True),
    'msttsengine': dict(SPEECH, rule='dlls/msttsengine/x86_64-windows/msttsengine.dll', directory='dlls/msttsengine',
                        archived='lib/wine/x86_64-windows/msttsengine.dll', pe=True),
    # New files, as winemacmf's Unix library is.
    'msttsengine-unix': dict(SPEECH, synthesized='unix', name='msttsengine.so', directory='dlls/msttsengine',
                             archived=None, rpaths=['@loader_path', '@loader_path/../..'],
                             unix_sources=['unixlib.c'], frameworks=[]),
    'recall-speech': dict(SPEECH, synthesized='helper', name=speech_helper.NAME, directory='dlls/msttsengine',
                          archived=None, rpaths=[]),
})
SPEECH_COMPONENTS = ['winmm', 'sapi', 'msttsengine', 'msttsengine-unix', 'recall-speech']
GROUPS = {'media': MEDIA_COMPONENTS, 'speech': SPEECH_COMPONENTS, 'xinput': XINPUT_COMPONENTS}
WINEMACMF_PE_SOURCES = ['aac_encoder', 'h264_encoder', 'main', 'mpeg4_sink']
WINEMACMF_UNIX_SOURCES = ['unixlib.c', 'mp4_writer.c', 'macmf_cocoa.m']
WINEMACMF_FRAMEWORKS = ['AudioToolbox', 'CoreMedia', 'CoreVideo', 'VideoToolbox', 'Foundation',
                        'CoreFoundation']
LLVM_STRIP = ROOT / 'runtime/toolchains/llvm-mingw-20251216-ucrt-macos-universal/bin/llvm-strip'
OUT = ROOT / 'runtime/build/wine-native'
SDL2 = {'version': '2.32.10', 'library': PHASE2 / 'clean-deps/lib/libSDL2-2.0.0.dylib',
        'headers': PHASE2 / 'clean-deps/include/SDL2',
        # What Wine's configure writes into config.h once it finds SDL2; the runtime's
        # build rewrites every dlopened library's name to @rpath the same way.
        'flags': ' -DHAVE_SDL_H=1 -DSONAME_LIBSDL2=\'"@rpath/libSDL2-2.0.0.dylib"\''}


def sdl2_identity():
    """The SDL2 build winebus is compiled against: its library and configuration header."""
    return {'version': SDL2['version'], 'library_sha256': sha(SDL2['library']),
            'config_sha256': sha(SDL2['headers'] / 'SDL_config.h')}


def expand_braces(command, makefile):
    """Expand ${name} make variables (server/unicode.o gets -DBINDIR="${bindir}"); expand() handles $(...)."""
    def value(match):
        found = re.search(r'^' + re.escape(match.group(1)) + r' = (.*)$', makefile, re.M)
        if not found:
            raise RuntimeError('Phase 2 Makefile lacks ' + match.group(1))
        return found.group(1)
    for _ in range(10):
        expanded = re.sub(r'\$\{(\w+)\}', value, command)
        if expanded == command:
            return command
        command = expanded
    raise RuntimeError('Make variables nest too deeply in: ' + command)


def expand_cross(command, makefile):
    """Expand the cross compilers' $(x86_64_...) and $(i386_...) variables, which PE rules use and
    expand() doesn't. build_portable_runtime.py passed both CFLAGS on make's command line (it records
    them in .portable-cross-paths): the Makefile's own value would leave build paths in the DLL."""
    def value(match):
        if match.group(1) in ('x86_64_CFLAGS', 'i386_CFLAGS'):
            return (TREE / '.portable-cross-paths').read_text().strip()
        return variable(makefile, match.group(1))
    return re.sub(r'\$\(((?:x86_64|i386)_\w+)\)', value, command)


def without_uuid(data):
    """Mach-O bytes with LC_UUID zeroed."""
    data = bytearray(data)
    magic, _, _, _, ncmds, _, _, _ = struct.unpack_from('<8I', data, 0)
    if magic != 0xfeedfacf:
        raise ValueError('Not a 64-bit Mach-O file')
    offset = 32
    for _ in range(ncmds):
        cmd, size = struct.unpack_from('<2I', data, offset)
        if cmd == 0x1b:
            data[offset + 8:offset + 24] = bytes(16)
        offset += size
    return bytes(data)


def without_pe_timestamps(data):
    """PE bytes with the link time zeroed: lld stamps the COFF header and each debug directory entry."""
    data = bytearray(data)
    pe = struct.unpack_from('<I', data, 0x3c)[0]
    if data[pe:pe + 4] != b'PE\0\0':
        raise ValueError('Not a PE file')
    data[pe + 8:pe + 12] = bytes(4)
    sections, optional = struct.unpack_from('<H', data, pe + 6)[0], struct.unpack_from('<H', data, pe + 20)[0]
    directories = 112 if struct.unpack_from('<H', data, pe + 24)[0] == 0x20b else 96  # PE32+ or PE32
    rva, size = struct.unpack_from('<II', data, pe + 24 + directories + 6 * 8)  # data directory 6: debug
    table = pe + 24 + optional
    for i in range(sections):
        _, vsize, vaddr, rawsize, rawptr = struct.unpack_from('<8sIIII', data, table + 40 * i)
        if vaddr <= rva < vaddr + max(vsize, rawsize):
            offset = rawptr + rva - vaddr
            for entry in range(offset, offset + size, 28):
                data[entry + 4:entry + 8] = bytes(4)
    return bytes(data)


def objects(makefile, rule):
    deps = re.search(r'^' + re.escape(rule) + r':((?:[^\n]*\\\n)*[^\n]*)', makefile, re.M).group(1)
    return re.findall(r'(\S+)\.o\b', deps)


def compile_component(component, source, out, sdl2=False):
    makefile = (TREE / 'Makefile').read_text()
    directory = component['directory']
    objdir = out / 'obj'
    prefix_map = ''
    if source != BASE:
        # Same reproducible-path treatment as the Phase 2 build: no developer paths in the binary.
        prefix_map = ' -ffile-prefix-map=' + str(source) + '=/build/overwatch-2-mac/sources/wine/sources/wine'

    def build(name):
        target = objdir / (name + '.o')
        target.parent.mkdir(parents=True, exist_ok=True)
        command = expand_braces(expand(expand_cross(recipe(makefile, name + '.o'), makefile), target, makefile), makefile)
        # A module whose sources are another's (PARENTSRC) compiles them from that directory.
        for part in filter(None, (directory, component.get('parent'))):
            command = command.replace(str(BASE / part) + '/', str(source / part) + '/')
            command = command.replace('-I' + str(BASE / part) + ' ', '-I' + str(source / part) + ' ')
        if sdl2 and name == directory + '/bus_sdl':
            command += SDL2['flags'] + ' -I' + str(SDL2['headers'])
        result = subprocess.run(command + prefix_map, shell=True, cwd=TREE, env=ENV, capture_output=True, text=True)
        if result.returncode:
            raise RuntimeError(f'{name}.o failed to compile:\n' + result.stderr)
        own = [line for line in result.stderr.splitlines() if 'warning:' in line and 'deprecated' not in line]
        if own and source == component['source']:
            print('\n'.join(own), flush=True)
        return name

    names = objects(makefile, component['rule'])
    with ThreadPoolExecutor(max_workers=6) as pool:
        list(pool.map(build, names))
    raw = out / (Path(component['rule']).name + '.raw')
    link = expand(expand_cross(recipe(makefile, component['rule']), makefile), raw, makefile)
    for name in names:
        link = re.sub(re.escape(name) + r'\.o\b', str(objdir / (name + '.o')), link)
    subprocess.run(link, shell=True, cwd=TREE, env=ENV, check=True)
    return raw


def retarget(command, template, directory, source):
    """A sibling module's Phase 2 command, pointed at DIRECTORY in SOURCE."""
    command = command.replace(str(BASE / template) + '/', str(source / directory) + '/')
    command = command.replace('-I' + str(BASE / template) + ' ', '-I' + str(source / directory) + ' ')
    return command.replace('-I' + template + ' ', '-I' + directory + ' ')


def synthesize(component, source, out):
    """Build a file the Phase 2 Makefile has no rule for, with its siblings' exact commands."""
    makefile = (TREE / 'Makefile').read_text()
    directory = component['directory']
    objdir = out / 'obj'
    objdir.mkdir(parents=True, exist_ok=True)
    prefix_map = ' -ffile-prefix-map=' + str(source) + '=/build/overwatch-2-mac/sources/wine/sources/wine'

    def shell(command, what):
        result = subprocess.run(command, shell=True, cwd=TREE, env=ENV, capture_output=True, text=True)
        if result.returncode:
            raise RuntimeError(f'{what} failed:\n' + result.stderr)
        own = [line for line in result.stderr.splitlines() if 'warning:' in line and 'deprecated' not in line]
        if own:
            print('\n'.join(own), flush=True)

    kind = component['synthesized']
    raw = out / (component['name'] + '.raw')
    if kind == 'helper':
        return speech_helper.build(source, raw, ENV['MACOSX_DEPLOYMENT_TARGET'], prefix_map.strip(), ENV)
    if kind == 'inf':
        command = expand_braces(recipe(makefile, 'loader/wine.inf'), makefile)
        command = command.replace(str(BASE / 'loader/wine.inf.in'), str(source / 'loader/wine.inf.in'))
        command = command.replace('>$@', '>' + str(raw))
        shell(command, 'wine.inf')
        return raw

    if kind == 'pe':
        template = 'dlls/mfh264enc'
        compile_rule = recipe(makefile, template + '/x86_64-windows/mfh264enc.o')
        objects = []
        for name in WINEMACMF_PE_SOURCES:
            target = objdir / (name + '.o')
            command = compile_rule.replace(str(BASE / template / 'mfh264enc.c'), str(source / directory / (name + '.c')))
            command = retarget(expand(expand_cross(command, makefile), target, makefile), template, directory, source)
            command = command.replace('-I' + directory + ' ', '-I' + str(objdir) + ' ')
            shell(command + prefix_map, name + '.o')
            objects.append(str(target))
        res = objdir / 'winemacmf_r.res'
        command = recipe(makefile, template + '/x86_64-windows/mfh264enc_r.res')
        command = command.replace(str(BASE / template / 'mfh264enc.idl'), str(source / directory / 'winemacmf.idl'))
        command = retarget(expand(command, res, makefile), template, directory, source)
        shell(command, 'winemacmf_r.res')
        link = expand(expand_cross(recipe(makefile, template + '/x86_64-windows/mfh264enc.dll'), makefile), raw, makefile)
        link = link.replace(str(BASE / template / 'mfh264enc.spec'), str(source / directory / 'winemacmf.spec'))
        link = link.replace(template + '/x86_64-windows/mfh264enc.o', ' '.join(objects))
        link = link.replace(template + '/x86_64-windows/mfh264enc_r.res', str(res))
        shell(link, 'winemacmf.dll')
        return raw

    objects = []
    for file in component.get('unix_sources', WINEMACMF_UNIX_SOURCES):
        name, suffix = file.rsplit('.', 1)
        template, sample = ('dlls/winemac.drv', 'cocoa_app') if suffix == 'm' else ('dlls/winedmo', 'unixlib')
        target = objdir / (name + '.o')
        command = recipe(makefile, f'{template}/{sample}.o')
        command = command.replace(str(BASE / template / f'{sample}.{suffix}'), str(source / directory / file))
        command = retarget(expand(command, target, makefile), template, directory, source)
        command = command.replace('-I' + directory + ' ', '-I' + str(objdir) + ' ')
        if suffix == 'm':
            command += ' -fobjc-arc'
        shell(command + prefix_map, file)
        objects.append(str(target))
    link = expand(recipe(makefile, 'dlls/winedmo/winedmo.so'), raw, makefile)
    link = link.replace('@rpath/winedmo.so', '@rpath/' + component['name'])
    link = re.sub(r'dlls/winedmo/\w+\.o(?: dlls/winedmo/\w+\.o)*', ' '.join(objects), link, count=1)
    if 'dlls/winedmo/' in link:
        raise RuntimeError(f"winedmo objects remain in {component['name']}'s link: " + link)
    link += ''.join(' -framework ' + name for name in component.get('frameworks', WINEMACMF_FRAMEWORKS))
    shell(link, component['name'])
    return raw


def package(component, raw, final):
    """The assemble_portable_runtime.py treatment, minus Developer ID signing."""
    shutil.copy2(raw, final)
    if component.get('synthesized') == 'inf':
        for value in (str(ROOT), '/Users/'):
            if value.encode() in final.read_bytes():
                raise ValueError('Development path remains in ' + final.name)
        return final
    if component.get('pe'):
        run(LLVM_STRIP, '--strip-debug', final, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for value in (str(ROOT), '/Users/'):
            for encoding in ('utf-8', 'utf-16-le'):
                if value.encode(encoding) in final.read_bytes():
                    raise ValueError('Development path remains in ' + final.name)
        return final
    run('/usr/bin/strip', '-S', '-x', final, stderr=subprocess.DEVNULL)
    for dep in links(final):
        if dep.startswith(('/usr/lib/', '/System/Library/', '@loader_path/', '@rpath/', '@executable_path/')):
            continue
        if Path(dep).name == 'libinotify.dylib':
            run('install_name_tool', '-change', dep, '@rpath/libinotify.dylib', final, stderr=subprocess.DEVNULL)
        else:
            raise ValueError('Unresolved non-system dependency: ' + dep)
    old = rpaths(final)
    for path in old:
        if path not in component['rpaths']:
            run('install_name_tool', '-delete_rpath', path, final, stderr=subprocess.DEVNULL)
    for path in component['rpaths']:
        if path not in old:
            run('install_name_tool', '-add_rpath', path, final, stderr=subprocess.DEVNULL)
    for value in (str(ROOT), '/Users/'):
        if value.encode() in final.read_bytes():
            raise ValueError('Development path remains in ' + final.name)
    return final


def write_patch(component):
    source = component['source']
    def diff(directories, *between):
        return subprocess.run(['git', '-C', str(source), 'diff', '--no-color', '--src-prefix=a/', '--dst-prefix=b/', *between,
                               '--', *directories], capture_output=True, text=True, check=True).stdout
    if 'patch_parts' in component:
        text = ''.join(diff([directory], *filter(None, between)) for directory, *between in component['patch_parts'])
    else:
        first = subprocess.check_output(['git', '-C', str(source), 'rev-list', '--max-parents=0', 'HEAD'], text=True).strip()
        text = diff(component.get('patch_directories', [component['directory']]), first)
    component['patch'].write_text(text)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('component', choices=sorted([*COMPONENTS, *GROUPS]))
    parser.add_argument('--base', action='store_true', help='Reproduce the shipped file from unmodified sources')
    args = parser.parse_args()
    if args.component in GROUPS:
        if args.base and args.component in ('media', 'speech'):
            parser.error(args.component + ' has no --base: some of its files are new')
        for name in GROUPS[args.component]:
            build_one(parser, name, args.base)
        return
    build_one(parser, args.component, args.base)


def build_one(parser, component_name, base_only):
    component = COMPONENTS[component_name]
    synthesized = component.get('synthesized')
    if synthesized and base_only:
        parser.error(component_name + ' has no Phase 2 build to reproduce')
    archived = ARTIFACT / component['archived'] if component['archived'] else None
    shipped_raw = None if synthesized else TREE / component['rule']
    required = [TREE / 'Makefile', component['source'] / component['directory'], Path(ENV['SDKROOT'])]
    if not synthesized:
        required += [BASE / component['directory'], component['pristine'] / component['directory'], shipped_raw]
    if archived:
        required.append(archived)
    for path in required:
        if not path.exists():
            parser.error('Missing Phase 2 build input: ' + str(path))
    name = component['name'] if synthesized else Path(component['rule']).name
    args = argparse.Namespace(component=component_name, base=base_only)
    if args.base:
        out = OUT / args.component / 'base'
        if out.exists():
            shutil.rmtree(out)
        out.mkdir(parents=True)
        raw = compile_component(component, component['pristine'], out)
        final = package(component, raw, out / name)
        if component.get('pe'):
            # PE files aren't signed; lld stamps them with the link time, which differs.
            if without_pe_timestamps(raw.read_bytes()) != without_pe_timestamps(shipped_raw.read_bytes()):
                raise SystemExit(f'Base {name} link output differs from the Phase 2 build (beyond the link time)')
            if without_pe_timestamps(final.read_bytes()) != without_pe_timestamps(archived.read_bytes()):
                raise SystemExit(f'Base {name} differs from the shipped file after packaging (beyond the link time)')
            print(json.dumps({args.component: str(final), 'reproduced': True, 'raw_sha256': sha(raw)}, indent=2))
            return
        if component.get('raw_check', True) and without_uuid(raw.read_bytes()) != without_uuid(shipped_raw.read_bytes()):
            raise SystemExit(f'Base {name} link output differs from the Phase 2 build (beyond LC_UUID)')
        if (without_uuid(without_linkedit_vmsize(final)) !=
                without_uuid(without_linkedit_vmsize(unsigned_copy(archived, out / (name + '.archived-unsigned'))))):
            raise SystemExit(f'Base {name} differs from the shipped file after packaging (beyond LC_UUID)')
        run('/usr/bin/codesign', '--force', '--sign', '-', final, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        print(json.dumps({args.component: str(final), 'reproduced': True, 'raw_sha256': sha(raw)}, indent=2))
        return
    source = component['source']
    if not (source / component['directory']).is_dir():
        parser.error('Experiment sources are missing: ' + str(source / component['directory']))
    if component.get('sdl2'):
        for required in (SDL2['library'], SDL2['headers'] / 'SDL.h'):
            if not required.exists():
                parser.error('Build SDL2 first (build_portable_dependencies.py --only sdl2): missing ' + str(required))
        sdl2 = sdl2_identity()

    def snapshot():
        return {str(p): sha(p) for directory in component.get('patch_directories', [component['directory']])
                for p in (source / directory).rglob('*') if p.is_file()}
    before = snapshot()
    out = OUT / args.component / 'current'
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)
    if synthesized:
        raw = synthesize(component, source, out)
    else:
        raw = compile_component(component, source, out, sdl2=component.get('sdl2', False))
    final = package(component, raw, out / name)
    if not component.get('pe') and synthesized != 'inf':
        run('/usr/bin/codesign', '--force', '--sign', '-', final, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        run('/usr/bin/codesign', '--verify', '--strict', final)
    if before != snapshot():
        raise SystemExit('Sources changed during the build')
    manifest = {'schema': 1, 'component': args.component, 'sha256': sha(final),
                'base_sha256': sha(archived) if archived else None}
    if component['patch']:
        write_patch(component)
        manifest.update(patch=str(component['patch'].relative_to(ROOT)), patch_sha256=sha(component['patch']))
    if component.get('sdl2'):
        if sdl2 != sdl2_identity():
            raise SystemExit('SDL2 changed during the build')
        manifest['sdl2'] = sdl2
    (out / 'manifest.json').write_text(json.dumps(manifest, indent=2) + '\n')
    print(json.dumps({args.component: str(final), 'sha256': manifest['sha256'],
                      'patch': manifest.get('patch'), 'sdl2': manifest.get('sdl2')}, indent=2))


if __name__ == '__main__':
    main()

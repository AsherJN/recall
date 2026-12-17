# Integration patches

## DXMT

These apply to commit `c5dc3a0dfe9108e667da43de871324bd298c9c02` of
[NerRobDog/dxmt](https://github.com/NerRobDog/dxmt), in this order.

`dxmt-v1-private.patch` is the complete DXMT integration patch: the fullscreen
canvas, presentation and shader/pipeline caching tuned for Overwatch.

`dxmt-v1-performance.patch` is the 1.0 performance work:
- Render targets that Overwatch marks as writable by compute shaders but never
  uses that way keep Apple's lossless compression; the first real use moves the
  texture to a writable copy. Each frame takes about a fifth less GPU time.
- CPU and GPU waits wake exactly when the work is done instead of polling.
- Frame pacing: after the frame-latency wait, the game thread sleeps for most
  of the time the GPU still needs, so the next frame samples input later at
  the same GPU load. It is on only when the renderer profile enables it
  (`dxgi.presentPacing`; the app's profile uses mode 3 with a 1 ms margin).
- Shader variants are prepared when the game creates its shaders
  (`DXMT_PREPARE_SHADERS=1`), and variants that translate to the same code share
  one cache entry.
- Developer diagnostics that stay off unless their environment variable is set:
  a frame log, a call recorder for off-screen replay, and replay tools.

`dxmt-portable-metal.patch` makes both Metal build steps run through
`scripts/portable_metal.py`, which keeps the build machine's paths out of the
compiled shaders.

`dxmt-shader-pack.patch` (1.4) lets the shader pack hold every pipeline the
game has used on the Mac. The pipeline cache keeps learning until the disk is
nearly full, with no size limit of its own; it checks each archive in 1 MiB
pieces instead of reading it into memory whole; and Recall's preparation tool
can add a batch of pipelines as one more archive (`DXMT_PIPELINE_CACHE_APPEND`)
instead of rebuilding the pack, so preparation after a session can be stopped
and resumed without losing finished work. A game checks the archives on all cores
at once and loads them in order, slowest pipelines first, as much as Recall's
Shader memory setting allows (`load.json` beside the pack: all of it unless the
player chose less), and keeps loading past its startup deadline; only the
preparation tool adds to the pack.

`dxmt-metalfx-upscaling.patch` is MetalFX upscaling (1.3): with Recall's
MetalFX upscaling setting on, Overwatch offers NVIDIA DLSS, which runs on
Apple's MetalFX temporal upscaler.
- The adapter and NVAPI report one NVIDIA GeForce RTX 4090, so the game offers
  DLSS. This happens only when `DXMT_ENABLE_NVEXT=1`; the stand-ins refuse to
  load otherwise.
- DXMT's DLSS stand-in (`nvngx.dll`) gains Direct3D 12 entry points that report
  "not supported" and NVIDIA's own failure codes. A `d3d12.dll` stand-in answers
  the setup questions of NVIDIA Streamline (shipped with the game), which builds
  a Direct3D 12 helper even in Direct3D 11 games; it creates nothing and refuses
  feature level 12_2, so the game stays on Direct3D 11.
- The DLSS output is made shader-writable before MetalFX writes it (see the
  compression change in `dxmt-v1-performance.patch`).
- Jittered motion vectors, which MetalFX cannot cancel, lose the change in
  jitter since the last frame in a small compute pass, as AMD FSR 2 does.
- The DLSS mode the player chooses is the lowest render size the stand-in
  offers.
- Optional sharpening after MetalFX (`d3d11.metalfxSharpness`, 0 to 1), with
  the method of AMD FidelityFX RCAS on tone-mapped values.
- Both compute passes are compiled by macOS at run time, so DXMT's precompiled
  shaders are unchanged.

`build_portable_dxmt.py` signs the built `nvngx.dll` (Authenticode, SHA-256)
with `scripts/sign_pe.py`: NVIDIA's loader, part of the game, loads only a
signed core DLL.

`dxmt-gpu-errors.patch` (1.6.3) handles GPU errors. When the Mac's graphics chip
hangs or faults, macOS discards that command buffer and the GPU recovers; after
repeated hangs it ignores every later command buffer of the process ("Ignored
(for causing prior/excessive GPU errors)"), so nothing can be drawn again until
the process restarts and its last, half-drawn frame stays on screen.
- Each error is sorted by the reason macOS gives under Metal's code: a hang or
  timeout, a page fault, an internal error, or work discarded while the GPU
  recovered from another program's error.
- With `DXMT_GPU_ERROR_DETAIL=1`, command buffers record each encoder's
  execution status, and render, compute and blit encoders carry a label, so
  the log names the encoder that was running.
- `DXMT_GPU_REPORT` names a folder for a small JSON record of the process's
  GPU errors (`gpu-<program>-<Mac process ID>.json`), written at each error.
- After an error the MetalFX temporal scaler starts its history again. With
  `DXMT_METALFX_GPU_AFTER_HANG=1`, a hang also moves MetalFX's network from the
  Neural Engine to the GPU for the rest of the process: MetalFX reads
  `MTLFX_FORCE_GPU` when it creates a scaler, so DXMT sets it and creates the
  scalers again.
- Once macOS has revoked the process's GPU access, DXMT ends it if
  `DXMT_GPU_LOST_EXIT` names it.
- `DXMT_SIMULATE_GPU_ERROR` makes chosen frames report an error, for tests.
- Logged descriptions are cut to 600 characters: Wine's debug output takes
  lines of about 1,000 bytes.

`dxmt-stream-output.patch` (1.6.4) fixes flickering particle effects (Ana's
sleep, Sombra's hack, mythic skins, highlight intros). Overwatch builds them with
stream output through a geometry shader that passes points through unchanged,
and DXMT dropped every such draw. DXMT's vertex-shader emulation of stream output
now takes such a shader (DXMT's own pass-through checks, which never matched and
now also require each move to copy an input unchanged, kept in the shader's
reflection), a draw whose only output is stream output gets a pass without
attachments, and point draws append instance after instance and draw after draw,
as D3D does.

### Render pass optimizations

`dxmt-render-passes.patch` is the eighth DXMT patch. It changes the renderer built from
source. It leaves the published runtime, Wine, the game and the user’s settings alone.
The new paths target 64-bit Overwatch on Apple M5 Max with Apple GPU family 10 support.
The offline DXMT replayer can use the same paths in benchmark mode. Native 4K Medium
was the test configuration. Some passes match at other resolutions as well.

Review the patch in the following order.

1. Start with `src/dxmt/dxmt_context.cpp` for the process and device checks, then
   `dxmt_context.hpp` for the layout of a physical render pass and the mapping
   back to the original attachments.
2. Read `src/dxmt/recall/attachments.hpp` and `tile_plan.hpp` for the checks on resource
   aliasing, load and store actions, dependencies and queries. `geometry.hpp`,
   `lighting.hpp` and `stencil_history.hpp` combine compatible work so intermediate
   colors can stay on the GPU tile. `shadows.hpp` handles depth comparisons separately.
3. Follow the shader and pipeline selection in `src/d3d11/d3d11_pipeline.cpp` and
   `d3d11_shader.cpp` into `src/airconv/recall/`. These check recognized shader
   shapes and bindings, including material, shadow, lighting and anti-aliasing
   passes. A different shader, an incompatible attachment or an unavailable
   replacement pipeline must leave the ordinary draw path usable.

To inspect the changes as source files, follow [BUILDING.md](../docs/BUILDING.md)
and use a separate workspace for each side of the comparison. From Recall’s root,
run the following in a checkout of this change.

```sh
python3 -B scripts/build_portable_dxmt.py --source-only --workspace runtime/review
git -C runtime/review/dxmt-source apply --reverse --check "$PWD/patches/dxmt-render-passes.patch"
python3 -B scripts/renderer_settings.py --source runtime/review/dxmt-source --check
python3 -B tests/run_portable.py
```

For the control, use the parent revision and repeat source preparation in another
workspace. The two trees use the same pinned DXMT revision. Compare their `src/`
directories with `git diff --no-index` to see only this layer, including new headers.
The portable tests exercise the actual process, device, shader pair and attachment checks with
stand-ins for the host APIs. They do not measure graphics performance.

For a runtime build, follow the full assembly procedure in [BUILDING.md](../docs/BUILDING.md).
Check `render_passes_patch_sha256` in `dxmt-build-proof.json` against the last DXMT
entry in [SOURCES.json](../docs/SOURCES.json). Use the matching set of DXMT components.
Historical partial replacement recipes cannot package this build.

## Wine

These apply to the `sources/wine` subtree of the
[CodeWeavers Wine 26.3.0 source archive](https://media.codeweavers.com/pub/crossover/source/crossover-sources-26.3.0.tar.gz),
in this order, with `wine-portable-directory-boolean.patch` and Soju's
`ncrypt-persisted-keys.patch` after the second.

`wine-v1-canvas.patch` preserves the fullscreen and focus integration of the
Mac driver. Its overlay presentation (`DXMT_CANVAS_OVERLAY=1`, off in Recall; see
[DEVELOPMENT.md](../docs/DEVELOPMENT.md) for why) orders the empty overlay window in first and
moves the game's Metal view into it about 0.1 s later: moved in at once, the layer got no
presentation times and the game was capped at 120 fps. It gives the view back to the Wine window
when the game loses focus and attaches it again on return, and the overlay joins only the
fullscreen Space, so a Spaces swipe no longer leaves it over the Space the player moves to.
These fixes keep the option usable for anyone with a reason to try it, but for Overwatch it did
not reduce latency: on a 160 Hz monitor, key press to screen measured 52.5 ms with it off and
52.7 ms with it on (filmed at 240 fps, about 80 presses each, `scripts/video_latency.py`), and it
roughly doubled frame-time spikes.

`wine-mouselook.patch` adds mouselook with raw mouse input for games listed in
`WINEMAC_MOUSELOOK`; the app lists `Overwatch.exe`. While such a game hides and
confines its cursor:
- the Mac pointer is frozen;
- mouse motion reaches Wine as raw mouse counts from Apple's Game Controller
  framework, at the mouse's full report rate, as on Windows;
- trackpads keep macOS pointer events.

`wine-server-registry-save.patch`: the Wine server writes its periodic registry
save from a forked copy of itself, so the game no longer pauses for about a
tenth of a second every 30 seconds. `WINESERVER_REGISTRY_LOG` names every change
to a saved key (off unless set).

`wine-ntdll-syscall-log.patch`: a DLL's Unix library is loaded without holding
Wine's virtual-memory lock, which removes the 150–400 ms freezes that hit during
matches. From 1.1, the programs named in `WINE_GAME_MODE` (Recall sets
`Overwatch.exe`) start from the engine's game app,
`lib/wine/game-mode/Overwatch.app`: a copy of Wine's loader in a bundle that
declares itself a game, which is what macOS needs to turn Game Mode on.
`scripts/game_mode_app.py` makes it. Checked in game on 2026-11-30 (`tests/game_mode/play.py`):
Game Mode came on within about 3 seconds of Overwatch coming to the front, every time, and macOS's
`gamepolicyd` named the game app's `LSSupportsGameMode` as the reason. SteamDriver goes further
(`WINE_GAME_MODE=*`: every program from a shared `Game.app`, plus a fix for 32-bit programs whose
loader is missing), which some of its games need; Recall needs neither, since Overwatch is already
recognised as a game and is a 64-bit program. A thread's alert index under msync is no
longer closed as if it were a file descriptor when the thread exits: that closed
whichever file the process had under the same number, often one of Overwatch's
game archives, whose next read then failed and crashed the game (issues #40 and
#50). `WINE_SYSCALL_LOG` and `WINE_IO_ERROR_LOG` are developer diagnostics (off
unless set).

`wine-win32u-display-log.patch`: `WINE_DISPLAY_LOG` records each forced
display-device update with its reason and duration (off unless set). The
programs named in `WINE_APP_DPI` get their own DPI for the system and every
monitor, as Windows programs do at that scaling; everything else, and Wine's
shared record of the displays, keeps the session's DPI. Wine's Retina mode
shows each Windows pixel at half a point on every display, so Recall names
Battle.net's programs at 192, the size Battle.net has on Windows at 200%, while
Overwatch sees 96 as before. From 1.6 Recall turns Retina mode on only when the
main display is a Retina one; without it each Windows pixel is a point and
Battle.net keeps 96.

From 1.6.7 the same patch has win32u refuse a font's instance id once the font
is freed. Wine's DirectWrite keeps those ids for fonts a program loads from
memory, and Wine frees a font soon after its last use. win32u took the freed
entry of its handle table for a font, faulted with its font lock held and never
released the lock, so Battle.net froze when a player clicked Install on a game
(#80, #81). `tests/font_handles/run.py` shows both behaviours against real
engines.

`wine-winemac-activation.patch` applies to the Mac driver after the two driver
patches above:
- Diablo III's first exclusive display-mode request is applied before returning,
  even if macOS has not activated the new game process yet. Queuing it until
  the first click let the game initialize fullscreen geometry using the old
  desktop mode, then shrink or crop its 4K picture on activation. This applies
  only to the exact executable basename `Diablo III64.exe` (case-insensitive);
  after its first activation, background requests defer as before. The existing
  capture, failure and desktop-mode restoration paths are used;
- `WINEMAC_APPKIT_UPDATE_CYCLE=0` turns AppKit's display-synchronized event
  loop off (contributed by @Seglats; Recall's Faster key response, an
  experimental switch in Settings › Advanced, off by default). Programs built
  with the macOS 26 SDK or later get the loop by default, and it hands key
  presses, clicks, scrolls and pointer motion to the program once per display
  refresh. With it off they arrive as they happen: in Overwatch on a 144 Hz
  display a key press reached the driver after a median of 5.5 ms instead of
  8.5 ms in play. Pointer motion then arrives once per mouse report too, so a
  mouse reporting 4,000 times a second kept the driver's main thread busy for
  half of every second in the game's menus. Aim and clicks from raw input never
  waited for the loop;
- macOS announces the game as active again on every left click; the driver
  re-reads the display list only after the game had actually been inactive, so
  clicks no longer cost a frame;
- coming back to the game re-reads the display list only when a display, its
  arrangement or its mode changed while you were away. Each re-read rebuilt
  Wine's display list on the game's window thread and then waited, with no time
  limit, for Wine's desktop to answer: every return to the fullscreen game
  (Cmd-Tab or a Spaces swipe) paused drawing for about a quarter of a second, and
  on some Macs about one return in seven drew nothing for 8–13 s, after which the
  held exit from fullscreen (below) was applied as well (contributed by
  @Seglats). Changes macOS announces while you are away still reach Wine at once;
- the fullscreen letterbox bars stay black, and on a 1x external monitor the
  drawable is capped at the monitor's own pixels;
- when the game moves or resizes its window in fullscreen, the driver answers
  with the fullscreen frame, so the pointer, the communication wheel and menu
  clicks stay lined up with what is drawn;
- the fullscreen canvas takes 1080p, 1440p and 4K in 16:10 and 16:9 (up to
  3840 × 2400), and each display lists those of them that fit it, so the game
  can choose them on a monitor that lacks the mode; setting the display itself
  to one still fails, and the canvas never changes the display's mode;
- it also takes any larger resolution that fits inside a display, such as an
  ultrawide or 5K monitor's own size (5120 × 2160, 5120 × 2880), which the game
  offers in its Video settings; the game had drawn those inside a 16:9 frame
  with black bars on all four sides;
- after you switch to another app from the game in fullscreen, its window stays
  in its fullscreen space until you come back, as a Mac fullscreen app's does.
  The game still minimizes itself, as on Windows, but its window is neither taken
  out of fullscreen nor sent to the Dock, and coming back restores the game and
  makes it the active window at once, so it takes the mouse and keyboard again
  without macOS's fullscreen and Dock animations. While you are away, the game's
  requests to restore the window or re-enter fullscreen are held, since on macOS
  they would bring it back to the front. If the window does leave fullscreen in
  the background, a minimize asked for while macOS is still animating waits for
  the animation to end, which would otherwise bring the window back. A game window
  that Wine counts as minimized but that is still on screen is restored when you
  come back to it; otherwise its picture stayed frozen and it ignored input;
- when the game leaves fullscreen for a window or borderless, its picture is laid
  out as Wine has the window then; restoring the layout from before fullscreen
  had left the picture too small or too large in the window, with clicks missing
  what they were aimed at;
- while a window covers a whole screen (a borderless game) and the game is the
  active app, the menu bar and Dock are hidden, as Windows keeps the taskbar
  under a borderless game. They are left alone while the game is in the
  background (from SteamDriver, @Seglats): macOS applies them only to the front
  app, and changing them after a Cmd-Tab made WindowServer bring the game back
  to the front, taking the mouse and keyboard 20–30 ms later whenever the new
  app had no window on the game's screen;
- with Korean account support on (`WINEMAC_SCREEN_READBACK=1`, which the app sets on the Korea region),
  reading the screen back (BitBlt or StretchBlt from the screen) gives a black
  image instead of failing, so the anti-cheat in the Korean build of Overwatch
  no longer crashes the game when it takes a screenshot. No pixels are read;
  without the variable the call fails as before;
- with `WINEMAC_INPUT_VARIANT=precise`, which the app sets from 1.5:
  - mouse buttons come from the Game Controller framework's mouse input, as the
    motion does, and each one reaches the game after the motion that came before
    it, as on Windows. macOS's own copy of each click held it until the next
    display refresh, so shots during a flick landed past where the player clicked;
  - moves carry the time they were delivered and go out as soon as a millisecond
    has passed since the last delivery;
  - if the Game Controller mouse input goes quiet, pointer events stand in at the
    mouse's own scale, and its handlers are set again. A trackpad alone keeps the
    pointer's scale, so it can aim too.
- a screen-parameter notice that changes nothing Wine uses (displays, modes, each screen's frame and
  usable area) no longer re-syncs Wine's display list. A MacBook display's EDR headroom steps 10-20
  times a second while its brightness adapts, above all for half a minute after an app switch or a
  fullscreen change; every step made explorer rebuild the display devices (30-120 ms under win32u's
  display lock) and the game waited for that lock: about half of all key presses stalled ~37 ms, and
  after Command-Tab the game drew nothing, the held fullscreen exit was applied and it froze. Now the
  game draws 0.25 s after a return and key presses do not stall (`docs/LATENCY.md`).
- with `WINEMAC_KEY_SOURCE=hid` (the worker sets it for Faster key response; High-precision alone never
  reads the keyboard) and Input Monitoring, keys are read from
  IOHIDManager on their own queue and posted straight to the key Wine window (AppKit hands them to the
  main thread 6-7 ms after the keyboard); AppKit's copy is dropped, so no key is doubled. Only while the
  game is active with a Wine key window, no secure text input and no Command held; modifiers, repeats
  and ISO section/grave stay with AppKit. Unset or `WINEMAC_KEY_SOURCE=appkit` leaves keys to AppKit. With real presses:
  key to screen 15.9 -> 12.9 ms, press to window procedure 5.3 -> 2.4 ms (`docs/LATENCY.md`).

  Without the variable, input behaves as in 1.4.
- with `WINEMAC_INPUT_VARIANT=classic`, which the app sets for its Classic mouse
  from 1.6, clicks and timing are as in 1.4, and pointer events stand in while the
  Game Controller mouse input is quiet, as with `precise`;
- with `WINEMAC_RAW_SOURCE=hid`, which the app sets for its High-precision mouse
  from 1.6, the mouse's movement and buttons come from its own reports through
  IOHID instead of the Game Controller framework, which drops some of them in game.
  It needs the app's Input Monitoring permission and never asks for it itself. It
  opens only devices with a mouse collection, trackpads excepted, and reads only
  their X, Y and button elements, never keys. Their input reaches the game only
  while macOS still gives the game mouse input of its own, so the camera never
  turns while another app has the mouse. When macOS's own input is only late, the
  movement in between is held for up to half a second and delivered when it
  arrives. Without the permission or a mouse, the
  Game Controller input stays;
- Korean and other input methods get each key after the window's input context
  is made the current one, so typing in the game's chat works (contributed by
  @sookcha);
- a keyboard layout chosen in macOS while the game or Battle.net runs
  (Control-Space, the Globe key, the input menu) reaches it: the driver follows
  macOS's notice of a new selection, and checks again when the program becomes
  active, instead of waiting for the window's input context to be the current one,
  which in game it often is not. Keys held during a switch are released, so none
  stays down.
`WINEMAC_INPUT_STATS` writes an input report (off unless set).

Menus, Battle.net and every other program keep the standard behavior.

`wine-audio-devices.patch` (1.6) changes Wine's audio device list (`mmdevapi`) and its
Mac sound driver (`winecoreaudio.drv`). Wine listed the Mac's sound devices once, when a
program started, so headphones connected later never reached the game. Now:
- the driver watches Core Audio's device list and default devices; after a change settles,
  `mmdevapi` lists the devices again and tells each program what changed, as Windows does
  (device added, device state changed, default device changed), so a game that follows the
  default device on Windows follows the Mac's choice;
- a stream whose device is removed reports `AUDCLNT_E_DEVICE_INVALIDATED`, as on Windows,
  once the list has been updated, so a program that reopens the default device at once
  gets the new one;
- while the Mac's default microphone is a Bluetooth headset's and the Mac's own microphone
  can hear (lid open), Wine's default microphone is the Mac's own, also when the headset
  connects during play: recording from the headset would switch it to its low-quality
  hands-free mode for all sound. A microphone a program chooses by name is used as chosen.
  `WINECOREAUDIO_TEST_BLUETOOTH_UID` names a device to treat as Bluetooth, for tests.

`wine-service-security.patch` (1.6) changes Wine's service manager (`services.exe`) and its client
(`sechost.dll`):
- a service keeps the security descriptor a program gives it (`SetServiceObjectSecurity`), under
  the service key's `Security` value as on Windows, and `QueryServiceObjectSecurity` returns it;
  a service without one has Windows' default (SYSTEM, Administrators, interactive and service
  users). Wine had discarded descriptors and returned an empty one;
- a program path given with forward slashes (`C:/dir/app.exe`) is kept with backslashes, as programs
  read it back on Windows; arguments are left alone.
Battle.net's update agent checks its helper service on every start. With an empty descriptor or a
forward-slash path it found the helper broken and reinstalled itself (about 14 MB) on the next start,
so every other start downloaded it again.

`wine-media-foundation.patch` (1.6.4) lets Overwatch save highlights as MP4. The game writes them
with Media Foundation's sink writer (`mfreadwrite`), which could neither encode nor finish a file.
Wine has no AAC encoder, and its H.264 encoder and MPEG-4 file sink hand the work to GStreamer, which
this build doesn't include. The patch:
- adds `winemacmf`: an H.264 encoder (VideoToolbox), an AAC encoder (AudioToolbox) and an MPEG-4
  file sink that writes the file itself and puts its index first. They are
  registered under the class IDs Wine's `mfh264enc` and `mfmp4srcsnk` forward to, and under Windows'
  AAC encoder ID; `wine.inf` registers `winemacmf.dll`;
- lets the sink writer put encoders and format converters between the game's frames and the file,
  encode, drain at the end of a segment and finish the file (`Finalize`, with or without an
  asynchronous callback);
- passes the game's encoder settings (bit rate and rate control, quality, profile, keyframe interval,
  B-frames) through `ICodecAPI`, and reads RGB frames bottom-up when their type gives no stride, as
  Windows does;
- lists RGB and I420 among the H.264 encoder's registered inputs;
- gives Apple's software H.264 encoder, which macOS uses when the hardware one is unavailable, the
  frames it keeps back before it returns the first (15), gives it the game's average bit rate since it
  has no quality setting, and ends a save with an error instead of waiting forever if an encoder stops
  returning frames;
- (1.6.6) finishes the file without waiting on anything else. Until 1.6.6 the sink used AVFoundation's
  writer, which interleaved its tracks on queues of its own and could hold one back for good, and
  finished on Media Foundation's standard work queue, whose single thread also carries the program's
  callbacks: on some Macs a save stopped after its last frame and left a 0 MB file after the game had
  said it was saved. The sink now keeps each sample in a temporary file as it arrives and writes the
  index at the end, on a thread of its own; a sample or a track it cannot take is left out instead of
  failing the file. Its AAC track marks each frame as needing the one before it, so Apple's players
  and others trim the encoder's priming alike and the sound starts with the picture in both.
Saving as WebM, which the game encodes itself, is unchanged.

`wine-winemac-game-shortcuts.patch` (contributed by @Seglats, from SteamDriver) sends the macOS
system shortcuts a player chooses (Settings › General › Key combos, for example ⌃ Space or
Spotlight's ⌘ Space) to the game instead of macOS while the game is in front. Nothing changes until
a player adds a combo. `WINEMAC_GAME_SHORTCUTS` lists them (`ctrl+space,cmd+shift+tab`); when the
game becomes active, each enabled WindowServer shortcut with a listed combo is switched off
(`CGSSetSymbolicHotKeyEnabled`, no permission needed) and switched back on when the game resigns or
exits. That switch is session-wide and outlives the process, so the ids are first written to
`WINEMAC_GAME_SHORTCUTS_RECORD/<pid>`; nothing is switched off if that fails, and Recall switches
recorded ids back on at its next launch and when it is uninstalled, however the game ended. System
Settings and the shortcut preferences are never written. Force Quit, Lock Screen and other apps' own
global hotkeys always stay with macOS.

`wine-winebus-xinput-any-pad.patch` (contributed by @Seglats, from SteamDriver) gives Overwatch
controllers in Xbox mode (XInput) that aren't Microsoft's, such as 8BitDo pads in their normal mode
on the dongle or a cable. They present a USB interface of class 255, subclass 93, protocol 1, which
isn't HID: macOS, its GameController framework and SDL never see them, so the game got no
controller. Wine's Xbox 360 bus (`winebus.sys`) could read them but accepted only Microsoft's ids and
switched itself off on macOS 15 and later. Now it:
- takes any device with that interface; on macOS 15 and later Microsoft's own wired 360 pads stay with
  GameController (they reach Wine through SDL), so nothing is listed twice;
- opens only that interface instead of the whole device (composite pads have other interfaces in use
  by macOS), and looks up its interrupt pipes;
- sends the vendor read and player-1 LED command Windows' and Linux's drivers send first;
- forwards only input reports (LED, connection and headset messages reached the game as input), and
  ends the read loop on a read error;
- keeps the sticks' up as up (the old inversion predates Wine 9's XUSB convention);
- presents the pad as a standard winebus gamepad: the descriptor `hid_device_add_gamepad` builds,
  which every SDL controller gets (X, Y, RX, RY, then Z and RZ for the triggers, a hat switch, the
  buttons in `bus_sdl.c`'s numbering), filled from each USB report. Windows.Gaming.Input reads the
  pad through DirectInput, whose slots follow the descriptor's order, and its gamepad mapping is
  written for that layout; with the old hand-written descriptor a WGI game saw the D-pad but no
  A/B, and read the sticks as triggers. XInput looks buttons up by usage and was right either way;
- logs when another program holds the interface exclusively.
The 8BitDo Ultimate 2 on its dongle reports 1,000 times a second this way, against 25 in its Nintendo
mode.

`wine-xinput-hotplug-check.patch` (contributed by @Seglats, from SteamDriver) picks up a controller
switched on or plugged in while the game runs. Games check empty XInput slots once per device change,
and Wine announced the change 1–4 ms before XInput had opened the new device, so that one check
missed it until some later change. XInput's state and capability calls on an empty slot now look for
new devices themselves when the system's device classes changed since the last look (a registry
change notification), so the scan runs once per device change; for a second after a change, a listed
device that can't be opened yet is looked for again, as Windows does. Adding and removing devices
share a lock, since the scan can run on the game's thread as well as XInput's.

`wine-coreaudio-headphone-surround.patch` (contributed by @Seglats, from SteamDriver; applies after
`wine-audio-devices.patch`) is Settings › Audio › Headphone surround (`WINE_HEADPHONE_SURROUND=1`,
off unless set). A render device with one or two channels is offered to Windows programs as 7.1;
each multichannel stream then reaches the audio unit as stereo float, every speaker convolved for
both ears with measured head responses (MIT's KEMAR, Gardner and Martin, 1994) reshaped with
settings SteamDriver fitted to a reference headphone renderer, plus a short, quiet reverb tail.
The filters come from a file, `WINE_HEADPHONE_SURROUND_FILTERS` (29,272 bytes: `SDSURR1`, rate, taps,
positions, gains, the tail, then each position's filter per ear at 48 kHz, resampled to the stream's
rate): the app passes the player's own from Headphone surround › Settings…, else the fitted ones it
ships (`Resources/Surround/surround-fitted.sdsurr`, baked at build time by `scripts/surround_preview.c`
from `scripts/surround/fitted.txt`). Without a file the driver can read, surround stays off and
programs get the device's own format. It is SteamDriver's three surround patches as one, written
against Recall's Core Audio changes, with the fitted filters moved out of the source into that file.

`wine-coreaudio-surround-headphones-only.patch` (applies after `wine-coreaudio-headphone-surround.patch`)
plays headphone surround only on headphones; speakers stay stereo. Settings › Audio › Headphone
surround › Outputs lists the Mac's outputs and lets the player mark which are headphones; the worker
passes that file as `WINE_HEADPHONE_OUTPUTS` (`<device UID>\theadphones` or `\tnot-headphones` per
line). An output the file doesn't list is headphones when macOS says so: a stream whose terminal is
headphones, the built-in jack's headphone source, or a Bluetooth device named like headphones. It is
decided when a stream starts and when a program asks for the mix format. From SteamDriver's
`wine-coreaudio-surround-headphones-only.patch`, reading Recall's file.

Apply each patch once, in this order, first using `git apply --check`.
Do not combine them with historical candidate patch variants.
See [build status](../docs/BUILDING.md) and
[third-party notices](../THIRD_PARTY_NOTICES.md).

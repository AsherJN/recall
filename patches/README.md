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
preparation tool adds to the pack. When another thread holds the cache's lock, a
lookup still gives Metal the archives startup loaded instead of skipping them, so
a busy moment can still use prepared shaders; a pipeline the archives don't have
is built as before (2.0, contributed by @jxyz2298).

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

`dxmt-session-numbers.patch` (2.0) keeps a few numbers about each run of
the game: frames shown, the frame rate, the longest waits between frames, and the
time from a frame being handed to macOS until macOS says it was on screen. When
`DXMT_SESSION_REPORT` names a folder, DXMT writes them to `frames-<pid>.json`
there, whole each time: at the first frame, every ten seconds from a background
queue, and as the game closes. A gap of two seconds or more counts as a pause and
stays out of the frame rate. Recall reads the file after the game closes for its
list of sessions. Nothing is sent anywhere.

## Wine

These apply to the `sources/wine` subtree of the
[CodeWeavers Wine 26.3.0 source archive](https://media.codeweavers.com/pub/crossover/source/crossover-sources-26.3.0.tar.gz),
in this order, with `wine-portable-directory-boolean.patch` and Soju's
`ncrypt-persisted-keys.patch` after the second.

`wine-v1-canvas.patch` preserves the fullscreen and focus integration of the
Mac driver.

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
`scripts/game_mode_app.py` makes it. A thread's alert index under msync is no
longer closed as if it were a file descriptor when the thread exits: that closed
whichever file the process had under the same number, often one of Overwatch's
game archives, whose next read then failed and crashed the game (issues #40 and
#50). `WINE_SYSCALL_LOG` and `WINE_IO_ERROR_LOG` are developer diagnostics (off
unless set). From 2.0, a program named in `WINE_EXIT_REPORT_APPS`
(Recall names `Overwatch.exe`) leaves `exit-<pid>.json` in the folder
`WINE_EXIT_REPORT` names as it ends: its exit status and, after an unhandled
exception, the code of the last exception with the module's file name and the
offset in it. A program ended from outside leaves no file, which is how Recall
tells a crash from a game that was closed.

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
- macOS also announces a screen change when nothing Wine uses has changed. A
  MacBook's built-in display steps its brightness headroom many times a second
  while it adapts, and each notice rebuilt Wine's display list (about 30 ms,
  holding a lock the game's threads wait on). Notices that change no display's
  frame, arrangement, mode or usable area are now ignored (2.0, contributed by
  @Seglats);
- the Dock and menu bar settings are left alone while another app is in front.
  Changing them from the background made macOS bring the game forward again a
  moment after a Cmd-Tab away from it (2.0, contributed by @Seglats);
- `WINEMAC_KEY_SOURCE=hid` reads key presses from the keyboard itself through
  IOHID, on its own queue, and drops AppKit's later copy of each (2.0,
  contributed by @Seglats; part of Recall's Faster key response, and it needs
  the Input Monitoring permission). The two copies are paired by the time the
  keyboard sent the key. The top row (F1–F12, which Apple keyboards also use
  for brightness and volume), keys pressed with Command or fn, keys that are an
  enabled macOS shortcut with the modifiers held, modifiers and key repeats stay
  on AppKit's path. From runtime `phase2-20261215.1` the two copies of a key are
  matched by the time the keyboard itself gave the event, either route may run
  late, and deciding, queueing and recording a key is one step, so a release can
  no longer reach Wine before its press or be taken for an older copy;
- a key's release keeps the driver's record of the held key until Wine has the
  release (from `phase2-20261215.1`). A release that arrives with no window goes
  to the front window, or to the window the game aims in while it has the
  keyboard; with nowhere safe to go the key stays recorded, so its next release
  or a switch to another app still releases it. No timer ever releases a key.
  `wine-key-release.patch` and `wine-hid-key-order.patch` hold these two changes on
  their own for `tests/keyboard/route.py`; both drivers' patches already have them,
  so the engine builds never apply either one;
- with `WINEMAC_INPUT_STATS` the per-second report counts keys at each step of
  their way (from `phase2-20261215.1`): what macOS handed the driver, what went
  into Wine's queue, what Wine took out, what Windows accepted, releases that
  found no window, and how many keys are held. Counts only: no key is ever
  named, and Recall removes the counts from the logs a player saves;
- `WINEMAC_GAME_SHORTCUTS="ctrl+space,ctrl+up"` gives the listed macOS shortcuts
  to the game while it is in front (2.0, contributed by @Seglats; Recall's Key
  combos). macOS acts on its own shortcuts before a program sees the key, so
  the driver switches each listed one off in the window server when the game
  becomes active and back on when it stops being active. It records what it
  switched off under `WINEMAC_GAME_SHORTCUTS_RECORD`, and Recall switches back
  on whatever a game that ended abruptly left off. System Settings is never
  changed;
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
  under a borderless game;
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

  Without the variable, input behaves as in 1.4.
- with `WINEMAC_INPUT_VARIANT=classic`, which the app set for its Classic mouse
  from 1.6 until 2.0 removed that choice, clicks and timing are as in 1.4, and pointer events stand in while the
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
- the window takes text through `NSTextInput`, as Wine's own driver does, not
  CrossOver's `NSTextInputClient`, and finishing a syllable no longer discards the
  one the input method has just begun: Korean chat gave 한ㅡ or ㅎㅏㄴ글 for 한글
  (#104). The input method is told how high the window is and where its text goes,
  so the lists of Chinese and Japanese characters are above a fullscreen game and
  beside the text;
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
  `WINECOREAUDIO_TEST_BLUETOOTH_UID` names a device to treat as Bluetooth, for tests;
- a sound device with more than two outputs counts as a surround speaker set only when
  macOS names its speakers (2.0). Wine offered eight unnamed outputs to games as 7.1, so
  on a studio audio interface the game's center, bass and surround channels went to line
  outputs nobody listens to. Such a device is now offered as stereo, which macOS plays on
  the device's main stereo pair. `WINE_SPEAKER_SETUP=stereo` offers stereo on every
  device; `WINE_SPEAKER_SETUP=surround` counts unnamed outputs as speakers, as before;
- `WINE_HEADPHONE_SURROUND=1` offers stereo headphones to games as 7.1 and mixes the eight
  channels for two ears in the driver (2.0, contributed by @Seglats; Recall's Headphone
  surround). Each speaker position is filtered with measured head responses (MIT's KEMAR
  recordings) read from the file `WINE_HEADPHONE_SURROUND_FILTERS` names; without a valid
  file the output stays stereo. It applies only to outputs that are headphones: those
  macOS reports as headphones, or the ones marked in the file `WINE_HEADPHONE_OUTPUTS`
  names.

`wine-winebus-xinput-any-pad.patch` (2.0, contributed by @Seglats) changes Wine's
controller bus (`winebus.sys`). Many third-party controllers have an Xbox mode in which
they speak the Xbox 360 wired protocol. That is not a standard game controller interface,
so macOS does not offer them to programs and they gave no input at all. CrossOver's bus
for these pads handled only Microsoft's own and was switched off on recent macOS. It now
runs, watches for the Xbox 360 wired interface on any maker's pad over USB, and presents
the pad to games as an Xbox controller. Microsoft's pads stay on the path they already
use. Starting a pad cannot block the bus: the first request to it gives up after a
second.

It also turns the sticks of some gamepads the right way up (2.2, contributed by @jxyz2298;
`wine12-recall.patch` has the same change for the FEX engine). SDL opens a gamepad it has no
mapping for as a plain joystick, and Wine presents one with six axes and at least 14 buttons
to games as an Xbox controller. XInput expects a stick pushed up to be positive, and such a
gamepad reports it negative, so up and down were reversed. Wine now reverses both sticks' Y
axes on a gamepad with this plain layout, as it connects and as it moves. Wheels, flight
sticks and layouts of their own stay as they are. `tests/test_controller_axes.py` compiles
the code of both patches and tries every value; `tests/controllers/simulated.py` tries such a
gamepad on an engine.

`wine-xinput-hotplug-check.patch` (2.0, contributed by @Seglats) changes Wine's XInput
library. A game that asks about an empty controller slot now gets a pad that was plugged
in after the game started: XInput looks for new controllers again after Wine reports a
device change, at most once a second.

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

`wine-text-to-speech.patch` (2.0, both engines) gives Windows programs the Mac's own voices, so
Overwatch can read chat aloud (Options › Accessibility › Text to Speech). Wine's voice engine,
`msttsengine`, made no sound, and its one voice had no name, so the game's Voice menu offered only
"Disabled". The patch:
- lets that engine speak with a voice of macOS, at the speed, pitch and volume the program asks for,
  and hands over the sound while it is being made, in the program's own format. Its new Unix library is
  `msttsengine.so`;
- adds `recall_speech.m`, which becomes `recall-speech`, a small Mac program beside that library
  (`scripts/speech_helper.py` builds it). macOS delivers speech on a program's main thread, about 300
  pieces for a line of chat, and a game's main thread is the one that takes the mouse and keyboard. So
  the speaking happens in this program, which starts with the first line and ends with the game. It
  only makes the sound: it plays nothing itself and sends nothing anywhere;
- keeps speech from costing frames. macOS computes the sound in processes of its own, on several cores
  and at a priority above any game's: each line of chat held up a busy thread for up to 20 ms on an M1
  Pro. `recall-speech` keeps the ones macOS starts for it on the efficiency cores, and nothing is held
  up any more (`tests/engines/speech.c`, `smooth`, measures it). When those cores are full too and a
  line would come more than a second late, it gets macOS's usual priority back;
- chooses the voices to offer (`recall-speech --voices`). Overwatch lists every voice it finds, starts
  with the first one and seems to remember a choice by its place in the list. So there are only a few, in
  an order that stays the same: the player's language first, then their other languages, a few of
  macOS's joke voices, and the voices they downloaded themselves. `scripts/portable_speech.h`
  registers them at each launch;
- lets a program that asks for its voice's status without a pause wait for the answer, until the voice is
  done or for 10 ms (`sapi`). While more lines wait to be read, Overwatch asks that way, over a hundred
  thousand times a second, and it kept a whole processor core busy until the last one began. A program
  that pauses between its questions is answered at once, as before (`tests/engines/speech.c`, `ask`).

Both parts of Wine are the same here in CrossOver 26.3 and in Wine 12, so one patch serves both engines.
`tests/test_speech_voices.py` checks the choice of voices and the program, and `tests/engines/run.py`
speaks through both engines, into memory.

`wine-speech-status.patch` (2.0, the Rosetta engine) brings three changes from upstream Wine to the
older one. Two are Bohdan Tkachenko's, to `sapi`: `ISpVoice::SetPriority` and `GetPriority`, without
which Overwatch gives a voice up before it speaks, and `ISpVoice::GetStatus`, which tells it when a line
has been spoken. The third is Giovanni Mascellani's, to `winmm`: the list of formats a sound output takes
is fixed. Before, the first use of an output tried 20 formats on every sound device of the Mac, and the
first line of a session waited 4 to 5 seconds for it. The FEX engine's Wine 12 has all three.

## The FEX engine (2.0)

Recall 2.0's default engine needs no Rosetta. Its Wine is Wine 12
built for Apple silicon, FEX translates the game's Intel code, and DXMT is the same
DXMT as above. `docs/fex-engine-inputs.json` pins every input, and
`scripts/build_fex_engine.py` builds it.

`wine12-mac-port.patch` is Alexander Theißen's ([@athei](https://github.com/athei))
Mac port of Wine 12 for Apple silicon, taken unchanged from the `arm64-patched`
branch: 67 commits on Wine 12.0-rc1 (LGPL-2.1-or-later). It makes Wine load and run
ARM64EC and 32-bit x86 programs through FEX on macOS, adds CodeWeavers' msync, and
gives DXMT the Mac driver functions it calls. Recall's FEX engine exists because of
this work.

`wine12-recall.patch` applies after it and brings that Wine to what today's engine
does:
- the fullscreen canvas, mouselook, High-precision mouse, keyboard and window
  changes of `wine-v1-canvas.patch`, `wine-mouselook.patch` and
  `wine-winemac-activation.patch`, fitted to Wine 12;
- the changes of `wine-server-registry-save.patch`, `wine-ntdll-syscall-log.patch`,
  `wine-win32u-display-log.patch`, `wine-audio-devices.patch`,
  `wine-service-security.patch`, `wine-portable-directory-boolean.patch`,
  `wine-winebus-xinput-any-pad.patch`, `wine-xinput-hotplug-check.patch` and
  `wine-media-foundation.patch`, fitted to Wine 12;
- three pieces of CodeWeavers' CrossOver 26.3 Wine, unchanged (LGPL): the Xbox 360
  controller driver, the Mac Edit menu and the Dock icon shape;
- what only this engine needs: FEX as Wine's translator by default, with no
  translator named in the Windows environment, so either engine can open it; an
  overridable page-zero size for the loader, and its bundle identifier and
  entitlements for Developer ID signing; `WINE_LARGE_ADDRESS_APPS` and
  `WINE_APP_DPI` for Battle.net; the owner and permissions Battle.net's Agent
  expects on its folders; a font-handle check in `win32u` (issues #80 and #81);
  typing with an input method (#104): Windows programs see each Mac keyboard in its
  own language, where all of them used to have the Mac's, so Overwatch's chat takes
  Korean, Chinese and Japanese on a Mac in any language and its badge follows the
  keyboard; a syllable in progress when the player switches keyboards is finished,
  as on Windows, where it was sometimes lost; Overwatch started through
  `lib/wine/game-mode/Overwatch.exe`, a link to its game app: Discord's game list has it
  only under that name; and no offer to download Mono or
  Gecko, which do not exist for this Wine;
- two fixes to Wine 12 itself on ARM64EC: an x64 exception hook is given the right
  exception record, and an exception whose unwinding makes no progress ends the
  program with a reason instead of hanging it;
- a fix to Wine 12 itself on ARM processors (#105). When a program sends more than its
  connection can take at once, Wine keeps the bytes that didn't fit and sends them later.
  It put its record of that send right behind those bytes, and with 3 of every 16 sizes an
  ARM processor refuses to write to the record there. The program's thread then ended, and
  Overwatch's picture froze for good as a Workshop code was imported. The record now sits
  where it can always be written (`tests/engines/leftovers.c`);
- a fix to how Wine 12 starts programs on a Mac. A starting program sends Wine's server two
  ports and asks for them a little later. When two started at once, the server could read
  one's message while it waited for the other's. It threw that message away and then waited
  for it for good, and every Windows program stood still. The message is now kept for its
  program, as Wine itself does since December 18, 2026 (`tests/engines/`);
- raw mouse input that keeps up when the Mac doesn't. Each report of the mouse used
  to be a call of its own on the game's main Mac thread. When that thread fell a second behind,
  as it can in the first matches after an installation, a thousand calls were waiting, with the
  keys behind them: a key could stay held, and motion was lost. Motion that arrives while a call
  waits now joins it, and a click still lands exactly where the mouse was
  (`tests/test_raw_delivery.py`);
- two changes to the Mac port itself:
  - a hidden Mac pointer is hidden with macOS's own hide command, as the Rosetta
    engine does, rather than shown as a transparent pointer image, which macOS could
    swap back for its arrow over the game;
  - only PlayStation controllers reach the game with their own reports, which
    Overwatch reads itself; SDL makes an Xbox (XInput) controller of every other one,
    as on the Rosetta engine. The Mac port passed on every device with force feedback
    raw, for joysticks whose effects SDL loses on the Mac, and an Xbox controller on
    Bluetooth is one, because it rumbles. Games read its own reports as an Xbox 360
    controller's: up and down reversed, buttons and triggers mixed up, or no
    controller at all. Wine 12 itself does the same with Nintendo's. A controller
    that Wine had recorded as something else before gets a new record, because Wine
    keeps the driver it first chose for one (`tests/controllers/simulated.py`);
    @jxyz2298 found this cause on their own and sent a fix for the Xbox controllers;
- three changes found while matching the Rosetta engine in play:
  - a key release that reaches Wine's server a few milliseconds late is never given
    an earlier message time than the server's own key repeat queued ahead of it.
    Overwatch orders its input by those times and kept such a key held
    (`tests/engines/key_times.py`);
  - memory the Mac's allocator frees goes back to macOS. Wine's processes for FEX
    use 4 KB memory pages, and there the call the allocator makes to hand pages
    back does nothing, so about 300 MB of freed memory stayed charged to the game.
    A small library the loader links (`loader/reuse_mac.c`, built by
    `build_fex_engine.py` as `libwinereuse.dylib`) hands those pages back another
    way, and `MallocLargeCache=0` makes the allocator offer them
    (`tests/engines/freed_memory.py`);
  - a window's drawing buffers are made when something first draws to it, not when
    the window is created.

`wine-text-to-speech.patch`, described above, applies after it.

`fex-mac-port.patch` is Alexander Theißen's macOS port of FEX, from his
`macos-patched` branch: 62 commits on FEX-2612 (MIT). The unit-test data under
`unittests/` is left out, because the build does not read it. `fex-recall.patch`
applies after it: with `FEX_HARDWARE_TSO_STAY_ON=1`, the processor's Intel memory
ordering stays on across calls into Wine instead of being switched off and on
around each one, a cache is released in the right order when a thread ends, and
code is translated in pieces of at most 500 instructions where FEX's own default
is 5,000, which leaves the game with far less translated code to keep.

`fex-buffer-recheck.patch` applies after `fex-recall.patch`. When several
threads run out of space in the same code buffer, the first publishes a
replacement. The others retry in that buffer. Both translators still start
at 16 MiB and double the buffer size up to 128 MiB.

`fex-cache-full.patch` applies after `fex-buffer-recheck.patch`. FEX keeps the
code it translates in a file of at most 1 GiB for each kind of program. Once
that file is full, FEX no longer prepares newly translated code for it. Before,
every new piece was still copied and handed to the low-priority thread that
writes the file, only to be dropped there, and the game's threads shared two
locks with that thread.

`dxmt-arm64ec-build.patch` applies after the DXMT patches above, for this engine
only. It lets DXMT link as ARM64EC libraries with LLVM-MinGW 20261117. It changes
no behaviour.

`dxmt-shader-list-growth.patch` applies after it, also for this engine only (the
Rosetta engine was built before it). DXMT reads a shader's
instructions into a packed list that grew by a fixed 1 KB step and copied the
whole list each time, so a large shader was copied many times over: reading
shaders spent three quarters of its time copying. The list now grows by half.
Overwatch creates its shaders on its render thread for about two minutes after it
starts, a few milliseconds every frame; a match that began in that time ran 5 to
8% slower on this engine. With the patch it does not.

`dxmt-fullscreen-query.patch` applies next, for this engine only. Overwatch asks
its swap chain every frame whether it is still fullscreen. DXMT's fixed-canvas
code answered through the window driver each time: it looked the driver's
function up by name, which searches every loaded library, and then waited for the
Mac's main thread. On the game's render thread that took about 0.4 ms of every
frame. The name is now looked up once and the answer is kept for 50 ms; a change
the swap chain makes itself asks again at once.

`dxmt-encoder-hold.patch` applies after it. A Metal encoder belongs to the
autorelease pool of the thread that makes it. When Wine ends a thread while a
pass is open, as it does while the game is quitting, the pool is drained and
Metal aborts the process because an encoder was released before it was ended:
macOS then reports that Overwatch quit unexpectedly. Each encoder is now held
from its creation to its end, so an early drain cannot release it.

`dxmt-staging-blocks.patch` applies next. DXMT copies what a game uploads into
32 MB staging blocks and uses a block again only while it is under about 0.6 s
old. Overwatch uploads about 40 MB a second in play, so a block took longer than
that to fill: each was used once and freed, and every uploaded byte landed on a
page that had never been touched. The blocks for uploads are now 2 MB and 4 MB,
small enough to come round again while they are warm. A larger upload gets a
block of its own size, as before.

`dxmt-hookable-methods.patch` applies next, for this engine only. Overlays and
anti-cheats hook Direct3D by writing an Intel jump over the first bytes of a
method they find in an object's method table. In this engine DXMT's methods are
ARM code, so the jump was read as ARM instructions and the game crashed at the
method's next call: the Korean build of Overwatch hooks
`IDXGIFactory::CreateSwapChain` and closed within seconds of starting (#104).
Every COM method is now built as Windows on ARM builds its own hookable
functions (`hybrid_patchable`). The method table holds a short x86-64 stub that
does nothing but jump to the ARM code, a hook is written over the stub, and
DXMT's own calls go through the stub too. Calls take as long as before.

`dxmt-async-pipelines.patch`, by Marazro (#102, #106), applies next, for this engine
only. It adds the renderer setting `d3d11.asyncPipelines`. DXMT has it off unless
it is set, and Recall sets it at each launch: this is Smooth shader loading in
Settings › Graphics, on unless the player turns it off. A draw whose pipeline is
still being compiled holds the whole frame until it is ready.
With the setting on, the draw is left out until then, if the game repeats it
every frame: a draw with a depth buffer and a pixel shader, without stream
output, whose shaders write no buffers or textures. A draw inside an occlusion
query and every other kind still wait. Compute pipelines start to compile when
the game creates the shader.

### Unused render targets

`dxmt-attachment-trim.patch`, by [@jxyz2298](https://github.com/jxyz2298) (#100), applies next with the two
fixes below, for this engine only. [PR #98](https://github.com/AsherJN/recall/pull/98) inspired the
approach. It adds the renderer setting `d3d11.trimUnusedRenderTargets`, which DXMT has off unless it is
set. Recall sets it at each launch: this is Efficient rendering in Settings › Graphics, on unless the
player turns it off.

DXMT can skip unused color targets to reduce memory traffic.
After merging render passes, DXMT checks which targets each draw can write to.
It keeps targets that need a clear and preserves the original slot numbers.
DXMT uses the original pass until all draws support the same layout.
The slimmer pipelines that needs are built only while nothing else is being built.

### Separate DXMT fixes

Both fixes apply with trimming on or off, and are @jxyz2298's too.

- `dxmt-default-dsv.patch` makes the default depth/stencil view writable when the caller omits the descriptor.
- `dxmt-queue-shutdown.patch` stops the command queue before DXMT releases the pipeline cache.
  It prevents a worker from waiting for itself during shutdown.

### Waiting for shaders

`dxmt-async-pipelines-waits.patch` applies last and changes how `d3d11.asyncPipelines`
waits. A pipeline that a frame waits for, with the shaders it needs, is compiled
before those nothing waits for; at the first sight of a map hundreds were ahead
of it. And a pipeline this Mac has compiled before is ready in a millisecond or
two, so a frame waits once for each, 5 ms in all at most, before a draw is left
out. A draw that writes only depth always waits, since a game may keep a shadow
map for more than a frame. With the setting off the order and the waits are what
they were. `tests/scheduler/run.py` checks the order. A pass that leaves a draw out
keeps all of its render targets: what only the missing draw writes would look unused.

Apply each patch once, in this order, first using `git apply --check`.
Do not combine them with historical candidate patch variants.
See [build status](../docs/BUILDING.md) and
[third-party notices](../THIRD_PARTY_NOTICES.md).

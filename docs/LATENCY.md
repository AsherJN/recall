# Where key-to-screen time goes in Recall

The map of Recall's two transport legs — a key reaching the game, and a finished frame reaching
the screen — stage by stage: what happens, where in the code, what each stage costs natively and
under Wine, and what has been tried. Mostly about what Recall adds around the game's own frame;
its frame rate is covered in [Frame rate](#frame-rate).

Measured by @Seglats (pull request #89) on an Apple Silicon MacBook with an LG 38GN950 at 160 Hz
(Adaptive-Sync off) and a wired 1 kHz keyboard. Medians unless marked.

The numbers come from his own measurement tools, which are not part of this repository: a
Direct3D 11 stand-in run under Wine with injected and real key presses, native test apps, a layer
probe, and automated practice-range sessions.

## The whole path at a glance

```
key down ──USB──▶ IOHID (kernel stamp) ──▶ WindowServer ──▶ Wine main thread
                                                             -[WineApplication sendEvent:]
     ──▶ macdrv event queue ──▶ game thread's next PeekMessage ──▶ wineserver ──▶ WM_KEYDOWN
     ──▶ the game's frame (its own work: out of scope)
     ──▶ IDXGISwapChain::Present ──▶ DXMT present pass + pacing ──▶ Metal command buffer
     ──▶ GPU done ──▶ Core Animation / WindowServer flip ──▶ display scan-out (6.25 ms top→bottom)
```

| leg | stage | native app | under Wine | lever | status |
|---|---|---|---|---|---|
| input | **frame stalls on key presses** (MacBook display's EDR steps) | none | ~half of all presses stall 30–60 ms; key→screen mean 31–36 ms | skip screen-parameter notices that change nothing Wine uses | **fixed** in `wine-winemac-activation.patch`: 17.4 ms in the stand-in, no stalls ([below](#key-presses-stall-the-game-the-edr-screen-parameter-storm)) |
| input | key → app's main thread (`sendEvent:`) | 6.4–6.9 ms (real keys); 3.8 (injected, fullscreen) | 2.6–3.6 (injected) | read keys with IOHIDManager on a thread: 0.05 ms | **built**: how Recall reads keys once Input Monitoring is allowed: −3.0 ms in the stand-in ([below](#keys-from-iohidmanager-built-and-measured-2026-12-03)) |
| input | Wine's main-thread handling | — | 0.11 ms | | negligible |
| input | main thread → game's window procedure | — | 2.1–4.1 ms, about half a frame of it the game's once-per-frame read | | measured |
| output | Present → GPU done | the game's GPU work | same | | out of scope |
| output | GPU done → on screen | 1.1 ms (arm64) | **3.5 ms → 1.8 ms** with `dxgi.framebufferOnly` | framebuffer-only layer | measured; not Recall's default: a player sets `dxgi.framebufferOnly = True` in Settings › Advanced › Custom renderer settings |
| output | scan-out | 0–6.25 ms by screen row | same | refresh rate only | fixed |

## Key presses stall the game: the EDR screen-parameter storm

Found 2026-12-02 with the stand-in (injected presses), Wine's own traces and win32u's display
log. **The largest input cost found, on a MacBook with its lid open.**

1. The built-in display's EDR headroom steps in hundredths (1.001, 1.002, …) while its brightness
   adapts, and macOS posts `NSApplicationDidChangeScreenParametersNotification` for every step,
   10–20 a second (frames, modes and work areas never change).
2. winemac answers each one in `cocoa_app.m` `-applicationDidChangeScreenParameters:` →
   `sendDisplaysChanged:FALSE`: a `DISPLAYS_CHANGED` event to every Wine process.
3. explorer.exe owns the desktop window, so it acts on them: `display.c` `macdrv_displays_changed` →
   `NtUserCallNoParam_DisplayModeChanged` → win32u `sysparams.c` `update_display_cache(TRUE)` → a
   forced display-device rebuild (`macdrv_UpdateDisplayDevices`, registry rewrite) under the
   `display_device_init` mutex and a new monitor serial. 434 rebuilds in 30 s, median 30 ms each,
   p90 74, max 117 (`WINE_DISPLAY_LOG`): the lock is held ~40 % of the time.
4. The game thread, reading its messages (`NtUserPeekMessage`), needs the display list for the
   key's hardware message; the serial is stale, so `lock_display_devices` re-reads the registry
   under the same mutex and waits for explorer (stack samples: 31 % of the game thread's time in
   `NtUserPeekMessage` → `NtWaitForSingleObject`). In Wine's trace the key reached wineserver and
   the next step (`ImmProcessKey`) came 10–60 ms later in 24 of 57 presses.
5. Result: about half of all key presses stall the frame loop for ~37 ms (up to 83). Native apps
   get the same notifications and are not affected.

**Fix** (in `patches/wine-winemac-activation.patch`, on top of the #53 activation fix):
`-applicationDidChangeScreenParameters:` compares the displays (`display_configuration()`: IDs,
bounds, modes) and each screen's frame and usable area with what Wine was last told, and returns
without `DISPLAYS_CHANGED` when nothing changed (counted as `screen_changes_unchanged` in the input
report). Stand-in, alternating stock / fix / #53-only engines, every press counted:

| engine | forced rebuilds per run | stalled presses | key → screen mean | median | p90 |
|---|---|---|---|---|---|
| stock | 242, 131 | ~48 % | 31.2, 36.2 | 19.7, 32.8 | 63.2, 65.2 |
| #53 only (control) | 242, 155 | ~42 % | 33.9, 32.8 | 22.2, 24.1 | 64.4, 63.4 |
| **with the fix** | **1** | **0 %** | **17.4** | **16.6** | **23.3** |

**In the game** (2026-12-02, practice range, no input in play, warm-up then stock / fix / fix /
stock): the storm is there too: stock **721–725
forced display rebuilds per session** (482 in the 300 s warm-up), the fix **1**. Frame pacing without
key presses was not better with the fix: one clean fix session had 110 frame spikes per minute
against 16–22 for stock (the other fix session included a 6-minute load in its window).

**Freezes after switching back (Command-Tab): the same storm.** An automated session (space
every 0.6–2 s, Command-Tab away for 4 s and back every ~20 s, a click into the game after returning):

| engine | first frame after each return | fullscreen exit applied | forced rebuilds | space presses stalled |
|---|---|---|---|---|
| stock (runtime 20261028.2, no #53) | 5.5 s, then nothing for 10+ s (three times) | yes, then a 34 s freeze | thousands | 11 of 25 |
| **#53 + EDR fix** | **0.25 s** (3 of 3) | **never** | **1** | **1 of 59** |

What happens without the fix: switching away makes Overwatch
ask to go windowed, which the canvas holds (`exit_held`); switching back makes the built-in display's
EDR headroom ramp, 136 screen-parameter notices in 6 s, and back-to-back forced display rebuilds
(30–120 ms each, from explorer and the game's own process) keep win32u's display lock held, so the
game draws nothing; after 3 s the held exit is applied (`EXIT_HELD_GRACE`, `cocoa_v1.m`), the window
leaves and re-enters macOS fullscreen, loses focus again, and the game stays frozen. With the fix
the game draws a quarter of a second after the return and the held exit is never applied.

**When the storm hits in the game.** Not all the time: in each stock session the ~720 rebuilds came in
the first ~50 s, from Battle.net opening through the game going fullscreen and its first 20–30 s of
menus, and none during the 90 s in the range. So it follows transitions (an app or fullscreen space
appearing makes the built-in display's EDR headroom ramp) and, presumably, ambient-light changes:
in play, the first half minute after starting or switching back into the game. In-game spikes are
2–3× likelier within 60 ms of a rebuild than at random moments (19–28 % against 9 %). In the first
30 s of frames: stock sessions with the storm had 95 and 142 frames over 25 ms, the fix sessions 49
and 52 (loading falls in the same window for both; the stock warm-up, whose storm ended before its
first frame, had none). In the range itself, with no storm, stock and fix match (15–18 and 20–48
spikes per minute, game variation).

**Idle frame spikes: the fix is smoother, not worse.** An early, small comparison suggested the fix
added idle spikes (15–44 per minute against 0–9); a timed build showed its handler takes under 1 ms
and no spike falls near a notice. The proper A/B (frames only, stock / #53 control / fix alternating,
three rounds each in the same storm):

| engine | spikes per minute | 1 % low fps | forced rebuilds per run |
|---|---|---|---|
| stock | 17, 156, 43 | 124, 106, 119 | 244, 193, 213 |
| #53 control | 36, 120, 118 | 120, 107, 108 | 231, 192, 212 |
| **fix** | **7, 67, 20** | **122, 112, 121** | **1, 1, 1** |

The early difference was run-to-run variation as the storm's strength changed; under the same storm
the rebuilds disturb frames even without key presses, and the fix removes that too. The single game
fix session with 110 spikes per minute is the same kind of variation until a longer A B A says
otherwise.

**Input with the fix** (stand-in, no stalls): press →
Wine's main thread 3.2 ms, Wine's handling 0.11, main thread → window procedure 2.2 ms with a
once-per-frame read but **0.37 ms with `poll`** (the stand-in reading messages every ~0.2 ms): Wine's
own transport is ~0.5 ms; the rest is macOS delivery and the game's own read. esync: no gain;
`framebufferOnly` −1.4 ms key → screen.

**Confirmed in the game** with the fix and `dxgi.framebufferOnly` on (the same automated session
with Command-Tab): first frame 0.26, 0.25 and 0.24 s after three returns, no held exit applied, 0 of
63 space presses followed by a >25 ms gap, 1 display rebuild, GPU end → shown 1.92 ms.

## Input: key to the game

### 1. Keyboard → kernel → WindowServer → the app

The keyboard reports over USB at 1 kHz; IOHID stamps the report in the kernel. WindowServer turns
it into a CGEvent and routes it to the frontmost app's event port. AppKit's main thread picks it up
on its next run-loop turn and calls `-[NSApplication sendEvent:]`.

Measured natively (against the kernel's stamp, real keys, fullscreen with Game Mode, rendering):

| where the key is seen | median | p90 |
|---|---|---|
| IOHIDManager on its own thread | 0.05 | 0.07 |
| CGEventTap at the HID or session tap | 1.7–2.2 | 3.5–4.4 |
| GameController `GCKeyboard` | 5.9–6.4 | 10–14 |
| `-[NSApplication sendEvent:]` (main thread) | 6.4–6.9 | 11–15 |

Almost all of the ~6.5 ms is WindowServer routing plus waiting for AppKit's main thread. Karabiner
(it seizes the keyboard and re-posts presses through a virtual keyboard) costs nothing measurable.
Turning AppKit's update cycle off (`NSApplicationUpdateCycleEnabled`, Wine's
`WINEMAC_APPKIT_UPDATE_CYCLE=0`, which Recall sets on every launch) changed little natively.

### 2. Wine's main thread

Code (winemac.drv, `dlls/winemac.drv/` in the Wine sources):

- `cocoa_app.m` `-[WineApplication sendEvent:]` → `-[WineApplicationController handleEvent:]`:
  mouse moves, mouselook and hot keys are handled here; a key-down is passed to its window's
  `sendEvent:`.
- `cocoa_window.m` `-[WineWindow sendEvent:]` routes key-downs straight to the first responder's
  `keyDown:` (bypassing Cocoa's keyboard navigation) → `-[WineContentView keyDown:]` →
  `postKeyEvent:` → `postKey:pressed:modifiers:event:`, which builds a `KEY_PRESS` macdrv event
  (key code, modifiers, the NSEvent's time) and posts it to the window's event queue.
- `cocoa_event.m` `-[WineEventQueue postEvent:]` → `signalEventAvailable` writes one byte to the
  queue's pipe so a waiting game thread wakes.

Wine's own handling on the main thread is ~0.1 ms (timed with a hook on `sendEvent:`).
With injected presses (no keyboard: posted at the HID event tap), a key
reaches Wine's main thread 2.6–3.6 ms after posting, the same as a native fullscreen app's
`sendEvent:` (3.8 ms): macOS delivers to Wine as fast as to any app.
esync, Game Mode off, `WINEMAC_APPKIT_UPDATE_CYCLE=0` and no `TranslateMessage` made no difference
beyond noise.

### 3. Into the game thread and wineserver

- The game thread drains its macdrv queue only when it asks for messages: `PeekMessage`/
  `GetMessage`/`MsgWaitForMultipleObjects` call the user driver's `ProcessEvents`
  (`event.c` `macdrv_ProcessEvents`) → `macdrv_handle_event` → `keyboard.c` `macdrv_key_event`
  (Mac key code → virtual key and scan code) → `macdrv_send_keyboard_input` →
  `NtUserSendHardwareInput` → wineserver, which queues `WM_KEYDOWN` for the thread → the same
  `PeekMessage` returns it → `DispatchMessage` → the window procedure.
- A game reads input once per frame, so a key waits on average half a frame for that read. That
  wait is the game's design, and happens on Windows too.

### Keys from IOHIDManager: built and measured (2026-12-03)

In `patches/wine-winemac-activation.patch`, on only with `WINEMAC_KEY_SOURCE=hid` and Input
Monitoring (unset or `appkit`: AppKit's path). The worker sets it on every launch: Faster key
response, a switch through Recall 1.6.7, is how Recall always works from 2.0. Without Input
Monitoring, which the High-precision mouse asks for, keys come through AppKit as before. Real key
presses (press times are the kernel's IOHID stamps), Wine stand-in, two rounds each:

| | key → screen | press → window procedure (median) |
|---|---|---|
| AppKit keys | 15.87 ± 1.36 ms | 5.29 ms |
| **IOHID keys** | **12.85 ± 0.91 ms** | **2.37 ms** |

−3.0 ± 1.6 ms, beyond the noise; no stalls either way. The 2.37 ms left is mostly the stand-in's
once-per-frame read. Each key went down once and up once (WM_KEYDOWNs = HID deliveries; AppKit's
key-down copies dropped, its key-up copies skipped because the key is already released). Confirmed
in the game (IOHID keys on, `framebufferOnly`, the automated session with Command-Tab): first frame
0.24–0.25 s after three returns, 0 of 60 presses stalled, 3 display rebuilds, GPU end → shown
1.46 ms.

### Mouse while aiming (2026-12-03)

With raw input on (the stand-in hides and re-clips the cursor every 100 frames, as a game does; winemac's
input report shows `"mode":"raw"`) and the High-precision mouse, real strokes and clicks
(winemac's `WINEMAC_MOUSE_LOG`):

| step (medians) | click (86) | stroke start (71) |
|---|---|---|
| mouse report (kernel stamp) → winemac's HID callback | 0.08 | 0.08 |
| HID callback → posted to the game window's queue | 0.04 | 0.04 |
| posted → window procedure | 1.91 | 1.85 |
| **mouse → game** | **2.02** | **1.99** |

winemac adds ~0.12 ms; the rest is mostly the game's once-per-frame read, as for IOHID keys (2.37 ms).
Nothing left to fix on this path.

### Design notes for the IOHID keys

Saves the ~6.5 ms between the keyboard and AppKit's main thread (native: IOHIDManager on its own
thread sees a key 0.05 ms after the kernel's stamp, `sendEvent:` 6.4–6.9 ms; camera −9.1 ± 3.6 ms).
It does not touch the stall above, which happens later, on the game thread, so both are needed.

Where: `cocoa_window.m` (`macdrv_hid_keys_start`), beside the High-precision mouse's IOHID code in
`cocoa_app.m`, which already solves device matching, Input Monitoring and Rosetta.

- A keyboard IOHIDManager (usage page 7) on its own queue; each key-down/up becomes a `KEY_PRESS` /
  `KEY_RELEASE` macdrv event posted straight to the key window's queue (as `postKey:` does), with the
  HID usage mapped to the Mac key code (`kVK_*`, a fixed table; Wine maps key codes to virtual keys
  per layout as before).
- Delivered only while it is safe, else AppKit's copy is used as before: Recall's process is the
  active application and its key window is a Wine window; no secure text input is on; Command is
  not held (shortcuts and Command-Tab stay with AppKit); fn (Globe) is not held; and the key with
  the modifiers held is not an enabled macOS shortcut (Control-Space for the input source, for
  example), because macOS acts on those and gives the application nothing.
- The top row stays with AppKit: an Apple keyboard reports F1–F12 whether or not macOS then makes
  the key brightness or volume, so reading them from IOHID would send the game an F-key with every
  volume change. Keys whose code depends on the keyboard type (ISO section/grave) stay with AppKit
  too.
- AppKit's copy of a key HID delivered is dropped. The two copies are matched by when the keyboard
  sent the key, not by when each arrived: AppKit's event carries that time, while the main thread
  can be hundreds of milliseconds late. A copy that arrives after the key's opposite event has
  already gone to Wine with a later time is dropped as well, so a press delivered after its own
  release cannot leave the key held in the game.
- Repeats (`isARepeat`) still come from AppKit, and modifier changes and Caps Lock still come from
  `flagsChanged:`, so modifier state stays in one place.
- Chosen by `WINEMAC_KEY_SOURCE=hid`, which the worker sets; the input report counts HID keys
  delivered and the copies dropped on either side.

Testing needs real presses: injected keys never pass through IOHID.

### Open: a slow frame after each shot (~7 ms per press on average)

In the confirmation session (fixes installed, space every 0.6–2 s in the range), 49 of 63 presses
were followed by one slow frame (17–20 ms against a 4.0 ms
median): extra time median 8.6 ms, worst 16.4 ms, about 7 ms averaged over all presses. The slow
frame starts 21 ms after the press (15–28 ms), so it is most likely the frame that shows the shot,
and its extra time adds to that press's latency. Whose cost it is is not measured yet: the game's
own work for the shot (effects, tracer), or Rosetta/DXMT (first use of pipelines or resources,
encoding), or Wine's audio path playing the shot's sound on the game thread. Most likely Rosetta or
DXMT; a session with Wine's audio driver off, and one with `DXMT_FRAME_LOG` (encode, drawable and
pipeline waits per frame), would tell.

Tested 2026-12-03:
- **Not the audio:** with Wine's audio driver off, presses were still followed by a slow frame (62 %,
  against 51–78 % with audio and 18–42 % at random moments).
- **DXMT waits for a drawable:** `DXMT_FRAME_LOG` on the slow frames after presses: present interval
  10.3 ms (4.3 normally), DXMT's frame-latency wait 4.7 ms (0 normally), and inside the frame's
  `encode` a `next_drawable` wait of ~9.3 ms in half of them. All three drawables are still held by
  Core Animation / the display when the shot frame wants one, so the frame waits for a free buffer.
- **Not compositing:** the layer probe logged the compositing status every 20 ms through a session of
  shots: direct the whole time in the range.
- **So it is GPU work:** DXMT's frame-latency wait on the slow frames (4.7 ms, 0 normally) is the game
  thread waiting for the previous frame's GPU work (`dxgi.maxFrameLatency = 1`), and a drawable is
  free only once the GPU is done with it. The shot frames take longer on the GPU: the shot's rendering
  (muzzle flash, tracer, effects) through DXMT and Metal. Not Rosetta (CPU code), not Wine's audio,
  not the display path. Whether DXMT renders these effects slower than the game needs (e.g. a shader
  variant or pass that is expensive on Apple GPUs) needs a GPU capture of a shot frame (Metal System
  Trace / Xcode GPU capture) to see which passes grow. Four drawables are not possible (Core
  Animation's maximum is 3; `DXMT_CANVAS_DRAWABLES` takes 2 or 3).

## Output: finished frame to the screen

### 4. DXMT's present

- `src/d3d11/d3d11_swapchain.cpp` / `src/dxgi/dxgi.cpp`: `IDXGISwapChain::Present`; with
  `dxgi.maxFrameLatency = 1` the game waits for the previous frame's GPU work before it continues.
- `src/dxmt/dxmt_presenter.cpp`: acquires the drawable (`nextDrawable`), draws the swap chain into
  it (the present pass; `dxgi.sharpPresentation` uses a sharp scaler), `presentDrawable`, commits.
  Present pacing (`dxgi.presentPacing`, mode 3, 1 ms margin) sleeps the game thread so its next frame
  samples input later at the same GPU load.
- Layer setup (also `dxmt_presenter.cpp`): pixel format from the swap chain, sRGB colorspace,
  `displaySyncEnabled` off, three drawables, and `framebufferOnly` from `dxgi.framebufferOnly`.
- `dlls/winemac.drv/cocoa_v1.m` (`wine-v1-canvas.patch`): the fixed fullscreen canvas the Metal
  view lives in (`dxgi.nativeFullscreen`, `dxgi.fullscreenCanvasWidth/Height`).
- `src/winemetal/unix/display_log.c`: `DXMT_DISPLAY_LOG`, per frame the request time, GPU start/end
  and Metal's `presentedTime` (what every output number here is read from).

### 5. GPU done → on screen

After the GPU finishes, Core Animation hands the drawable to WindowServer, which flips it to the
display (directly, when the layer qualifies) without waiting for a refresh (display sync off).

| | framebufferOnly off | on |
|---|---|---|
| native arm64 probe | 1.11 | 1.75 |
| native **x86_64** probe (Rosetta), ~330 fps | 2.48 | 0.98 |
| x86_64 probe at ~220 fps | 4.10 | 1.27 |
| Wine stand-in | 3.64 | 1.88 |
| **Overwatch, practice range** | **3.53** (p95 6.53) | **1.78** (p95 4.30) |

Wine runs as an x86_64 process under Rosetta, and there a layer that is not framebuffer-only costs
1.4–2.8 ms more (more at lower frame rates); on arm64 it is the opposite, which is why DXMT upstream
leaves it off. Both are presented directly (layer probe: compositing status 0 in 100 % of samples).
Measured with it on, fps unchanged. Recall's profile (`config/dxmt-source60-1200.conf`) does not set
it; a player can, with `dxgi.framebufferOnly = True` in Settings › Advanced › Custom renderer
settings. ~0.6 ms remains
between the stand-in and the x86 probe, unexplained and not worth chasing for now.

Ruled out on this leg (no effect or worse): the sharp present pass, canvas size, pacing on/off and
its margin, two drawables, frame latency 2, swap chain formats (RGB10A2 and XR +0.8 ms natively),
Wine's window details (layer tree, mask, display link, surface pushes, cursor), GPU contention,
thread priorities (`docs/THREAD_SCHEDULING.md`). `dxgi.nativeFullscreen = False` costs +4.8 ms.

### 6. Scan-out

The panel draws a refresh top to bottom in 6.25 ms at 160 Hz; a spot halfway down appears ~3 ms
after the flip. Only a higher refresh rate changes this.

## Frame rate

With the transport legs done (keys and mouse reach the game in ~2 ms), the next lever is the game's
frame time: a key waits on average half a frame for the game's input read, then a whole frame of
work, so roughly 1.5 × the frame time sits in key-to-screen.

**The GPU limits the frame rate** at the player's settings (Low preset, 3840 × 1600, render scale
100 %, cap 320). Practice range, active runtime with the fixes and `dxgi.framebufferOnly`, two runs
each in A B B A order (GPU busy from the IO registry's `Device Utilization %`, sampled every
0.25 s):

| render scale | fps | frame ms | p99 | 1 % low | GPU busy | GPU → screen |
|---|---|---|---|---|---|---|
| 100 % | 249 | 4.01 | 6.26 | 130 | 90 % | 1.50 |
| 75 % (`MaxWorldScale`) | 300 | 3.33 | 5.20 | 149 | 76 % | 2.04 |

- In the frame log the game thread spends ~3.4 ms of a 4.4 ms frame waiting on a GPU event query
  (`event_wait_us`, 3 polls a frame) and ~1.1 ms on its own work.
- 44 % fewer pixels cut the frame time only 17 %: at 75 % the GPU is no longer full (76 %) and 30 %
  of frames sit at the 320 cap (3.0–3.25 ms apart), so the cap and the CPU side take over.
- GPU → screen rose 0.5 ms at the higher rate (more frames wanting one of the three drawables).
- **What it is worth:** 0.68 ms less frame time ≈ 1.0 ms less key-to-screen (1.5 ×), minus the
  0.5 ms GPU → screen: about **0.5 ms net** for 50 more fps. Frame rate is a weak lever from here;
  what remains per frame is GPU work, so the levers are fewer pixels (render scale, MetalFX — whose
  own per-frame cost has to be measured at this rate) or cheaper GPU work in DXMT (needs a GPU
  capture; the same capture would explain the slow frame after a shot).
- **DXMT's present pass is not a hidden cost.** In the game its command buffer spans 0.75 ms a frame,
  but that includes waiting for the game's rendering: the stand-in at 3840 × 1600 (1:1
  copy) measures 0.19 ms with no rendering of its own and 0.78 ms (0.53–1.16) under heavy
  rendering. The copy itself is ~0.19 ms, ~5 % of a frame.
- The ~10 % of GPU idle at 100 % is where CPU and GPU take turns (`dxgi.maxFrameLatency = 1`);
  frame latency 2 would fill it but queues a frame, which costs more latency than it saves.

### Detail settings and the game's upscaler (2026-12-03)

Practice range, cap 600, every preset line set (picking a preset in the file alone changes only
`GFXPresetLevel`, not the detail lines).

| settings | pixels | fps | 1 % low | GPU busy | GPU → screen |
|---|---|---|---|---|---|
| Ultra 82 % | 4.1 MP | 177 | 98 | 83 % | 2.76 |
| Ultra 100 % | 6.1 MP | 130 | 74 | 92 % | 2.62 |
| Ultra 117 % | 8.4 MP | 121 | 75 | 98 % | 2.42 |
| Low 100 % | 6.1 MP | 257 | 131 | 91 % | 1.45 |
| Low 82 %, HighQualityUpsample 0 | 4.1 MP | 291 | 143 | 81 % | 1.99 |
| Low 82 %, HighQualityUpsample 1 | 4.1 MP | 273 | 137 | 85 % | 1.84 |

- 117 % is suspect (38 % more pixels, 7 % slower).
- HighQualityUpsample 1 costs ~0.23 ms a frame more than 0. At Low most of the frame is not
  per-pixel work: a third fewer pixels cut it only 12 % (27 % at Ultra).
- GPU → screen grows with GPU load (1.45 ms at Low, 2.4–2.8 at Ultra), not with frame rate.
  For latency, Low at 100 % is the best setting measured.

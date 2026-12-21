# Architecture and development

The Windows client and game run through Wine under Rosetta. DXMT translates
Direct3D 11 rendering into Metal. A modified Wine Mac window driver maintains
the game canvas through fullscreen and focus transitions. Pipeline preparation
uses locally learned recipes; it cannot prepare effects never encountered before.

Current launch policy uses three drawables, eight normal-priority compiler
workers, DXGI maximum frame latency one, normal Wine presentation, frame pacing
mode 3 with a 1 ms margin, and shader variants prepared when the game creates
its shaders. It preserves the saved game FPS limit.

Overlay presentation (`DXMT_CANVAS_OVERLAY`, which hosts the game's Metal view in a borderless
window above Wine's) stays off and is not a player option. It was tested end to end on 2026-11-30
and not pursued, because:

- **No latency gain where it was measured.** Space bar to screen on a 160 Hz LG 38GN950, filmed at
  240 fps and averaged over 70-90 presses each (a camera script, not in the repository): 52.5 ± 1.9 ms off,
  52.7 ± 1.3 ms on. DXMT's display log agreed: the same GPU-to-screen and submit-to-screen times
  (about 2 minutes of practice range per run).
- **The presentation step is a small part of the total.** Of about 52 ms from key to screen, the few
  milliseconds the overlay can save sit in the compositor; the rest is the keyboard, the game and
  Wine's input path, which it does not touch.
- **macOS composites it anyway on that monitor.** It presents no app directly there (also found by
  SteamDriver), so the overlay takes the same path as Wine's own window.
- **It made frame times rougher.** About twice the frame-time spikes, and lower 1 % and 0.1 % lows, in
  both measured pairs, with no change in held frames on screen.
- **The built-in screen's gain is uncertain.** `tests/presentation/display_path_probe.m`
  (PROBE_SCREEN picks the screen) shows the overlay reaching the direct path more often there, but
  the probe's imitation of Wine's window reached it too in many passes (about 57 % against 44 % of
  frames on average, both swinging widely), and it was not measured in the game.
- **It needed driver work to behave**, now in `wine-v1-canvas.patch` so the option works when someone
  measures it again. Before, it capped the game at 120 fps: moved into a window ordered in at the
  same moment, the layer got no presentation times and 120 drawables a second (the throwaway warm-up
  window did not help). The empty overlay is now ordered in first and the view moved in about 0.1 s
  later (16 ms was enough in the probe); the view goes back to the Wine window when focus leaves and
  is attached again on return; and the overlay joins only the fullscreen Space, not all Spaces, so
  it no longer hangs over the Space the player swipes to. Tested in game on the LG: full frame rate,
  clean returns after Cmd-Tab and a minute away.

Removing the overlay code entirely was considered and not done: it runs through
`wine-v1-canvas.patch` and `wine-winemac-activation.patch` around the fullscreen canvas every player
uses, so taking it out risks that canvas for code that is off.

The map of both latency legs, stage by stage with code locations and every measured cost, is
`docs/LATENCY.md`. Where key-to-screen time goes, measured stage by stage with native test apps before changing Wine
or DXMT, is in `docs/LATENCY.md`: the one large saving found is reading keys from
IOHIDManager instead of AppKit's main thread (about 6–9 ms). On the presentation side, Wine runs
under Rosetta, where a Metal layer that is not framebuffer-only costs ~1.75 ms between the GPU
finishing a frame and the frame being on screen (`dxgi.framebufferOnly = True` removes it; measured
in the game, no frame-rate cost). Why thread priorities are not a lever under Wine (threads
lose their QoS class to wineserver's Mach policies): `docs/THREAD_SCHEDULING.md`.

Layout:

- `app/` — the SwiftUI Mac app: setup wizard, launch, settings, support and
  in-app updates.
- `scripts/` — portable runtime build pipeline, native setup worker sources,
  release packaging, and developer analysis tools.
- `patches/` — the DXMT and Wine integration patches against pinned upstream commits.
- `tests/` — deterministic Python tests plus native fixtures.
- `config/` — DXMT profiles.
- `licenses/` — upstream license texts.

Good first places to look: `app/Sources/Brand.swift` for the app's name and
links, `app/Sources/SetupService.swift` for the setup flow,
`scripts/portable_setup.m` for the native worker, and `patches/` for the
rendering and window-driver changes.

## Quick start: build the app

To work on the Mac app (its screens, setup and settings), you don't need to
build the Wine engine. Build the app around the engine from the matching Recall
release. You need Apple's Command Line Tools (`xcode-select --install`), git and
Python 3.10 or later.

1. Clone the repository. `main` matches the latest release; for an earlier one,
   check out its tag, for example `git checkout v1.4.0`.

   ```sh
   git clone https://github.com/AsherJN/recall.git && cd recall
   ```

2. Copy the engine out of the Recall app of the same version. If the Recall you
   have installed is a different version, download the matching one from
   [Releases](https://github.com/AsherJN/recall/releases).

   ```sh
   mkdir -p runtime
   cp /Applications/Recall.app/Contents/Resources/runtime.tar.gz runtime/
   ```

3. Fetch the shader preparation source once. This clones DXMT at its pinned
   commit and applies the project's patches; it needs no other tools.

   ```sh
   python3 scripts/build_portable_dxmt.py --workspace runtime/dxmt --source-only
   ```

4. Build the app. Each build needs a new `--output`; earlier ones are kept.

   ```sh
   python3 scripts/build_native_app.py --output runtime/build/Recall.app --workspace runtime/dxmt
   ```

5. Quit the installed Recall, then open your build with
   `open runtime/build/Recall.app`. It uses the same data folder as the installed
   app, so it sets up and plays the same way. To look at screens without touching
   your installation, build with `--preview` and open it with
   `open runtime/build/Recall.app --args --preview-state welcome`; its Preview menu
   switches between screens and between light and dark appearance.

The build stops if the engine or the shader preparation source isn't the exact
one this version of the app was tested with, and says what to fix. To try your
own engine in a personal build, build it as [BUILDING.md](BUILDING.md) describes,
then set `runtimeArchive`, `runtimeVersion` and `runtimeSHA256` in
`app/Resources/release.json` to match it. Don't share a build made that way.

The portable tests require Python 3.11 or later. You do not need the game or
the engine. Run `python3 tests/run_portable.py`.

Run the Mac app's setting/launch race regression with
`python3 tests/run_advanced_settings.py`; it uses a temporary app and fixture
worker without changing an installed Recall environment.

## Contributing

Keep changes focused, preserve upstream attribution, and describe relevant
validation. Use synthetic fixtures for tests; never submit game files, installed
Windows environments, accounts, credentials, private paths, or learned caches.
Support claims require actual game evidence on the stated hardware and OS.

`tests/run_portable.py` selects tests that can run without proprietary components,
the installed runtime, or private playtest logs. Remaining tests are retained as
developer fixtures and have explicit prerequisites; see [BUILDING.md](BUILDING.md). The source
audit scans all reachable commit contents and metadata, and complements manual
review. It is not a guarantee that arbitrary text contains no sensitive data.

When contributing changes to a third-party project, follow that project's own
contribution policy. This integration repository does not claim authorship of
upstream rendering or compatibility implementations.

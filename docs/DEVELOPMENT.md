# Architecture and development

The Windows client and game run through Wine. From Recall 2.0 the default engine
runs the game's Intel code with FEX, without Rosetta; the earlier engine, which
runs under Rosetta, is still included. DXMT translates
Direct3D 11 rendering into Metal. A modified Wine Mac window driver maintains
the game canvas through fullscreen and focus transitions. Pipeline preparation
uses locally learned recipes; it cannot prepare effects never encountered before.

Current launch policy uses three drawables, eight normal-priority compiler
workers, DXGI maximum frame latency one, normal Wine presentation, frame pacing
mode 3 with a 1 ms margin, and shader variants prepared when the game creates
its shaders. It preserves the saved game FPS limit. Diagnostic overlay presentation has
a known focus-return failure and is not a supported player option.

Where key-to-screen time goes, stage by stage, with what was measured and what was tried, is in
[LATENCY.md](LATENCY.md). Why thread priorities are not a lever under Wine is in
[THREAD_SCHEDULING.md](THREAD_SCHEDULING.md).

Layout:

- `app/` — the Recall 1.x Mac app (SwiftUI): setup wizard, launch, settings,
  support and in-app updates. The Recall 2 app's code is not in this repository;
  the engine, the setup worker and the build recipe it runs on are.
- `scripts/` — portable runtime build pipeline, native setup worker sources,
  release packaging, and developer analysis tools.
- `patches/` — the DXMT and Wine integration patches against pinned upstream commits.
- `tests/` — deterministic Python tests plus native fixtures.
- `config/` — DXMT profiles.
- `licenses/` — upstream license texts.

Good first places to look: `scripts/portable_setup.m` for the native worker,
`patches/` for the rendering and window-driver changes, and
[BUILDING.md](BUILDING.md) for how both engines are built.

## Quick start: build the 1.x app

The app in `app/` is Recall 1.x's, as released in 1.6.7. You don't need to build
the Wine engine to build it: build it around the engine from Recall 1.6.7. You
need Apple's Command Line Tools (`xcode-select --install`), git and Python 3.10
or later.

1. Clone the repository and check out the 1.6.7 release. `main` carries the
   engine source of the latest release; the tags up to `v1.6.7` hold the 1.x
   releases, each with the app and engine source that belong together. The app
   built from this tag names itself 1.6.3.

   ```sh
   git clone https://github.com/AsherJN/recall.git && cd recall
   git checkout v1.6.7
   ```

2. Download Recall 1.6.7 from
   [Releases](https://github.com/AsherJN/recall/releases/tag/v1.6.7), open the
   disk image and copy the engine out of that app. Recall 2's engine does not fit
   this app.

   ```sh
   mkdir -p runtime
   cp /Volumes/Recall/Recall.app/Contents/Resources/runtime.tar.gz runtime/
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

5. To look at screens without touching your installation, build with `--preview`
   and open it with `open runtime/build/Recall.app --args --preview-state welcome`;
   its Preview menu switches between screens and between light and dark appearance.
   A build without `--preview` uses the same data folder as an installed Recall.
   Don't open one on a Mac with Recall 2 installed: the 1.x app can't run an
   installation Recall 2 has set up.

The build stops if the engine or the shader preparation source isn't the exact
one this version of the app was tested with, and says what to fix. To try your
own Rosetta engine in a personal build, build it as [BUILDING.md](BUILDING.md) describes,
then set `runtimeArchive`, `runtimeVersion` and `runtimeSHA256` in
`app/Resources/release.json` to match it. Don't share a build made that way.

The portable tests require Python 3.11 or later. You do not need the game or
the engine. Run `python3 tests/run_portable.py`.

Run the Mac app's setting/launch race regression with
`python3 tests/run_advanced_settings.py`; it uses a temporary app and fixture
worker without changing an installed Recall environment.

## Contributing

Engine changes are welcome as pull requests against `main`: the patches, the
setup worker, the build scripts and their tests. If a change needs something in
the Recall 2 app, such as a switch in Settings, describe in the pull request how
you'd see it there. The change is tested, the switch is added to the app, and
you are credited in the next release's notes. Ideas for the app itself are
welcome as a
[feature request](https://github.com/AsherJN/recall/issues/new?template=feature_request.yml)
or in the [Recall Discord](https://discord.gg/pexasKezCn).

To try a rendering change in the game, put your own `d3d11.dll` in an installed
engine, as [BUILDING.md](BUILDING.md#the-fex-engine) describes. A pull request
that adds a DXMT option also regenerates `app/Sources/RendererEngineSettings.swift`
with `python3 scripts/renderer_settings.py`; `tests/test_renderer_settings.py`
checks it.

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

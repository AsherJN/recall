# Building from source

Players don't need any of this. [Download the app](https://github.com/AsherJN/recall/releases/latest)
instead. This page is for developers who want to rebuild the runtime or the app.

The release runtime is built from pinned upstream sources by the portable build
scripts, then assembled and signed. The Mac app is built with command-line Swift
tools; no Xcode project is required. The older development-checkout tools in
this tree assume a locally prepared engine and toolchain and are kept for
reference.

## Source identities

| Source | Exact input |
|---|---|
| DXMT | `https://github.com/NerRobDog/dxmt`, commit `c5dc3a0dfe9108e667da43de871324bd298c9c02` |
| DirectX headers | `https://github.com/misyltoad/mingw-directx-headers`, submodule commit `9df86f2341616ef1888ae59919feaa6d4fad693d` |
| NVIDIA NVAPI headers (MIT) | `https://github.com/NVIDIA/nvapi`, DXMT submodule commit `d08488fcc82eef313b0464db37d2955709691e94` |
| Wine | `https://media.codeweavers.com/pub/crossover/source/crossover-sources-26.3.0.tar.gz`, `sources/wine` subtree |
| Engine recipe reference | Soju commit `3a350b32bf906dd2a509b18c642a5a2676de022a`, `engine-v1.5` |
| LLVM / Windows compiler | LLVM 15.0.7 x86_64; llvm-mingw 20251216 UCRT macOS universal |
| Other build tools | Bison 3.8.2, Python 3.11+, Meson/Ninja, Apple Command Line Tools (macOS 26.5 SDK) and Metal compiler |

Use the pinned commits for DXMT and its DirectX and NVAPI submodules.
Apply the DXMT patches in the order shown in [SOURCES.json](SOURCES.json).
The [patch guide](../patches/README.md#dxmt) explains each change.

Extract the Wine source and apply, once each and in this order,
`patches/wine-v1-canvas.patch`, `patches/wine-mouselook.patch`,
`patches/wine-portable-directory-boolean.patch`, Soju's
`ncrypt-persisted-keys.patch`, `patches/wine-server-registry-save.patch`,
`patches/wine-ntdll-syscall-log.patch`, `patches/wine-win32u-display-log.patch`,
`patches/wine-winemac-activation.patch`, `patches/wine-audio-devices.patch`,
`patches/wine-service-security.patch`, `patches/wine-winebus-xinput-any-pad.patch`,
`patches/wine-xinput-hotplug-check.patch`, `patches/wine-speech-status.patch` and
`patches/wine-text-to-speech.patch`. `build_portable_dxmt.py` and
`build_portable_runtime.py` apply them for you and check each one's SHA-256.
The two `v1` filenames identify the complete integration patches; do not layer
older candidate patches on them.

Xcode 27 installs the Metal compiler as a separate download
(`xcodebuild -downloadComponent MetalToolchain`). `scripts/portable_metal.py`
compiles DXMT's shaders from standard input so no build path ends up in the
compiled shader. Without the Metal toolchain, `DXMT_METAL_CACHE` can name a
folder of outputs made earlier through the same wrapper from byte-identical
shader sources (`<sha256 of input>.air` and `.metallib`); a missing entry stops
the build.

NVIDIA's loader, part of the game, loads DXMT's DLSS stand-in (`nvngx.dll`) only
when it carries an Authenticode signature, and never checks who signed it.
`build_portable_dxmt.py` signs it with the certificate in `runtime/signing/recall-nvngx`;
make your own once with `python3 scripts/sign_pe.py create-certificate
runtime/signing/recall-nvngx` (it needs OpenSSL 3). Keep the keys out of git.

From each clean source directory, use `git apply --check` before applying the
corresponding patch. Absolute patch paths are supported. The publisher's source
preview verification checks the patches against their recorded bases. Patch
application is source reconstruction evidence, not a clean full-runtime build.

## The FEX engine

Recall 2.0's default engine runs without Rosetta: Wine 12 for Apple silicon,
FEX for the game's Intel code, and DXMT. `docs/fex-engine-inputs.json` pins its
inputs: the Wine 12.0-rc1 archive, FEX at the tag `FEX-2612` with eight of its
submodules, DXMT at the commit above, the libraries Wine loads (GMP, Nettle,
GnuTLS, FreeType, libinotify and SDL2), LLVM-MinGW 20261117 and LLVM 15.0.7 for
arm64. `patches/wine12-mac-port.patch` and `patches/fex-mac-port.patch` are
Alexander Theißen's Mac ports of Wine 12 and FEX. The Wine build then applies
`wine12-recall.patch` and `wine-text-to-speech.patch`, and the FEX build
`fex-recall.patch`, `fex-buffer-recheck.patch` and `fex-cache-full.patch`, in that order.

```sh
python3 scripts/build_fex_engine.py all --workspace <folder> \
    --llvm-mingw <llvm-mingw-20261117-ucrt-macos-universal> \
    --llvm15 <clang+llvm-15.0.7-arm64-apple-darwin22.0> \
    --tools <a folder with cmake, ninja, meson and bison> \
    --identity "Developer ID Application: ..." --profile <provisioning profile>
python3 scripts/assemble_fex_runtime.py --version fex-YYYYMMDD.N --output <folder> ...
```

`build_fex_engine.py` downloads and checks the source archives, applies the patches
and builds the libraries, Wine (for arm64ec, aarch64 and i386), FEX and DXMT with
the Command Line Tools and the macOS 26.5 SDK, for macOS 26.0. It prints the
`assemble_fex_runtime.py` command, which packs the engine, bundles the libraries,
signs every file and checks that no file names the build machine.

Wine's loader needs Apple's `com.apple.developer.cross-architecture-support`
entitlement, which lets one process run Intel code beside native code. Apple grants
it to a developer team, with a provisioning profile; without it macOS does not start
the loader. DXMT's Metal shaders need Xcode's Metal toolchain, or `--metal-cache`
with shaders compiled before.

To try a `d3d11.dll` of your own in an engine, build it with DXMT's full
`meson compile`, which also marks each library as Wine's own, or mark it yourself with
`winebuild --builtin d3d11.dll`. Wine passes over a library without the mark and says
nothing: it uses the copy in the installation's `system32` instead of yours, and if
that copy has no mark either, Overwatch closes at once with exit code 0xC0000135.

`tests/engines/run.py` checks both engines on one installation without a game: a new
installation on one engine, a switch to the other and back, and after each step
small Windows programs, whether one can hook Direct3D as overlays and anti-cheats do,
the record a program leaves as it ends, text to speech, sends that a full connection
finishes later and DLSS on MetalFX off-screen.
At the end it tries every kind of controller on both, Xbox, Switch Pro, PS4 and PS5, over USB
and Bluetooth, without owning one; `tests/controllers/simulated.py` does that by itself, on
an engine folder.

## Existing development layout

```text
runtime/source/dxmt-ow2/                    pinned patched DXMT
runtime/source/wine-v1/                     patched Wine source
runtime/source-reference/crossover-26.3/    original Mac driver source files
runtime/toolchains/                        isolated compiler and build tools
runtime/soju-engine-dxmt-ow2-v0.2/           reference Wine headers/build tools
runtime/soju-engine-dxmt-local/             separate integration engine
runtime/build/                             generated build outputs
```

`scripts/build_dxmt_local.py --check` lists missing prerequisites without
installing anything. Once the prerequisites are provided, `--configure` prepares
Meson and `--build --jobs 2` builds into `runtime/build/dxmt-local/install`.
This development configuration disables D3D12, NVAPI, and NVNGX in DXMT; the
release build (`build_portable_dxmt.py`) builds NVAPI and NVNGX with the d3d12
stand-in for MetalFX upscaling. No player needs this developer toolchain.

`scripts/build_v1_window_driver.py` builds the Mac driver against the installed
reference engine's ntdll/win32u and ad-hoc signs the development output. It also
regenerates the tracked Wine patch. Run it only in an isolated development
checkout after supplying the documented reference sources. It does not build
the complete Wine engine or create a notarized consumer runtime.

The [pinned Soju build recipe](https://github.com/BCD1210/soju/blob/3a350b32bf906dd2a509b18c642a5a2676de022a/scripts/build-engine.sh)
and [component recipe](https://github.com/BCD1210/soju/blob/3a350b32bf906dd2a509b18c642a5a2676de022a/scripts/get-components.sh)
identify the full-engine starting inputs: Wine 26.3, FreeType 2.13.3, Wine Mono
10.4.1, and the frankea/Whisky v3.1.1 native library archive. Review these scripts
and their GPL-3.0 terms; do not blindly execute an upstream installer against
an existing environment. That archive's exact library/source/license closure
and a fresh full-engine rebuild remain required before binary publication.

## Tests

On macOS, the tests require Python 3.11+ and Apple Command Line Tools.

```sh
python3 tests/run_portable.py
python3 scripts/audit_public_source.py
```

The portable selection runs deterministic source/analysis/recovery tests without
the game or Wine runtime. Its process-counter tests compile a small local native
helper; generated files remain ignored. Remaining `test_*.py` modules depend on
installed engines, reconstructed source, historical development shortcuts, or
private measured sessions and are excluded from this portable selection.

`tests/test_eager_initial_mode.py`, included in the portable selection, checks
that the activation patch's exclusive-mode hunk changes only the activity
predicate. With Wine's driver source checked out at `runtime/source/wine-winemac`
(the patch's base is that checkout's first commit), it also applies
the patch to that source, extracts Wine's complete exclusive-mode method and
compiles it against fake application/display boundaries. It checks that an
inactive Diablo III startup realizes its requested physical mode before the
call returns, along with exact process selection, later background deferral,
capture failures and desktop restoration. It does not call real display APIs.

Native fixtures under `tests/` extract or compile the relevant upstream source
and need the pinned toolchain/runtime. For example, `tests/fullscreen/run.py
--focus-recovery` exercises the normal presentation path at both resolutions.
The `--overlay` control is a known failing diagnostic, not release acceptance.
No test licenses or distributes Blizzard game files.

`tests/highlights/run.py` saves MP4 highlights through Media Foundation in Wine the way Overwatch does
(one clip as in a player's log: 27 seconds of 720p60, finished through the game's callback; one with
Media Foundation's shared work queue held while the file is finished) and checks each file with
AVFoundation, and with FFmpeg when it is installed; it needs an engine with `winemacmf` (by default the one
`app/Resources/release.json` pins) and the pinned LLVM-MinGW. `tests/run_highlights.py` checks the
app's Highlights window and the Recall mark without Wine.

## Skip unused render targets

From 2.2 this is Efficient rendering in **Settings › Graphics**, on unless the player turns it
off. It needs the FEX engine, whose build applies the
[trimming patch](../patches/README.md#unused-render-targets).

Recall's Rosetta engine is built without it. To try it in a Rosetta engine of your own, set
`BASE_VERSION` to its directory name under `runtime/phase-2/artifacts/`. Set `VERSION` to a new
version. Set `IDENTITY` to your Developer ID Application certificate fingerprint. The following
commands rebuild DXMT with the patches and replace `d3d11.dll` and `winemetal.so`.

```sh
python3 scripts/build_portable_dxmt.py --workspace runtime/phase-2 --jobs 2 --attachment-trim
python3 scripts/derive_runtime.py --base-version "$BASE_VERSION" \
    --version "$VERSION" --identity "$IDENTITY" --attachment-trim runtime/phase-2
```

The switch is for the FEX engine, so turn trimming on yourself:

1. Open **Settings › Advanced › Custom renderer settings › Edit…**.
2. Add `d3d11.trimUnusedRenderTargets = True` on a separate line.
3. Enable **Use these settings**.
4. Select **Save**.

The change takes effect the next time you select **Play**.
To disable trimming, remove the line. Select **Save**.

See the [offscreen tests](../tests/attachment_trim/README.md) for pixel and performance checks.

## Release build pipeline

The release build requires Python 3.11+, Apple Command Line Tools, clang, make
and pkg-config. Each script prints its options with `--help`.
Run these commands in order from a clean checkout.

```sh
python3 scripts/build_portable_runtime.py --workspace runtime/phase-2 --download-only
python3 scripts/build_portable_dependencies.py --workspace runtime/phase-2 --jobs 4
python3 scripts/build_portable_runtime.py --workspace runtime/phase-2 --jobs 4
python3 scripts/build_portable_dxmt.py --workspace runtime/phase-2 --jobs 2
python3 scripts/build_portable_setup.py --output runtime/phase-2/native/ow2-setup
python3 scripts/assemble_portable_runtime.py --workspace runtime/phase-2
python3 scripts/build_native_app.py --output runtime/build/Recall.app \
    --runtime-archive runtime/phase-2/artifacts/<runtime version>.tar.gz
python3 -m venv runtime/tools/dmgbuild && runtime/tools/dmgbuild/bin/python -m pip install dmgbuild==1.6.5
runtime/tools/dmgbuild/bin/python scripts/build_release_dmg.py --app runtime/build/Recall.app \
    --output runtime/release/Recall-1.0.0.dmg --identity "Developer ID Application: ..."
```

The DMG opens as a fixed Finder window with the app, an Applications shortcut
and a background drawn by `scripts/dmg_background.swift`. dmgbuild writes that
layout without scripting Finder; `--plain` skips it.

Runtime `phase2-20261007.3` is `phase2-20261007.2` with DXMT built with
`patches/dxmt-metalfx-upscaling.patch` for MetalFX upscaling (`scripts/build_portable_dxmt.py`,
then `scripts/derive_runtime.py --metalfx <DXMT workspace>`): DXMT's five files are
replaced, its `d3d12.dll` stand-in replaces Wine's, and its signed DLSS stand-in
(`nvngx.dll`), its NVAPI stand-in (`nvapi64.dll`) and NVAPI's license
(`licenses/NVAPI-MIT`) are added. Launches leave all three off unless MetalFX
upscaling is on; `nvngx.dll` keeps the signature `build_portable_dxmt.py` gave it.

Runtime `phase2-20261014.3` is `phase2-20261009.1` with the `winemetal.so` of a DXMT
build that adds `patches/dxmt-shader-pack.patch` (`scripts/build_portable_dxmt.py`, then
`scripts/derive_runtime.py --shader-pack <DXMT workspace>`). The patch changes only the
pipeline cache, which only `winemetal.so` contains, so DXMT's other files stay as
`phase2-20261009.1` ships them.

Runtime `phase2-20261019.1` is `phase2-20261014.3` with only the Mac driver replaced
(`scripts/build_wine_native.py winemac`, then `scripts/derive_runtime.py --native winemac`).
The driver is built with the updated `patches/wine-winemac-activation.patch`, which adds the
input variants. The app chooses `precise` with `WINEMAC_INPUT_VARIANT` from 1.5: mouse buttons
in order with the motion, and a fallback to pointer events. `patches/README.md` describes them.

Runtime `phase2-20261022.1` is `phase2-20261019.1` with only the Mac driver replaced the
same way. The updated `patches/wine-winemac-activation.patch` lays the game's picture out
as Wine has its window when the game leaves fullscreen, and hides the menu bar and Dock while
a window covers a screen (a borderless game).

Runtime `phase2-20261024.1` is `phase2-20261022.1` with only the Mac driver replaced the
same way. The updated `patches/wine-winemac-activation.patch` adds the `classic` input variant
(1.4's clicks and timing, with the fallback to pointer events), reads the mouse's own reports
through IOHID with `WINEMAC_RAW_SOURCE=hid` (the app's High-precision mouse), and gives an input
method's key to the window's input context after making it the current one.

Runtime `phase2-20261024.5` is `phase2-20261024.1` with Wine's `mmdevapi.dll` and Mac sound
driver `winecoreaudio.so` replaced, both built with `patches/wine-audio-devices.patch`
(`scripts/build_wine_native.py mmdevapi` and `winecoreaudio`, then `scripts/derive_runtime.py
--audio`): sound devices connected or removed while a program runs, and changes of the Mac's
default devices, reach it as on Windows. `tests/audio_devices/run.py` checks them against an
engine with a program that plays silence the way a game does.

Runtime `phase2-20261024.6` is `phase2-20261024.5` with Wine's service manager (`services.exe`) and
its client (`sechost.dll`, 64-bit and 32-bit) replaced, all three built with
`patches/wine-service-security.patch` (`scripts/build_wine_native.py services`, `sechost` and
`sechost32`, then `scripts/derive_runtime.py --services`): services keep their security descriptors
and program paths read back in Windows' form, so Battle.net's update agent no longer downloads itself
again on every other start.

Runtime `phase2-20261025.1` is `phase2-20261024.6` with only the Mac driver `winemac.so` replaced,
built with `patches/wine-winemac-activation.patch` (`scripts/build_wine_native.py winemac`, then
`scripts/derive_runtime.py --native winemac`): after a switch away from the game in fullscreen, the
game's window stays fullscreen until the player comes back, and on the way back the game is restored
and made the active window. With the High-precision mouse, movement that macOS is briefly late to
confirm is held for up to half a second and delivered when macOS's input arrives, instead of dropped.

Runtime `phase2-20261028.1` is `phase2-20261025.1` with only `ntdll.so` replaced, built with
`patches/wine-ntdll-syscall-log.patch` (`scripts/build_wine_native.py ntdll`, then
`scripts/derive_runtime.py --native ntdll`): a thread's alert index under msync is no longer closed
as if it were a file descriptor when the thread exits, which closed whichever file the process had
under the same number, often one of Overwatch's game archives.

Runtime `phase2-20261028.2` is `phase2-20261028.1` with only the Mac driver `winemac.so` replaced,
built with `patches/wine-winemac-activation.patch` (`scripts/build_wine_native.py winemac`, then
`scripts/derive_runtime.py --native winemac`): a keyboard layout chosen in macOS while the game runs
reaches it, so chat types in the new layout without a restart; keys held during the switch are
released.

Runtime `phase2-20261102.1` is `phase2-20261028.2` with DXMT built with
`patches/dxmt-gpu-errors.patch` on top of the other DXMT patches (`scripts/build_portable_dxmt.py`,
then `scripts/derive_runtime.py --gpu-errors <DXMT workspace>`): DXMT's five files and its
`d3d12.dll` stand-in, which all contain DXMT's command queue, are replaced. The DLSS and NVAPI
stand-ins stay as `phase2-20261028.2` ships them, so `nvngx.dll` keeps its signature.

Runtime `phase2-20261103.1` is `phase2-20261102.1` with only the Mac driver `winemac.so` replaced,
built with `patches/wine-winemac-activation.patch` (`scripts/build_wine_native.py winemac`, then
`scripts/derive_runtime.py --native winemac`): coming back to the game re-reads the display list
only when the displays changed while the player was away.

Runtime `phase2-20261112.1` is `phase2-20261103.1` with DXMT built with
`patches/dxmt-stream-output.patch` on top of the other DXMT patches (`scripts/build_portable_dxmt.py`,
then `scripts/derive_runtime.py --stream-output <DXMT workspace>`): only `d3d11.dll` and
`winemetal.so` (which holds DXMT's shader converter) are replaced. Built with the patch, DXMT's other
files differ only in their build timestamps, so they stay as `phase2-20261103.1` ships them.

Runtime `phase2-20261112.3` is `phase2-20261112.1` with Media Foundation built with
`patches/wine-media-foundation.patch` (`scripts/build_wine_native.py media`, then
`scripts/derive_runtime.py --media`): `mfreadwrite.dll`, `mfh264enc.dll` and `wine.inf` are replaced,
and `winemacmf.dll` and its Unix library `winemacmf.so` are added. `build_wine_native.py` compiles
`winemacmf` with the commands Wine's build uses for `mfh264enc` (the DLL), `winedmo` (the Unix
library) and the Mac driver (its Objective-C file). Wine's `configure` doesn't list `dlls/winemacmf`,
so the full build (`scripts/build_portable_runtime.py`) doesn't apply this patch.

Runtime `phase2-20261113.1` is `phase2-20261112.3` with only the Mac driver `winemac.so` replaced,
built with `patches/wine-winemac-activation.patch` (`scripts/build_wine_native.py winemac`, then
`scripts/derive_runtime.py --native winemac`): with `WINEMAC_APPKIT_UPDATE_CYCLE=0` (Faster key
response) AppKit's display-synchronized event loop is off, so input reaches the driver as it
happens instead of once per display refresh. Without the variable, the driver behaves as before.

Runtime `phase2-20261116.1` is `phase2-20261113.1` with Media Foundation built again from the updated
`patches/wine-media-foundation.patch` (`scripts/build_wine_native.py media`, then
`scripts/derive_runtime.py --media`): `winemacmf.so`, `winemacmf.dll`, `mfreadwrite.dll` and
`mfh264enc.dll` are replaced, and `wine.inf` is unchanged. When macOS gives Apple's software H.264
encoder instead of the hardware one, the encoder keeps 15 frames back before it returns the first,
and saving an MP4 used to stop waiting for it. The encoder now gets the frames it needs, uses the
program's average bitrate when it has no quality setting, and reports an error instead of waiting
forever if it stops returning frames. `WINEMACMF_SOFTWARE_ENCODER=1` asks for the software encoder
(the highlights tests use it).

Runtime `phase2-20261119.1` is `phase2-20261116.1` with only the Mac driver `winemac.so` replaced,
built with the updated `patches/wine-winemac-activation.patch` (`scripts/build_wine_native.py winemac`,
then `scripts/derive_runtime.py --native winemac`): Diablo III's first exclusive fullscreen mode is
applied before macOS first activates the game, so the game no longer sets up its picture for the old
desktop mode. Every other program takes the same path as before.

Runtime `phase2-20261122.1` is `phase2-20261119.2` (1.6.6's engine) with only `win32u.so` replaced,
built with the updated `patches/wine-win32u-display-log.patch` (`scripts/build_wine_native.py win32u`,
then `scripts/derive_runtime.py --native win32u`): win32u refuses a font's instance id once the font
is freed, so a program that keeps one (Battle.net, through Wine's DirectWrite) no longer leaves
win32u's font lock held and freezes. `tests/font_handles/run.py` checks it against the engine, with
`phase2-20261119.2` as the control.

Runtime `phase2-20261208.1` is `phase2-20261122.1` with the Mac driver `winemac.so`, the Mac sound
driver `winecoreaudio.so`, the controller bus `winebus.so` and the ten XInput libraries
(`xinput1_1`–`xinput1_4` and `xinputuap`, 64-bit and 32-bit) replaced: `scripts/build_wine_native.py
winemac`, `winecoreaudio`, `winebus` and `xinput`, then `scripts/derive_runtime.py --native` with
those thirteen names. The drivers are built with the updated `patches/wine-winemac-activation.patch`
and `patches/wine-audio-devices.patch`, the bus with `patches/wine-winebus-xinput-any-pad.patch`
(and SDL2, as before) and XInput with `patches/wine-xinput-hotplug-check.patch`.
`tests/test_hid_keys.py` checks how the driver pairs a key read from the keyboard with AppKit's copy
of it, `tests/audio_devices/run.py` checks the speaker setups and headphone surround against the
engine (`--loopback` also records where the sound lands), and `tests/controllers/run.py` lists the
controllers Wine presents.

Runtime `phase2-20261213.1` is `phase2-20261208.1` with DXMT built with
`patches/dxmt-session-numbers.patch` on top of the other DXMT patches (`scripts/build_portable_dxmt.py`,
then `scripts/derive_runtime.py --session-numbers <DXMT workspace>`): only `winemetal.so` is replaced.
Runtime `phase2-20261213.2` is `phase2-20261213.1` with only `ntdll.so` replaced, built with the
updated `patches/wine-ntdll-syscall-log.patch` (`scripts/build_wine_native.py ntdll`, then
`scripts/derive_runtime.py --native ntdll`): the game leaves a record of how it ended.
Runtime `phase2-20261215.1` is `phase2-20261213.2` with only the Mac driver replaced, built with
the updated `patches/wine-winemac-activation.patch` (`scripts/build_wine_native.py winemac`, then
`scripts/derive_runtime.py --native winemac`): a key's release keeps its held record until Wine has
it, the keyboard's two routes are matched by the keyboard's own event time and queued in one step,
and the input report counts keys at each step of their way (how many, never which).
Runtime `phase2-20261215.2` is `phase2-20261215.1` with DXMT built with the updated
`patches/dxmt-shader-pack.patch` (`scripts/build_portable_dxmt.py`, then
`scripts/derive_runtime.py --session-numbers <DXMT workspace>`): only `winemetal.so` is replaced,
and a pipeline lookup that finds the cache busy still uses the prepared archives.
Runtime `phase2-20261224.1` is `phase2-20261215.2` with Wine's speech built with
`patches/wine-speech-status.patch` and `patches/wine-text-to-speech.patch`
(`scripts/build_wine_native.py speech`, then `scripts/derive_runtime.py --speech`): the 64-bit
`winmm.dll`, `sapi.dll` and `msttsengine.dll` are replaced, and `msttsengine.so` and `recall-speech` are
added, so Overwatch's text to speech has the Mac's voices.
Runtime `phase2-20261226.1` is `phase2-20261224.1` with only the Mac driver replaced, built with
the updated `patches/wine-winemac-activation.patch` (`scripts/build_wine_native.py winemac`, then
`scripts/derive_runtime.py --native winemac`): Korean typed in the game's chat comes out whole, and
the lists of Chinese and Japanese characters stand above a fullscreen game.

Runtime `phase2-20261007.2` is `phase2-20261007.1` with only the Mac driver
replaced (`scripts/build_wine_native.py winemac`, then `scripts/derive_runtime.py
--native winemac`), built with the updated `patches/wine-winemac-activation.patch`: with
`WINEMAC_SCREEN_READBACK=1` (Korean account support) it answers screen reads with a
black image.

Runtime `phase2-20261007.1` is `phase2-20261005.1` with Wine's loader and server
re-signed with the microphone entitlement (`com.apple.security.device.audio-input`)
and the game app made again from that loader (`scripts/derive_runtime.py
--microphone`), so Overwatch's voice chat can hear the microphone; unsigned, every
file is unchanged. A full build signs them the same way.

Runtime `phase2-20261005.1` is `phase2-20261004.4` with Wine's controller bus
rebuilt with SDL2 2.32.10 and that SDL2 library added, so Xbox and other
non-PlayStation controllers reach the game: `scripts/build_portable_dependencies.py
--only sdl2`, `scripts/build_wine_native.py winebus`, then `scripts/derive_runtime.py
--controllers`. A full build configures Wine with the same SDL2 and ships it.

Runtime `phase2-20261004.4`, shipped with app 1.1.0, is `phase2-20261004.3` with
the project's license in `licenses/` changed from MIT to the Apache License 2.0 and
its NOTICE (`scripts/derive_runtime.py --relicense`); every other file is
unchanged. Runtime `phase2-20261004.3` is `phase2-20261004.2` with
only the Mac driver replaced (`scripts/build_wine_native.py winemac`, then
`scripts/derive_runtime.py --native winemac`), so the fullscreen canvas takes a
display's own size, such as an ultrawide or 5K monitor's. Runtime
`phase2-20261004.2` is `phase2-20261004.1` with
ntdll replaced and a game app added, so macOS can turn Game Mode on for Overwatch:
`scripts/build_wine_native.py ntdll`, then `scripts/derive_runtime.py --native ntdll
--game-mode`, which makes `lib/wine/game-mode/Overwatch.app` with
`scripts/game_mode_app.py`. `phase2-20261004.1` is `phase2-20261001.2` with every
Mach-O file re-stamped to require macOS 15.0 (`derive_runtime.py --minimum-macos
15.0`); only that field and the signatures differ.

Runtime `phase2-20261001.2`, shipped with app 1.0.0, is `phase2-20260930.1` with
only the Mac driver replaced: `scripts/build_wine_native.py winemac` builds it,
and `scripts/derive_runtime.py --native winemac` swaps it in after checking that
the base runtime ships an earlier build of the same patch, made from the same
original driver. Runtime `phase2-20260930.1` is `phase2-20260927.1` with
the Wine server, ntdll, win32u, the Mac driver, DXMT's four Windows modules and
its Unix library, and `config/dxmt.conf` replaced:
- `scripts/build_wine_native.py wineserver|ntdll|win32u|winemac` builds each
  Wine component from the patched sources with the Phase 2 tree's exact compile
  and link commands and the assembler's packaging; its `--base` mode reproduces
  the shipped file apart from LC_UUID.
- `scripts/build_portable_dxmt.py` builds DXMT with the three DXMT patches,
  the Command Line Tools and the macOS 26.5 SDK (`DEVELOPER_DIR`, `SDKROOT`).
- `scripts/derive_runtime.py --components <DXMT workspace>` checks each build
  against its recorded patch and base file, packages and signs the files the
  way the assembler does, copies the contract's renderer profile and verifies
  that every other file is unchanged.

The build input `phase2-20260927.1` has the same files as
`phase2-20260926.1` (`derive_runtime.py --repackage`). That runtime is
`phase2-20260913.8` with only the Mac driver (`lib/wine/x86_64-unix/winemac.so`)
replaced:
- `scripts/build_mouselook_driver.py` builds the driver from the patched
  sources with the Phase 2 compiler and packaging. Its `--base` mode
  reproduces the previous driver byte for byte.
- `scripts/derive_runtime.py` swaps it in and signs it. It then verifies that
  every other file is unchanged, and writes the new archive and manifest.
  Archives hold only `runtime.json` and the files it lists, and
  `build_native_app.py` refuses an archive that holds anything else.

Signing and notarization need a Developer ID Application identity and a
`notarytool` Keychain profile. Without them, pass `--skip-notarize` to build an
unsigned DMG for local testing only. The Apple support library comes from
Apple's original package and is never modified; its accompanying license ships
with the app.

The public repository is produced from the private engineering checkout by
`scripts/build_public_manifest.py` (reviewed allowlist) and
`scripts/prepare_public_snapshot.py` (hash-pinned export and privacy audit).

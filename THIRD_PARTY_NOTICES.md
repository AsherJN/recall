# Third-party notices and license scope

Original integration code, tests, and documentation contributed to this project
are offered under the Apache License 2.0 in LICENSE, with the attribution notices
in NOTICE. Releases through 1.0 were offered under the MIT license. This grant
covers only original project contributions and does not relicense third-party
code or material embedded in a patch or generated test fixture.

| Component | Source | Licensing / distribution status |
|---|---|---|
| DXMT integration patch | [DXMT fork](https://github.com/NerRobDog/dxmt) at `c5dc3a0dfe9108e667da43de871324bd298c9c02` | LGPL-2.1-or-later; original notices and license text retained under licenses/ |
| Wine Mac driver patch | [CodeWeavers Wine 26.3 source](https://media.codeweavers.com/pub/crossover/source/crossover-sources-26.3.0.tar.gz) | Existing Wine LGPL-2.1-or-later terms retained; this is not the proprietary CrossOver application |
| Runtime assembly reference | [Soju](https://github.com/BCD1210/soju/tree/3a350b32bf906dd2a509b18c642a5a2676de022a) | Separate upstream project; GPL-3.0 scripts are referenced, not relicensed or vendored as project code |
| Wine 12 Mac port (FEX engine) | [athei/wine](https://github.com/athei/wine), branch `arm64-patched`, by Alexander Theißen, on [Wine 12.0-rc1](https://dl.winehq.org/wine/source/12.0/wine-12.0-rc1.tar.xz) | LGPL-2.1-or-later; carried as `patches/wine12-mac-port.patch`, with Recall's changes in `patches/wine12-recall.patch` and `patches/wine-text-to-speech.patch` under the same terms |
| Three changes to Wine's speech and sound interfaces (Rosetta engine) | [Wine](https://gitlab.winehq.org/wine/wine) commits by Bohdan Tkachenko (Wine 11.10) and Giovanni Mascellani (Wine 11.5) | LGPL-2.1-or-later; carried as `patches/wine-speech-status.patch` |
| FEX (FEX engine) | [FEX-Emu/FEX](https://github.com/FEX-Emu/FEX) at the tag `FEX-2612`, with the macOS port from [athei/FEX](https://github.com/athei/FEX), branch `macos-patched`, by Alexander Theißen | MIT; the license text ships in the app under `Contents/Resources/Licenses` |
| DXMT build dependencies | LLVM, DirectX headers, Metal toolchain, build tools | Separate upstream licenses; not included in this repository |
| NVIDIA NVAPI headers | [NVIDIA/nvapi](https://github.com/NVIDIA/nvapi) at `d08488fcc82eef313b0464db37d2955709691e94`, a DXMT submodule | MIT; used to build DXMT's NVAPI and DLSS stand-ins (MetalFX upscaling), which contain no NVIDIA code; the license text ships in the app under `Contents/Resources/Licenses/NVAPI-MIT` |
| Native runtime dependencies | Soju's referenced library stack, FreeType, SDL2, Wine Mono, and their dependencies | License texts for the bundled libraries ship in the app under `Contents/Resources/Licenses` |
| Headphone surround head measurements | MIT Media Lab KEMAR HRTF measurements (Bill Gardner and Keith Martin, 1994), in the SOFA conversion by the Acoustics Research Institute (sofacoustics.org); the table and settings derived from them come from SteamDriver by @Seglats | No usage restrictions; citing Gardner and Martin (1995) is requested. The notice is in `licenses/MIT-KEMAR-HRTF.txt` and ships in the app under `Contents/Resources/Licenses` |
| Apple support components and Rosetta | Apple | Proprietary; absent from this repository, bundled in the app under Apple's accompanying license, not covered by the project's Apache 2.0 license or the Wine/DXMT licenses |
| Battle.net and Overwatch | Blizzard | Proprietary; obtained through official channels and absent from this repository |

Upstream patches preserve their applicable terms. Generated tests incorporating
upstream source must retain those terms when distributed. No blanket Apache 2.0 claim
applies to the assembled runtime. Corresponding source, build recipes, notices,
and any required relinking information must accompany future binary distribution
as required by the individual component licenses.

This repository does not grant rights to any third-party trademarks or game
assets. Source availability is distinct from permission to redistribute Apple
components or to market the complete runtime for a particular intended use.

# Test unused render targets

The offscreen probe checks that DXMT skips unused targets and preserves the expected pixel values.

Use LLVM-MinGW and a separate Wine prefix with the [patched runtime](../../docs/BUILDING.md#skip-unused-render-targets).
Run these commands from the repository root.

```sh
CXX=/path/to/llvm-mingw/bin/x86_64-w64-mingw32-g++ sh tests/attachment_trim/build.sh
MTL_DEBUG_LAYER=1 python3 -B tests/attachment_trim/verify.py --wine /path/to/test-runtime/bin/wine --worker-release
```

The probe tests the default setting, then runs with trimming off and on.
It checks write masks, clears, depth, queries and command lists.
The shutdown test covers a worker that releases the last device reference.

## Measure GPU time

Run the benchmark after the pixel checks pass.

```sh
python3 -B tests/attachment_trim/benchmark.py --wine /path/to/test-runtime/bin/wine --height 1080
```

Use `--height 2160` for 4K. Positive values for time saved mean the GPU finished sooner.
Use an in-game replay to check frame pacing.

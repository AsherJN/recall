#!/usr/bin/env python3
"""Compile the actual DXMT scheduler against host-only thread/Win32 stubs, with the address and
undefined-behaviour checkers, or with the data-race checker (--thread). --source names a DXMT
checkout; the FEX engine's is <its workspace>/dxmt/dxmt-source."""

import argparse
from pathlib import Path
import subprocess
import tempfile


parser = argparse.ArgumentParser()
parser.add_argument("--source", type=Path, default=Path(__file__).resolve().parents[2] / "runtime/source/dxmt-ow2")
parser.add_argument("--shutdown-only", action="store_true")
parser.add_argument("--burst-only", action="store_true")
parser.add_argument("--expedite-only", action="store_true")
parser.add_argument("--thread", action="store_true", help="check for data races instead")
args = parser.parse_args()
test_dir = Path(__file__).resolve().parent
with tempfile.TemporaryDirectory(prefix="scheduler-", dir=test_dir) as temporary:
    executable = Path(temporary) / "harness"
    subprocess.run([
        "/usr/bin/clang++", "-std=c++20", "-Wall", "-Wextra", "-Werror",
        "-fsanitize=thread" if args.thread else "-fsanitize=address,undefined", "-fno-omit-frame-pointer",
        "-I", str(test_dir / "stubs"), "-I", str(args.source / "src/dxmt"),
        str(test_dir / "harness.cpp"), "-o", str(executable),
    ], check=True)
    flags = [f"--{name}-only" for name in ("burst", "shutdown", "expedite") if getattr(args, f"{name}_only")]
    subprocess.run([str(executable)] + flags[:1], check=True, timeout=120 if args.thread else 45)

#!/usr/bin/env python3
"""Check archive lookup while another thread holds the pipeline cache lock."""
import argparse
import os
from pathlib import Path
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[2]
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("--source", type=Path, default=ROOT / "runtime/source/dxmt-ow2",
                    help="Patched DXMT source tree")
parser.add_argument("--arch", choices=("arm64", "x86_64"), default="x86_64")
args = parser.parse_args()
native = args.source / "src/winemetal/unix"
if not (native / "pipeline_cache.c").is_file():
    parser.error(f"No pipeline_cache.c in {native}. Use --source to select a patched DXMT tree.")

with tempfile.TemporaryDirectory(prefix="archive-contention-") as temp:
    binary = Path(temp) / "probe"
    probe = Path(__file__).with_name("archive_contention_probe.m")
    subprocess.run(["/usr/bin/clang", "-arch", args.arch, "-x", "objective-c", "-fblocks",
                    "-fno-objc-arc", "-O2", "-Wall", "-Wextra", "-Werror", "-I", native,
                    probe, native / "pipeline_recipe.c", "-framework", "Foundation",
                    "-framework", "Metal", "-framework", "QuartzCore", "-o", binary], check=True)
    env = {k: v for k, v in os.environ.items() if not k.startswith(("DXMT_", "MTL_"))}
    result = subprocess.run([binary], env=env, timeout=30)
    if result.returncode:
        raise SystemExit(result.returncode)
    print(f"PASS archive contention ({args.arch})")

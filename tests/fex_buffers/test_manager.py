#!/usr/bin/env python3
"""Exercise the pinned FEX buffer manager before and after the buffer recheck patch."""
import argparse
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

HERE = Path(__file__).resolve().parent
PATCH = HERE.parents[1] / "patches/fex-buffer-recheck.patch"
CORE = Path("FEXCore/Source/Interface/Core")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, help="Prepared FEX-2612 source with or without the recheck patch")
    parser.add_argument("--tsan", action="store_true", help="Enable ThreadSanitizer on the threaded case")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="rec160-manager-") as tmp:
        work = Path(tmp).resolve()
        git_env = dict(os.environ, GIT_CEILING_DIRECTORIES=str(work.parent))
        (work / CORE).mkdir(parents=True)
        for file in ("SharedCodeBufferManager.cpp", "SharedCodeBufferManager.h", "CPUBackend.cpp"):
            shutil.copyfile(args.source / CORE / file, work / CORE / file)
        # Keep the production class and allocation methods intact. The host fixture supplies
        # plain storage, a dummy lookup table and the configuration and logging interfaces.
        for name in ("Interface/Core/LookupCache", "FEXCore/fextl/memory", "FEXCore/Utils/MathUtils",
                     "FEXCore/Utils/AllocatorHooks", "FEXCore/Utils/PrctlUtils", "FEXCore/Utils/LogManager",
                     "FEXCore/Utils/SignalScopeGuards", "FEXCore/Utils/TypeDefines"):
            stub = work / "stubs" / (name + ".h")
            stub.parent.mkdir(parents=True, exist_ok=True)
            stub.touch()
        # Undo the patch only in this disposable copy when testing an already prepared tree.
        if subprocess.run(["git", "apply", "--reverse", "--check", PATCH], cwd=work, env=git_env, capture_output=True).returncode == 0:
            subprocess.run(["git", "apply", "--reverse", PATCH], cwd=work, env=git_env, check=True)
        for build in ("control", "candidate"):
            if build == "candidate":
                subprocess.run(["git", "apply", PATCH], cwd=work, env=git_env, check=True)
            flags = ["-DCONTROL"] if build == "control" else (["-fsanitize=thread", "-g"] if args.tsan else [])
            subprocess.run(["/usr/bin/clang++", "-std=c++20", "-O1", "-Wall", "-Wextra", "-Werror",
                            "-I", "stubs", "-I", "FEXCore/Source", *flags, HERE / "manager.cpp", "-o", build],
                           cwd=work, check=True)
            subprocess.run([work / build], cwd=work, check=True, timeout=30)


if __name__ == "__main__":
    main()

"""Builds recall-speech, the program that speaks for the engines (Overwatch's text to speech, REC-178).

Its source, dlls/msttsengine/recall_speech.m, comes with the Wine patch (patches/wine-text-to-speech.patch),
but it is a Mac program of its own: macOS's speech code must stay out of the game's process, whose main
thread takes the player's mouse and keyboard. Wine's makefiles build no such program, so both engines'
build scripts build it here, the same way: for Apple silicon only, in the engine that runs under Rosetta too.
"""
from pathlib import Path
import subprocess

NAME = 'recall-speech'
SOURCE = 'dlls/msttsengine/recall_speech.m'


def command(wine_source, output, minimum_macos, prefix_map):
    """The compiler's command line. Without -g, for the reason build_fex_engine.py gives for libwinereuse.dylib:
    the same source then gives the same program. The padding is room for the library paths that
    assemble_portable_runtime.py adds to every Mac file, as Wine's own files have."""
    return ['/usr/bin/clang', '-fobjc-arc', '-O2', prefix_map, '-Wall', '-Werror', '-arch', 'arm64', f'-mmacosx-version-min={minimum_macos}',
            '-Wl,-headerpad,0x1000', '-framework', 'AVFAudio', '-framework', 'Foundation', '-framework', 'CoreFoundation', '-o', str(output), str(Path(wine_source) / SOURCE)]


def build(wine_source, output, minimum_macos, prefix_map, env):
    result = subprocess.run(command(wine_source, output, minimum_macos, prefix_map), env=env, capture_output=True, text=True)
    if result.returncode:
        raise RuntimeError(f'{NAME} failed to compile:\n' + result.stderr)
    return output

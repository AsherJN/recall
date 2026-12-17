#!/usr/bin/env python3
"""Exercise the Recall patch's actual gates and attachment plans with a host compiler.

Only environment and device queries are simulated. No DXMT checkout, game,
Metal context or compiler for Windows is needed.
"""
from pathlib import Path
import re
import subprocess
import tempfile
import unittest

PATCH = Path(__file__).resolve().parents[1] / 'patches/dxmt-render-passes.patch'


def extract(filename, signature):
    """Require one complete definition in a single post-image hunk."""
    hunks = []
    selected = False
    for line in PATCH.read_text().splitlines():
        if line.startswith('+++ '):
            selected = line.split()[1].removeprefix('b/') == filename
        elif line.startswith(('diff --git ', '--- ')):
            selected = False
        elif selected and line.startswith('@@ '):
            hunks.append([])
        elif selected and hunks and line.startswith((' ', '+')):
            hunks[-1].append(line[1:])
    pattern = re.compile(r'^' + signature + r'\s*\{.*?^\};?$', re.M | re.S)
    matches = [match for hunk in hunks for match in pattern.findall('\n'.join(hunk))]
    if len(matches) != 1:
        raise AssertionError(f'Expected one {signature} in {filename}, got {len(matches)}')
    return matches[0]


STUBS = r'''
#include <algorithm>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <string>

#define CHECK(test) do { if (!(test)) { \
    std::fprintf(stderr, "line %d failed: %s\n", __LINE__, #test); std::exit(1); \
} } while (false)

namespace env {
std::string program, bench;
std::string getExeName() { return program; }
std::string getEnvVar(const char *key) { CHECK(std::string(key) == "DXMT_BENCH"); return bench; }
}
enum WMTGPUFamily : unsigned { Apple10 = 1010 };
namespace WMT {
struct Name {
    std::string text;
    std::string getUTF8String() const { return text; }
};
struct Device {
    const char *model;
    bool apple10;
    Name name() const { return {model}; }
    bool supportsFamily(WMTGPUFamily family) const { return apple10 && family == Apple10; }
};
}
using WMTPixelFormat = uint32_t;
constexpr WMTPixelFormat WMTPixelFormatInvalid = 0, WMTPixelFormatR8Unorm = 10,
    WMTPixelFormatR16Float = 25, WMTPixelFormatRGBA8Unorm = 70,
    WMTPixelFormatRG11B10Float = 92, WMTPixelFormatRGBA16Float = 115;
namespace dxmt {
'''

TESTS = r'''
} // namespace dxmt
using Key = dxmt::RecallTilePipelineKey;
using Role = Key::Subset;

void shader_pairs() {
    using Light = dxmt::RecallLightRole;
    using dxmt::recallMarkIdentity;
    const std::string fullscreen = "aadd6af82ae548ff1a6549fd22f169a3422afae4";
    const std::string seed = "dbea5adbfbafe6b3d967e8bbbe8fd7888658ae8f";
    const std::string cube = "2ebdba81e5693c4b8e33d73cae37b0dfb5758275";
    const std::string material = "3761bb834d1a24b41a387f785636fd50926813a7";
    CHECK(recallMarkIdentity(fullscreen, "") == Light::StencilOnly);
    CHECK(recallMarkIdentity(fullscreen, cube) == Light::CubeSingle);
    CHECK(recallMarkIdentity(seed, material) == Light::SeedLast);
    CHECK(recallMarkIdentity(seed, "") == Light::Unknown);
    CHECK(recallMarkIdentity(fullscreen, material) == Light::Unknown);
    CHECK(recallMarkIdentity(seed, cube) == Light::Unknown);
    CHECK(recallMarkIdentity(fullscreen, cube.substr(0, 8)) == Light::Unknown);
    CHECK(recallMarkIdentity("", "") == Light::Unknown);
}

void lighting() {
    Key k;
    k.color_count = 6;
    constexpr WMTPixelFormat colors[] = {92,25,92,10,10,115};
    std::copy_n(colors, 6, k.formats);
    CHECK(k.lightUnionSource(2, colors, 5)); // unbound logical output 2
    CHECK(!k.lightUnionSource(2, colors, 4));
    k.output_base = 2;
    k.fetch_slot[0] = 1;
    k.fetch_slot[1] = 128; // encoded as SRV index + 1
    CHECK(k.lightUnionSource(3, colors+2, 3));
    CHECK(!k.lightUnionSource(3, colors+2, 0));
    k.fetch_slot[1] = 129;
    CHECK(!k.lightUnionPlan());
    k.fetch_slot[1] = 1;
    CHECK(!k.lightUnionPlan());
    k.fetch_slot[1] = 2;
    k.fetch_slot[2] = 3;
    CHECK(!k.lightUnionPlan()); // input overlaps an output
    k.output_base = 5;
    CHECK(k.lightUnionSource(1, colors+5, 1));
    k.fetch_slot[4] = 4;
    CHECK(!k.lightUnionPlan()); // slot reserved for geometry
}

void geometry() {
    constexpr WMTPixelFormat colors[] = {71,65,115,113,115,70};
    constexpr WMTPixelFormat original[] = {71,65,115,113,92,25};
    Key k;
    std::copy_n(colors, 6, k.formats);
    k.color_count = 6;
    k.subset = Role::GeoProducer;
    k.output_mask = 15;
    CHECK(k.geomSixSource(6, original, 15) && !k.changesShader());
    CHECK(!k.geomSixSource(6, original, 63)); // last two sources must be unwritten
    k.subset = Role::GeoTyped;
    k.output_base = 4;
    k.output_mask = 0;
    constexpr uint32_t inputs[] = {3,4,5,8,0,0,0,0};
    std::copy_n(inputs, 8, k.fetch_slot);
    CHECK(k.geomSixSource(2, colors+4, 3));
    k.color_count = 7;
    k.formats[6] = 115;
    CHECK(!k.geomSixPlan() && k.geomSevenSource(2, colors+4, 3));
    k.subset = Role::GeoP;
    k.output_mask = 0x70;
    constexpr WMTPixelFormat p[] = {115,115,70}, swapped[] = {115,70,115};
    CHECK(k.geomSevenSource(3, p, 7));
    CHECK(k.physicalSlot(0) == 4 && k.physicalSlot(1) == 6 && k.physicalSlot(2) == 5);
    CHECK(k.physicalSlot(3) == 8); // sentinel
    CHECK(!k.geomSevenSource(3, swapped, 7));
    CHECK(!k.geomSevenSource(3, p, 3));
    for (unsigned i = 0; i < 8; ++i) {
        auto wrong = k;
        wrong.formats[i] ^= 1;
        CHECK(!wrong.geomSevenPlan());
        wrong = k;
        wrong.fetch_slot[i] ^= 1;
        CHECK(!wrong.geomSevenPlan());
    }
}

int main(int argc, char **argv) {
    if (argc == 2 && std::string(argv[1]) == "shaders") { shader_pairs(); return 0; }
    if (argc == 2 && std::string(argv[1]) == "lighting") { lighting(); return 0; }
    if (argc == 2 && std::string(argv[1]) == "geometry") { geometry(); return 0; }
    CHECK(argc == 4);
    env::program = argv[1];
    env::bench = argv[2];
    const bool enabled = std::string(argv[3]) == "yes" && sizeof(void *) == 8;
    CHECK(dxmt::recallRenderPassesEnabled() == enabled);
    CHECK(dxmt::recallRenderPassesSupported({"Apple M5 Max", true}) == enabled);
    CHECK(!dxmt::recallRenderPassesSupported({"Apple M5 Max", false}));
    CHECK(!dxmt::recallRenderPassesSupported({"Apple M5", true}));
    CHECK(!dxmt::recallRenderPassesSupported({"Apple M5 Max Pro", true}));
    CHECK(!dxmt::recallRenderPassesSupported({"Apple M4 Max", true}));
}
'''


class RenderPassTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        cls.binary = Path(temp.name) / 'render-passes'
        cpp = 'src/dxmt/dxmt_context.cpp'
        cls.enabled = extract(cpp, r'bool\s+recallRenderPassesEnabled\(\)')
        code = '\n'.join((
            STUBS, cls.enabled,
            extract(cpp, r'bool\s+recallRenderPassesSupported\([^)]*\)'),
            extract('src/dxmt/dxmt_context.hpp', r'struct RecallTilePipelineKey'),
            extract('src/dxmt/dxmt_context.hpp', r'enum class RecallLightRole\s*:\s*uint32_t'),
            extract('src/d3d11/d3d11_pipeline.cpp', r'static RecallLightRole recallMarkIdentity\([^)]*\)'),
            TESTS,
        ))
        build = subprocess.run(
            ['/usr/bin/clang++', '-std=c++20', '-Wall', '-Wextra', '-Werror',
             '-x', 'c++', '-', '-o', cls.binary],
            input=code, text=True, capture_output=True, timeout=45)
        if build.returncode:
            raise AssertionError(build.stderr)

    def check_native(self, *args):
        process = subprocess.run([self.binary, *args], text=True, capture_output=True, timeout=10)
        self.assertEqual(process.returncode, 0, process.stderr)

    def test_device_and_process_scope(self):
        # The portable host is 64-bit. Keep an explicit check for the other branch.
        self.assertRegex(self.enabled, r'if\s*\(sizeof\(void\s*\*\)\s*!=\s*8\)\s*return false;')
        # A fresh process per case keeps the function's static decision independent.
        for program, allowed in [('Overwatch.exe', ''), ('dxmt-replay.exe', '1'),
                                 ('overwatch.exe', None), ('unrelated.exe', None)]:
            for bench in ('', '0', '1', '01', 'true'):
                with self.subTest(program=program, bench=bench):
                    self.check_native(program, bench, 'yes' if bench == allowed else 'no')

    def test_lighting_inputs(self):
        self.check_native('lighting')

    def test_shader_roles_require_the_complete_pair(self):
        self.check_native('shaders')

    def test_geometry_outputs(self):
        self.check_native('geometry')


if __name__ == '__main__':
    unittest.main()

"""The FEX engine's Mac driver looks up Traditional Chinese and Cantonese keyboards as Taiwan's."""
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_raw_delivery import PATCH, patched

WANTED = {'zh-Hant': 'zh-TW', 'yue-Hant': 'zh-TW', 'zh-Hans': 'zh-Hans', 'zh-HK': 'zh-HK', 'ja': 'ja', 'sr-Latn': 'sr-Latn'}

HARNESS = r'''
#include <CoreFoundation/CoreFoundation.h>
#include <stdio.h>

int main(int argc, char **argv)
{
    char name[32];

    while (*++argv)
    {
        CFStringRef lang = CFStringCreateWithCString(NULL, *argv, kCFStringEncodingUTF8);
%s
        CFStringGetCString(lang, name, sizeof(name), kCFStringEncodingUTF8);
        puts(name);
    }
    return 0;
}
'''


class KeyboardLanguage(unittest.TestCase):
    def test_traditional_chinese_and_cantonese_are_looked_up_as_taiwans(self):
        source = patched(PATCH, 'dlls/winemac.drv/keyboard.c')
        code = source.partition('    ULONG offset;\n')[2].partition('    if (!locale_table)\n')[0]
        with tempfile.TemporaryDirectory(prefix='ow2-language-') as scratch:
            harness = Path(scratch) / 'harness'
            subprocess.run(['/usr/bin/clang', '-x', 'c', '-', '-Wall', '-Werror', '-framework', 'CoreFoundation',
                            '-o', harness], input=HARNESS % code, text=True, check=True)
            names = subprocess.run([harness, *WANTED], capture_output=True, text=True, check=True).stdout.split()
        self.assertEqual(dict(zip(WANTED, names)), WANTED)


if __name__ == '__main__':
    unittest.main()

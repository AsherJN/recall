"""Headphone surround's fitted settings (scripts/surround/fitted.txt), from which the app build bakes the
filters Wine plays by default, match the Settings sheet's fitted values (SurroundSettings.swift), so
Reset to Fitted sounds like the default."""
import pathlib
import re
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]


class FittedSettings(unittest.TestCase):
    def test_file_matches_the_sheet(self):
        swift = (ROOT / 'app/Sources/SurroundSettings.swift').read_text()
        sheet = {k: float(v) for k, v in re.findall(r'Knob\(key:"(\w+)",group:\.\w+,fitted:([-0-9.]+)', swift)}
        sheet.update({k: float(v) for k, v in (pair.split('=') for pair in
                      re.search(r'static let fixed="([^"]+)"', swift).group(1).split())})
        lines = [line for line in (ROOT / 'scripts/surround/fitted.txt').read_text().splitlines()
                 if line and not line.startswith('#')]
        fitted = {k: float(v) for k, v in (line.split('=') for line in lines)}
        self.assertEqual(len(sheet), 28)
        self.assertEqual(fitted, sheet)


if __name__ == '__main__':
    unittest.main()

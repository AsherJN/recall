import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts/summarize_frames.py"
SPEC = importlib.util.spec_from_file_location("summarize_frames", SCRIPT)
assert SPEC is not None and SPEC.loader is not None
MOD = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MOD)

V4_HEADER = ("schema_version,present_boundary,present_interval_us,shader_compile_starts,"
             "unix_us,monotonic_us,queue_id,frame_latency_wait_us,event_id,dropped_events,pacing_sleep_us")
V5_HEADER = V4_HEADER + ",event_wait_us,event_polls,present_tid"


class FrameSummaryTests(unittest.TestCase):
    def check_text(self, text, **kwargs):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "frames.csv"
            path.write_text(text)
            return MOD.summarize(path, **kwargs)

    def test_legacy_frame_intervals(self):
        report = self.check_text("frame,dt_us,compiles\n1,4000,0\n2,6000,2\n")
        self.assertEqual(report["schema_version"], 1)
        self.assertEqual(report["median_ms"], 5)
        self.assertEqual(report["shader_compile_starts"], 2)
        self.assertIsNotNone(report["legacy_warning"])
        self.assertNotIn("pacing_sleep", report)

    def test_schema_four_uses_timestamps_and_only_selected_sleeps(self):
        report = self.check_text(
            V4_HEADER + "\n"
            "4,2,4000,0,1004000,2004000,1,0,1,0,3000\n"
            "4,4,5000,1,2000000,3000000,1,0,3,1,750\n", start=.5)
        self.assertEqual(report["schema_version"], 4)
        self.assertEqual(report["intervals"], 1)
        self.assertEqual(report["total_logged_seconds"], 1)
        self.assertEqual(report["pacing_sleep"]["median_ms"], .75)
        self.assertNotIn("event_wait", report)
        self.assertNotIn("event_polls", report)

    def test_schema_five_window_and_rotated_overlap(self):
        first = "5,2,4000,1,1004000,2004000,1,0,1,0,1000,3500,7,41\n"
        middle = "5,3,8000,2,1012000,2012000,1,0,2,0,500,2000,3,41\n"
        last = "5,4,6000,0,1018000,2018000,1,0,3,1,0,0,0,41\n"
        later = "5,5,5000,1,1023000,2023000,1,0,4,1,0,4000,8,41\n"
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "frames.csv"
            path.with_suffix(".1.csv").write_text(V5_HEADER + "\n" + first + middle)
            path.write_text(V5_HEADER + "\n" + middle + last + later)
            report = MOD.summarize(path, start=.01, end=.02, include_rotated=True)
        self.assertEqual(report["schema_version"], 5)
        self.assertEqual((report["intervals"], report["duplicate_rows"]), (2, 1))
        self.assertEqual(report["max_reported_dropped_events"], 1)
        self.assertEqual(report["shader_compile_starts"], 2)
        self.assertEqual(report["median_ms"], 7)
        self.assertEqual(report["pacing_sleep"]["median_ms"], .25)
        self.assertEqual(report["event_wait"], {"median_ms": 1, "p95_ms": 1.9, "p99_ms": 1.98, "max_ms": 2})
        self.assertEqual(report["event_polls"], {"total": 3, "mean_per_interval": 1.5, "max_per_interval": 3})

    def test_invalid_telemetry_is_skipped_instead_of_counted_as_zero(self):
        report = self.check_text(
            V5_HEADER + "\n"
            "5,2,4000,0,1004000,2004000,1,0,1,0,0,1000,1,41\n"
            "5,3,4000,1,1008000,2008000,1,0,2,0,0,,3,41\n"
            "5,4,4000,1,1012000,2012000,1,0,3,0,0,1000,-1,41\n"
            "5,5,4000,1,1016000,2016000,1,0,4,0,0,1000,2\n"
            "5,6,4000,1,1020000,2020000,1,0,5,0,0,80000,1500,3,41\n")
        self.assertEqual((report["intervals"], report["skipped_rows"]), (1, 4))
        self.assertEqual(report["shader_compile_starts"], 0)
        self.assertEqual(report["event_wait"]["median_ms"], 1)
        self.assertEqual(report["event_polls"]["total"], 1)

    def test_declared_version_must_match_frame_header(self):
        with self.assertRaisesRegex(ValueError, "schema"):
            self.check_text(V4_HEADER + "\n5,2,4000,0,1004000,2004000,1,0,1,0,0\n")

    def test_invalid_frame_headers(self):
        for header in (V4_HEADER + ",event_wait_us", V5_HEADER.replace("queue_id,", ""),
                       V5_HEADER + ",event_wait_us", V5_HEADER + ","):
            with self.subTest(header=header), self.assertRaises(ValueError):
                MOD.frame_schema(header.split(","))

    def test_rotated_schemas_four_and_five_cannot_be_combined(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "frames.csv"
            path.with_suffix(".1.csv").write_text(V4_HEADER + "\n4,2,4000,0,1004000,2004000,1,0,1,0,0\n")
            path.write_text(V5_HEADER + "\n5,3,4000,0,1008000,2008000,1,0,2,0,0,1000,2,41\n")
            with self.assertRaisesRegex(ValueError, "inconsistent frame schemas"):
                MOD.summarize(path, include_rotated=True)

    def test_schema_three_preserves_missing_time_and_loss(self):
        report = self.check_text(
            "schema_version,present_boundary,present_interval_us,shader_compile_starts,unix_us,monotonic_us,queue_id,frame_latency_wait_us,event_id,dropped_events\n"
            "3,2,16667,1,1000000,2000000,1,4000,1,0\n"
            "3,4,16667,0,2000000,3000000,1,5000,3,1\n", start=.5)
        self.assertEqual(report["schema_version"], 3)
        self.assertEqual(report["intervals"], 1)
        self.assertEqual(report["max_reported_dropped_events"], 1)
        self.assertAlmostEqual(report["total_logged_seconds"], 1.017)
        self.assertEqual(report["first_unix_us"], 983333)

    def test_rotations_preserve_timestamp_gaps_and_skip_missing_or_duplicate_rows(self):
        header='schema_version,present_boundary,present_interval_us,shader_compile_starts,unix_us,monotonic_us,queue_id,frame_latency_wait_us,event_id,dropped_events\n'
        first='3,100,16667,1,1000000,2000000,1,4000,100,0\n'
        missing='3,101,16667,0,,,1,4000,101,1\n'
        last='3,102,16667,0,2000000,3000000,1,5000,102,1\n'
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'frames-123.csv';oldest=path.with_suffix('.2.csv');middle=path.with_suffix('.1.csv')
            oldest.write_text(header+first);middle.write_text(header+first+missing);path.write_text(header+last)
            path.with_suffix('.events.csv').write_text('unrelated event stream')
            (path.parent/'frames-456.2.csv').write_text('unrelated process')
            report=MOD.summarize(path,include_rotated=True,start=.5)
            self.assertEqual(report['files'],list(map(str,[oldest,middle,path])))
            self.assertEqual((report['intervals'],report['skipped_rows'],report['duplicate_rows']),(1,1,1))
            self.assertEqual(report['oldest_retained_monotonic_us'],1983333)
            self.assertEqual(report['first_unix_us'],983333)
            self.assertAlmostEqual(report['total_logged_seconds'],1.017)
            self.assertIn('not the entire process lifetime',report['capture_scope'])
            self.assertEqual(MOD.summarize(path)['intervals'],1)
            result=subprocess.run([sys.executable,str(SCRIPT),str(path),'--include-rotated','--start-seconds','.5'],
                                  capture_output=True,text=True,check=True)
            self.assertEqual(json.loads(result.stdout),report)

    def test_sparse_event_stream_is_not_a_frame_csv(self):
        with self.assertRaises(ValueError):
            self.check_text('schema_version,event_id,event,owner_id,frame_id,chunk_id,unix_us,monotonic_us,duration_us,dropped_events\n')

    def test_schema_two_remains_supported(self):
        report = self.check_text("schema_version,present_boundary,present_interval_us,shader_compile_starts\n2,2,16667,1\n2,3,51000,0\n")
        self.assertEqual(report["schema_version"], 2)
        self.assertEqual(report["over_50ms"], 1)
        self.assertEqual(report["shader_compile_starts"], 1)

if __name__ == "__main__": unittest.main()

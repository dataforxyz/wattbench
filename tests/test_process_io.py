"""Exercise live diagnostics without starting workloads or writing to disk at speed."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from wattbench.collectors import read_proc_write_bytes
from wattbench.doctor import analyze_snapshot, run_doctor
from wattbench.formatting import format_doctor


class ProcessActivityTests(unittest.TestCase):
    def test_doctor_uses_measured_capacity_and_charge_threshold(self):
        self.assertEqual(analyze_snapshot({})["watt_budget"], [])
        result = analyze_snapshot({"battery": {"energy_full_wh": 53.53, "charge_limit_pct": 80}})
        self.assertEqual(result["watt_budget"][-1]["max_avg_watts"], 2.68)
        self.assertIn("2.14 W", next(f["summary"] for f in result["findings"] if f["area"] == "charge-limit"))

    def test_only_storage_counter_is_used(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for pid, data in {
                1: "wchar: 50000000\nwrite_bytes: 4096\ncancelled_write_bytes: 8000\n",
                2: "write_bytes: unknown\n",
                3: "cancelled_write_bytes: 9999\n",
                4: "write_bytes: 0\n",
            }.items():
                folder = root / "proc" / str(pid)
                folder.mkdir(parents=True)
                (folder / "io").write_text(data)
            self.assertEqual(read_proc_write_bytes(range(1, 6), root), {1: 4096, 4: 0})

    def sample(self, window=2):
        before = {
            1: ("busy", 1, 100),
            2: ("quiet", 80_000, 100),
            3: ("gone", 2, 100),
            4: ("no-access", 4, 100),
            5: ("reset", 1, 100),
            6: ("writer", 1, 100),
        }
        after = {**before, 1: ("busy", 241, 100), 3: ("reused", 900, 200), 4: ("no-access", 14, 100)}
        counters = [
            {1: 4096, 2: 0, 3: 0, 4: 200, 5: 100, 6: 0},
            {1: 74_004_096, 2: 0, 3: 900_000_000, 5: 50, 6: 4096},
        ]
        snapshot = {name: {} for name in ("system", "battery", "display", "pcie", "thermals")}
        with (
            patch("wattbench.doctor.collect_snapshot", return_value=snapshot),
            patch("wattbench.doctor.read_interrupts", return_value={}),
            patch("wattbench.doctor.read_proc_cpu_ticks", side_effect=[(1000, before), (1002, after)]),
            patch("wattbench.doctor.read_proc_write_bytes", side_effect=counters),
            patch("wattbench.collectors.os.sysconf", return_value=100),
            patch("wattbench.doctor.time.monotonic", side_effect=[100, 102]),
            patch("wattbench.doctor.time.sleep"),
        ):
            return run_doctor(sample_window_sec=window)

    def test_writers_ranked_independently_with_pid_and_counter_checks(self):
        report = self.sample()
        self.assertEqual([r["pid"] for r in report["live_procs"]], [1, 4])
        self.assertEqual([r["pid"] for r in report["live_writers"]], [1, 6])
        self.assertEqual(report["live_writers"][0]["write_bytes_per_sec"], 37_000_000)
        self.assertEqual(report["live_writers"][1]["cpu_pct"], 0)
        self.assertEqual(report["lifetime_procs"][0]["live_cpu_pct"], 0)
        self.assertEqual([f["area"] for f in report["findings"]], ["process-io"])
        for md in (False, True):
            output = format_doctor(report, markdown=md)
            self.assertIn("37.00 MB/s", output)
            self.assertIn("120.0% CPU", output)
            self.assertIn("0.0% now", output)
            self.assertIn("writer", output)

    def test_disabled_sample_never_implies_zero_live_cpu(self):
        report = self.sample(window=0)
        self.assertEqual(report["live_procs"], [])
        self.assertEqual(report["live_writers"], [])
        self.assertIsNone(report["lifetime_procs"][0]["live_cpu_pct"])
        self.assertNotIn("% now", format_doctor(report))

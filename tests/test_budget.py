"""Ensure battery projections describe only the measured windows."""
import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from wattbench.cli import main
from wattbench.collectors import collect_battery, collect_cpuidle
from wattbench.formatting import format_report
from wattbench.storage import WattbenchStore


class BudgetTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "test.db"
        self.db = WattbenchStore(self.path)
        self.addCleanup(self.db.close)
        self.now = 1_800_000_000
        clock = patch("wattbench.storage.time.time", return_value=self.now)
        clock.start()
        self.addCleanup(clock.stop)

    def sample(self, ago, w=5, screen="on", lid="open", status="Discharging",
               full=50, energy=None, limit=80, profile="balanced", brightness=50,
               hz=60, activity=None, mono=None):
        return self.db.save_sample({
            "timestamp": self.now - ago, "monotonic_sec": mono,
            "system": {"kernel": "k", "power_profile": profile},
            "battery": {"status": status, "energy_full_wh": full, "energy_now_wh": energy,
                        "discharge_w": w, "charge_limit_pct": limit},
            "display": {"screen_state": screen, "lid_state": lid,
                        "backlight_pct": brightness, "primary_refresh_hz": hz},
            "activity": activity,
        })

    def report(self, boot=0, **kwargs):
        return self.db.query_report(boot_time=boot, **kwargs)

    def budget(self, **kwargs):
        return self.report(**kwargs)["work_budget"]

    def test_time_weighted_irregular_intervals_and_clipped_first_pair(self):
        self.sample(150, 2)
        self.sample(90, 6)
        self.sample(0, 12)
        b = self.budget(minutes=2, timeline=True)
        # The cutoff is midway through a linear ramp from 2 to 6 W.
        on = b["screen_on"]
        self.assertEqual(on["seconds"], 120)
        self.assertEqual(on["mean_w"], 8)
        self.assertAlmostEqual(on["wh"], (30 * 5 + 90 * 9) / 3600)
        self.assertEqual(on["projected_hours"], 6.25)
        self.assertEqual(on["gap_w"], 5.5)
        self.assertEqual(b["timeline"][0]["start_ts"], self.now - 120)
        self.assertEqual(b["timeline"][0]["mean_w"], 5)
        self.assertEqual(b["charge_limit"], {"pct": 80, "wh": 40, "target_w": 2, "projected_hours": 5})
        self.assertNotIn("timeline", self.budget())

    def test_charge_threshold_and_missing_or_changed_full_capacity(self):
        self.sample(180, full=None)
        self.sample(120, full=0)
        b = self.budget()
        self.assertIsNone(b["target_w"])
        self.assertIsNone(b["screen_on"]["projected_hours"])
        self.assertNotIn("charge_limit", b)
        self.sample(60, status="Charging", full=54, limit=None)
        self.sample(0, full=None)
        self.sample(-60, full=60)
        b = self.budget()
        self.assertAlmostEqual(b["target_w"], 2.7)
        self.assertNotIn("charge_limit", b)

    def test_latest_discharge_separates_charge_cycles_and_preserves_unknown_time(self):
        self.sample(540, energy=28)
        self.sample(480, energy=27)
        self.sample(420, energy=32, status="Charging")
        self.sample(360, energy=34, screen="unknown")
        self.sample(300, energy=33)
        self.sample(240, energy=32)
        self.sample(60, energy=32)
        self.sample(0, energy=31)
        self.db.conn.execute(
            "INSERT INTO sleep_sessions(pre_ts,post_ts,duration_sec) VALUES (?,?,?)",
            (self.now - 220, self.now - 100, 120),
        )
        span = self.report(power_profile="performance")["latest_discharge"]
        self.assertEqual(span["start_ts"], self.now - 360)
        self.assertEqual(span["gauge_drop_wh"], 3)
        self.assertEqual(span["screen_time"]["on_sec"], 120)
        self.assertEqual(span["screen_time"]["suspended_sec"], 120)
        self.assertEqual(span["screen_time"]["unknown_sec"], 120)
        self.assertEqual(self.report(minutes=1)["latest_discharge"]["gauge_drop_wh"], 1)
        self.db.conn.execute("UPDATE samples SET energy_now_wh = 36 WHERE ts >= ?", (self.now - 60,))
        self.assertEqual(self.report()["latest_discharge"]["start_ts"], self.now - 60)
        self.db.conn.execute("UPDATE samples SET energy_full_wh = 51 WHERE ts = ?", (self.now,))
        self.assertIsNone(self.report()["latest_discharge"])

    def test_work_labels_merge_overlaps_clip_boundaries_and_exclude_locks_and_ac(self):
        self.sample(300, 2, activity={"locked": False})
        self.sample(240, 6, activity={"locked": False})
        self.sample(180, 6, activity={"locked": False})
        self.sample(120, 6, activity={"locked": True})
        self.sample(60, 6, status="Charging", activity={"locked": False})
        self.sample(0, 6, activity={"locked": False})
        for start, end, tag in ((300, 0, "idle"), (270, 180, "work"), (210, 0, "work")):
            self.db.save_run({"created_at": self.now - end, "started_at": self.now - start,
                              "label": "example", "scenario": tag, "summary": {}, "environment": {}})
        b = self.budget()["tagged_work"]
        self.assertEqual(b["window_sec"], 270)
        self.assertEqual(b["seconds"], 90)
        self.assertAlmostEqual(b["wh"], (30 * 5 + 60 * 6) / 3600)
        self.assertEqual(self.budget(minutes=4)["tagged_work"]["seconds"], 60)
        self.assertEqual(self.budget(minutes=3)["tagged_work"]["seconds"], 0)
        self.assertIn("Tagged work", format_report(self.report()))

    def test_tagged_work_requires_known_lock_and_actual_measurement_times(self):
        self.sample(120)
        self.sample(60)
        self.sample(0)
        run = {"created_at": self.now, "label": "historical", "scenario": "work",
               "summary": {"duration_sec": 120}, "environment": {}}
        self.db.save_run(run)
        self.assertEqual(self.budget()["tagged_work"]["window_sec"], 0)
        self.db.save_run({**run, "started_at": self.now - 120})
        work = self.budget()["tagged_work"]
        self.assertEqual(work["window_sec"], 120)
        self.assertEqual(work["seconds"], 0)
        self.assertIsNone(work["mean_w"])

    def test_transitions_unknown_gaps_and_boot_are_unpriced(self):
        self.sample(720, 10)
        self.sample(660, 10, status="Charging")
        self.sample(600)
        self.sample(540, screen="unknown")
        self.sample(480)
        self.sample(420, screen="off")
        self.sample(360, screen="off", w=None)
        self.sample(300)
        self.sample(180)
        self.sample(120)
        self.sample(60)
        self.sample(0)
        self.db.conn.execute(
            "INSERT INTO sleep_sessions(pre_ts,post_ts,duration_sec) VALUES (?,?,?)",
            (self.now - 100, self.now - 81, 19),
        )
        b = self.budget(boot=self.now - 150)
        self.assertEqual(b["screen_on"]["seconds"], 60)
        self.assertIsNone(b["screen_off"]["mean_w"])
        self.assertEqual(b["screen_off"]["seconds"], 0)

    def test_subsets_require_same_flags_and_full_window_ignores_filters(self):
        both = {"blocked": {"sleep": True, "lid": True}, "playback": True}
        self.sample(240, activity=both)
        self.sample(180, activity=both)
        self.sample(120, screen="off", lid="closed", activity=both)
        self.sample(60, screen="off", lid="closed", activity=both)
        self.sample(0, screen="off", lid="open", activity={"blocked": True})
        b = self.budget()
        self.assertEqual(b["screen_off"]["seconds"], 120)
        for key in ("closed_off", "playback_on", "lid_blocked_off", "sleep_blocked_off", "sleep_blocked_on"):
            self.assertEqual(b["subsets"][key]["seconds"], 60, key)
        filtered = self.report(power_profile="performance", screen_state="off", lid_state="closed")
        self.assertEqual(filtered["awake_by_kernel"], {})
        self.assertEqual(filtered["work_budget"], b)

    def test_lowest_window_uses_exact_start_and_resets_on_changed_settings(self):
        self.sample(1000, 40)
        self.sample(920, 10)
        self.sample(840, 2)
        for ago in range(780, -1, -60):
            self.sample(ago, 2)
        # The best 900 seconds start at 8 W, 20s into the second pair.
        low = self.budget()["lowest_15min"]
        self.assertEqual(low["end_ts"], self.now)
        self.assertEqual(low["start_ts"], self.now - 900)
        self.assertAlmostEqual(low["mean_w"], (60 * 5 + 840 * 2) / 900)
        for field in ("brightness_pct", "refresh_hz", "power_profile", "lid_state", "screen_state"):
            self.db.conn.execute("SAVEPOINT change")
            self.db.conn.execute(f"UPDATE samples SET {field} = 'changed' WHERE ts = ?", (self.now - 480,))
            self.assertIsNone(self.budget()["lowest_15min"])
            self.db.conn.execute("ROLLBACK TO change")
        self.db.conn.execute("DELETE FROM samples WHERE ts = ?", (self.now - 480,))
        self.assertIsNone(self.budget()["lowest_15min"])

    def test_lock_status_requires_both_endpoints_and_stays_independent_of_lid(self):
        self.sample(300)
        self.sample(240, activity={"locked": False})
        self.sample(180, activity={"locked": False})
        self.sample(120, activity={"locked": True}, lid="closed")
        self.sample(60, activity={"locked": True}, lid="closed")
        self.sample(0, activity={"locked": True}, screen="off", lid="closed")
        budget = self.budget(timeline=True)
        self.assertEqual(budget["screen_on"]["seconds"], 240)
        for key in ("unlocked_on", "locked_on", "closed_on"):
            self.assertEqual(budget["subsets"][key]["seconds"], 60)
        self.assertIs(budget["timeline"][-1]["locked"], True)

    def test_energy_gauge_needs_stable_capacity_and_contiguous_readings(self):
        for i in range(16):
            self.sample(960 - 60 * i, 12, energy=30 - 0.1 * i)
        self.assertIsNone(self.budget()["screen_on_gauge_check"])
        self.sample(0, 12, energy=27)
        check = self.budget()["screen_on_gauge_check"]
        self.assertEqual(check["seconds"], 960)
        self.assertEqual(check["gauge_wh"], 3)
        self.assertEqual(check["sampled_wh"], 3.2)
        self.assertEqual(check["gauge_w"], 11.25)
        self.assertEqual(check["sampled_w"], 12)
        self.db.conn.execute("UPDATE samples SET energy_full_wh = 52 WHERE id = 6")
        self.assertIsNone(self.budget()["screen_on_gauge_check"])
        self.db.conn.execute("UPDATE samples SET energy_full_wh = 50, energy_now_wh = 30 WHERE id = 6")
        self.assertIsNone(self.budget()["screen_on_gauge_check"])

    def test_repeated_meter_needs_unchanged_energy_and_unbroken_screen_state(self):
        self.sample(300, 7.54, energy=30)
        self.sample(240, 7.54, energy=30)
        self.sample(180, 7.54, energy=29)
        self.sample(120, 7.54, energy=29, screen="off")
        self.sample(60, 7.54, energy=29, screen="off")
        self.assertEqual(self.budget()["longest_repeated_readings"], {})
        self.sample(0, 7.54, energy=29, screen="off")
        repeated = self.budget()["longest_repeated_readings"]
        self.assertEqual(repeated["off"]["seconds"], 120)
        self.assertIn("Short estimates may be stale", format_report(self.report()))
        self.assertEqual(self.budget(boot=self.now - 30)["longest_repeated_readings"], {})

    def test_workload_rates_only_match_previous_full_pair_and_coverage(self):
        self.sample(270, 7)
        def interval(ago, seconds, **extra):
            return {"interval": {"from_ts": self.now - ago, "seconds": seconds, **extra}}
        self.sample(210, 7, activity=interval(270, 60, cpu_cores=8))  # clipped
        self.sample(150, 9, activity=interval(211, 60, cpu_cores=3))  # wrong baseline
        self.sample(90, 11, activity=interval(150, 60.2, cpu_cores=1, gpu_awake_pct=20,
                    unit_cpu_pct={"job.slice": 75}, wifi_tx_Bps=700000, wifi_rx_Bps=500000,
                    cpu_pct={"app": 50}, writes_Bps={"app": 1000}))
        self.sample(0, 5, activity=interval(90, 90, cpu_cores=0, cpu_pct={"app": 25},
                    writes_Bps={"app": 500}))
        b = self.budget(minutes=4, timeline=True)
        self.assertIsNone(b["timeline"][0]["activity"])
        self.assertIsNone(b["timeline"][1]["activity"])
        w = b["workload"]["on"]
        self.assertEqual(w["seconds"], 150)
        self.assertEqual(w["means"]["cpu_cores"], 0.4)
        self.assertEqual(w["means"]["gpu_awake_pct"], 20)
        self.assertEqual(w["coverage_sec"]["gpu_awake_pct"], 60)
        self.assertEqual(w["cpu_leaders"], [{"name": "app", "cpu_sec": 52.5}])
        self.assertEqual(w["write_leaders"], [{"name": "app", "bytes": 105000, "peak_Bps": 1000}])
        self.assertEqual(w["unit_leaders"], [{"name": "job.slice", "cpu_sec": 45}])
        self.assertEqual(w["wifi_load"]["at_least_1M"]["seconds"], 60)
        self.assertEqual(w["highest_draw"][0]["seconds"], 60)
        self.assertEqual(w["highest_draw"][0]["mean_w"], 10)
        self.assertEqual(w["cpu_load"]["below_0.25"]["seconds"], 90)
        self.assertEqual(w["cpu_load"]["at_least_1"]["mean_w"], 10)

    def test_legacy_or_corrupt_extra_keeps_battery_readings(self):
        self.sample(120)
        self.sample(60)
        self.sample(0, activity={"interval": {"from_ts": self.now - 60, "seconds": 60,
                    "cpu_pct": [1], "writes_Bps": True, "disk_write_Bps": "n/a"}})
        self.db.conn.execute("UPDATE samples SET extra_json = 'bad json' WHERE id = 1")
        self.db.conn.execute("UPDATE samples SET extra_json = '[]' WHERE id = 2")
        r = self.report(timeline=True)
        self.assertEqual(r["work_budget"]["screen_on"]["mean_w"], 5)
        self.assertIn("Battery intervals", format_report(r, markdown=True))

    def test_sustained_check_includes_ac_and_breaks_on_missing_data(self):
        self.sample(420, status="Charging", screen="unknown")
        match = {"app": {"cpu_pct": 90, "writes_Bps": 12_000_000}}
        for ago, writers in ((360, match), (300, {}), (240, match), (180, None),
                             (120, match), (60, match), (0, {})):
            activity = {"interval": {"from_ts": self.now - ago - 60, "seconds": 60,
                                     "busy_writers": writers}}
            self.sample(ago, status="Charging", screen="unknown", activity=activity)
        b = self.budget()
        self.assertEqual(b["screen_on"]["seconds"], 0)
        self.assertEqual(b["writer_watch"]["seconds"], 360)
        self.assertEqual(b["writer_watch"]["sustained"], [{
            "name": "app", "start_ts": self.now - 180, "end_ts": self.now - 60,
            "seconds": 120, "bytes": 1_440_000_000,
        }])
        self.assertIn("1440 MB", format_report(self.report()))
        self.assertEqual(self.budget(boot=self.now - 90)["writer_watch"]["sustained"], [])
        self.assertEqual(self.budget(minutes=2)["writer_watch"]["sustained"], [])

    def test_cli_and_formatting(self):
        self.sample(90)
        self.sample(30)
        for suffix in ([], ["--markdown"], ["--json"]):
            text = io.StringIO()
            with redirect_stdout(text):
                code = main(["--db", str(self.path), "report", "--minutes", "3", "--timeline", *suffix])
            self.assertEqual(code, 0)
            if suffix == ["--json"]:
                result = json.loads(text.getvalue())
                self.assertEqual(result["screen_time"]["window_sec"], 180)
                self.assertEqual(len(result["work_budget"]["timeline"]), 1)
            else:
                self.assertIn("3-minute report", text.getvalue())
                self.assertIn("80% charge limit", text.getvalue())
                self.assertIn("5.00 W time-weighted", text.getvalue())
                self.assertIn("Battery intervals", text.getvalue())
        for args in (["--minutes", "0"], ["--minutes", "10", "--days", "1"]):
            with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                main(["--db", str(self.path), "report", *args])

    def test_threshold_sensor_and_numeric_idle_state_order(self):
        root = self.path.parent
        bat = root / "sys/class/power_supply/BAT0"
        bat.mkdir(parents=True)
        (bat / "type").write_text("Battery")
        for raw, expected in (("80", 80), ("100", 100), ("0", None), ("101", None), ("", None)):
            (bat / "charge_control_end_threshold").write_text(raw)
            self.assertEqual(collect_battery(root)["charge_limit_pct"], expected)
        for n in (0, 2, 10):
            (root / f"sys/devices/system/cpu/cpu0/cpuidle/state{n}").mkdir(parents=True)
        self.assertEqual(collect_cpuidle(root)["states"][-1]["name"], "state10")

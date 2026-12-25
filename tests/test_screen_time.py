"""Elapsed screen time must not turn gaps or suspend into battery use."""

import io
import json
import sqlite3
import tempfile
import unittest
from contextlib import closing, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from wattbench.cli import main
from wattbench.formatting import format_report
from wattbench.storage import WattbenchStore


class ScreenTimeTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "samples.db"
        self.store = WattbenchStore(self.path)
        self.addCleanup(self.store.close)
        self.now = 1_800_000_000
        clock = patch("wattbench.storage.time.time", return_value=self.now)
        clock.start()
        self.addCleanup(clock.stop)

    def sample(self, ago, state="on", status="Discharging", lid="open", mono=None, kernel="k"):
        self.store.save_sample({
            "timestamp": self.now - ago,
            "monotonic_sec": mono,
            "system": {"kernel": kernel, "power_profile": "balanced"},
            # Screen time should work even if power_now is missing.
            "battery": {"status": status},
            "display": {"screen_state": state, "lid_state": lid},
        })

    def report(self, boot=0, **filters):
        return self.store.query_report(days=1, boot_time=boot, **filters)

    def sleep(self, pre, post, kind="deep"):
        self.store.conn.execute(
            "INSERT INTO sleep_sessions(pre_ts,post_ts,duration_sec,mem_sleep) VALUES (?,?,?,?)",
            (self.now - pre, self.now - post, pre - post, kind),
        )

    def test_midpoints_and_power_source_transitions(self):
        self.sample(245, status="Charging")
        self.sample(185, status="Charging")
        self.sample(125)
        self.sample(60, "off", lid="closed")
        self.sample(0, "off", lid="closed")
        t = self.report()["screen_time"]
        self.assertEqual(t["known_sec"], 245)
        self.assertEqual(t["on_sec"], 152.5)
        self.assertEqual(t["on_while_discharging_sec"], 62.5)
        self.assertEqual(t["off_sec"], 92.5)
        self.assertEqual(t["off_while_discharging_sec"], 92.5)
        self.assertEqual(t["off_lid_closed_while_discharging_sec"], 92.5)
        self.assertEqual(t["unknown_sec"], 86400 - 245)
        filtered = self.report(screen_state="off", lid_state="open", power_profile="power-saver")
        self.assertEqual(filtered["screen_time"], t)
        self.assertEqual(filtered["awake_by_kernel"], {})

    def test_never_bridge_unknown_rows_gaps_or_the_last_reading(self):
        self.sample(600)
        self.sample(540)
        self.sample(480, "unknown")
        self.sample(420)
        self.sample(300)
        self.sample(240, "off")
        self.sample(60)
        self.sample(-5)
        t = self.report()["screen_time"]
        self.assertEqual(t["on_sec"], 90)
        self.assertEqual(t["off_sec"], 30)
        self.assertEqual(t["unknown_sec"], 86400 - 120)

    def test_cutoff_clips_the_first_interval_at_the_actual_time(self):
        self.sample(86420)
        self.sample(86360, "off")
        self.sample(86300, "off")
        t = self.report()["screen_time"]
        self.assertEqual((t["on_sec"], t["off_sec"]), (10, 90))

    def test_sleep_just_before_cutoff_invalidates_the_first_pair(self):
        self.sample(86440)
        self.sleep(86430, 86410)
        self.sample(86380)
        self.sample(86320)
        report = self.report()
        self.assertEqual(report["screen_time"]["on_sec"], 60)
        self.assertEqual(report["screen_time"]["suspended_sec"], 0)
        self.assertEqual(report["sleep_sessions"], [])

    def test_short_sleep_reset_and_reboot_are_never_screen_time(self):
        for ago in range(360, -1, -60):
            self.sample(ago)
        self.sleep(330, 310)
        self.sleep(200, 180, "deep (hard-reset)")
        t = self.report(boot=self.now - 90)["screen_time"]
        self.assertEqual(t["suspended_sec"], 20)
        self.assertEqual(t["known_sec"], 180)
        self.assertEqual(t["unknown_sec"], 86400 - 180 - 20)

    def test_sleep_union_clips_to_window_and_ignores_an_unfinished_session(self):
        self.sleep(87000, 86000)
        self.sleep(86200, 85900)
        self.sample(120)
        self.sample(60)
        self.store.record_sleep_pre({"timestamp": self.now - 40}, boot_time=0)
        self.sample(0)
        t = self.report()["screen_time"]
        self.assertEqual(t["suspended_sec"], 500)
        self.assertEqual(t["known_sec"], 60)

    def test_time_steps_and_unlogged_sleeps_are_excluded(self):
        self.sample(360, mono=220)
        self.sample(300, mono=280)
        self.sample(240, mono=295)  # 45 seconds missing on the awake clock
        self.sample(180, mono=10)   # reboot with the same kernel
        self.sample(120, mono=70, kernel="new")
        self.sample(60, mono=130, kernel="new")
        self.sample(0, mono=230, kernel="new")
        self.assertEqual(self.report()["screen_time"]["on_sec"], 120)

    def test_backward_wall_clock_cannot_join_unrelated_readings(self):
        self.sample(300)
        self.sample(240)
        self.sample(120)
        self.sample(180)  # written after the clock was corrected
        self.sample(60)
        self.assertEqual(self.report()["screen_time"]["known_sec"], 60)

    def test_timer_jitter_and_duplicate_timestamps(self):
        self.sample(301)
        self.sample(211)
        self.sample(211)
        self.sample(120)
        self.sample(60)
        t = self.report()["screen_time"]
        self.assertEqual(t["known_sec"], 150)
        self.assertEqual(t["known_sec"] + t["unknown_sec"] + t["suspended_sec"], 86400)

    def test_unsupported_screen_state_does_not_claim_zero_minutes_on(self):
        self.sample(180, state="unknown")
        self.sample(120, state="unknown")
        self.sample(60, state="on")
        report = self.report()
        self.assertEqual(report["screen_time"]["known_sec"], 0)
        for md in (True, False):
            self.assertIn("Screen-on time unavailable", format_report(report, markdown=md))
        self.sample(0, state="on")
        self.assertIn("Screen on 1m (1m on battery)", format_report(self.report()))

    def test_cli_text_markdown_and_json(self):
        self.sample(120, "off", status="Unknown")
        self.sample(60, "off", status="Unknown")
        self.sample(0, "off", status="Unknown")
        for flag in ([], ["--markdown"], ["--json"]):
            out = io.StringIO()
            with redirect_stdout(out):
                rc = main(["--db", str(self.path), "report", "--days", "1", *flag])
            self.assertEqual(rc, 0)
            if flag == ["--json"]:
                t = json.loads(out.getvalue())["screen_time"]
                self.assertEqual(t["on_sec"], 0)
                self.assertEqual(t["unknown_power_sec"], 120)
            else:
                self.assertIn("Screen on 0m", out.getvalue())
                self.assertIn("Awake with screen off 2m", out.getvalue())
                self.assertIn("Battery status unavailable", out.getvalue())

    def test_previous_display_schema_preserves_existing_states(self):
        old = self.path.with_name("older.db")
        with closing(sqlite3.connect(old)) as db, db:
            db.execute("""CREATE TABLE samples(
                id INTEGER PRIMARY KEY, ts REAL, kernel TEXT, status TEXT, power_profile TEXT,
                discharge_w REAL, energy_full_wh REAL, brightness_pct REAL, refresh_hz REAL,
                screen_state TEXT, lid_state TEXT)""")
            db.executemany(
                "INSERT INTO samples(ts,status,screen_state,lid_state) VALUES (?, 'Discharging','on','closed')",
                [(self.now - 120,), (self.now - 60,)],
            )
        for _ in range(2):
            with WattbenchStore(old) as store:
                t = store.query_report(days=1, boot_time=0)["screen_time"]
                self.assertEqual(t["on_while_discharging_sec"], 60)

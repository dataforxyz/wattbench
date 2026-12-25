"""Display power and lid telemetry, including old passive logs."""

import io
import json
import sqlite3
import tempfile
import time
import unittest
from contextlib import closing, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from wattbench.cli import main
from wattbench.collectors import collect_display, collect_sleep_snapshot
from wattbench.formatting import format_report
from wattbench.storage import WattbenchStore


class DisplayTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.db = self.root / "wattbench.db"

    def write(self, path, value):
        file = self.root / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(value + "\n")

    def display(self, monitors, lid=None):
        def run(cmd):
            if cmd[0] == "hyprctl":
                self.assertEqual(cmd, ["hyprctl", "monitors", "all", "-j"])
                return json.dumps(monitors)
            self.assertEqual(cmd[-1], "LidClosed")
            return lid

        with patch("wattbench.collectors._run_cmd", side_effect=run):
            return collect_display(self.root)

    def test_screen_off_with_open_lid_and_nonzero_backlight(self):
        self.write("proc/acpi/button/lid/LID0/state", "state:      open")
        self.write("sys/class/backlight/panel/brightness", "60")
        self.write("sys/class/backlight/panel/max_brightness", "100")
        d = self.display([{"name": "eDP-1", "dpmsStatus": False, "refreshRate": 120}])
        self.assertEqual((d["screen_state"], d["lid_state"]), ("off", "open"))
        self.assertEqual(d["backlight_pct"], 60)
        self.assertEqual(d["primary_refresh_hz"], 120)

    def test_closed_lid_with_external_display(self):
        self.write("sys/class/input/input1/capabilities/sw", "0 1")
        panel = {"name": "eDP-1", "disabled": True, "dpmsStatus": True, "refreshRate": 120}
        external = {"name": "DP-1", "dpmsStatus": True, "refreshRate": 60}
        d = self.display([panel, external], "b true")
        self.assertEqual((d["screen_state"], d["lid_state"]), ("on", "closed"))
        self.assertEqual(d["primary_refresh_hz"], 60)
        self.assertEqual(d["screen_source"], "hyprland")
        self.assertEqual({m["name"]: m["dpms"] for m in d["monitors"]}, {"eDP-1": False, "DP-1": True})
        external["dpmsStatus"] = False
        self.assertEqual(self.display([panel, external], "b true")["screen_state"], "off")

    def test_unknown_power_and_lid_are_not_defaults(self):
        self.write("sys/class/input/input2/capabilities/sw", "2")
        for monitors in ([], None, {}, [None], [{"name": "eDP-1"}], [{"dpmsStatus": "false"}],
                         [{"dpmsStatus": False}, {"dpmsStatus": None}]):
            with self.subTest(monitors=monitors):
                d = self.display(monitors, "b false")
                self.assertEqual((d["screen_state"], d["lid_state"]), ("unknown", "unknown"))
        self.write("sys/class/input/input1/capabilities/sw", "1")
        d = self.display([{"dpmsStatus": None}, {"dpmsStatus": True}])
        self.assertEqual((d["screen_state"], d["lid_state"]), ("on", "unknown"))
        self.assertEqual(self.display([], "b false")["lid_state"], "open")

    def test_virtual_output_cannot_keep_screen_on(self):
        d = self.display([{"name": "eDP-1", "dpmsStatus": False}, {"name": "HEADLESS-1", "dpmsStatus": True}])
        self.assertEqual(d["screen_state"], "off")

    def test_drm_fallback_ignores_stale_power_on_unused_connectors(self):
        with patch("wattbench.collectors._run_cmd", return_value="invalid JSON"):
            for name, status, enabled in (
                ("card1-DP-1", "disconnected", "enabled"),
                ("card1-Writeback-1", "connected", "enabled"),
                ("card1-eDP-1", "connected", "disabled"),
            ):
                base = f"sys/class/drm/{name}"
                self.write(f"{base}/status", status)
                self.write(f"{base}/enabled", enabled)
                self.write(f"{base}/dpms", "On")
            d = collect_display(self.root)
            self.assertEqual((d["screen_source"], d["screen_state"]), ("drm", "off"))
            self.write("sys/class/drm/card1-DP-1/status", "connected")
            self.assertEqual(collect_display(self.root)["screen_state"], "on")
            self.write("sys/class/drm/card1-DP-1/dpms", "Off")
            self.assertEqual(collect_display(self.root)["screen_state"], "off")
            self.write("sys/class/drm/card1-DP-1/dpms", "unknown")
            self.assertEqual(collect_display(self.root)["screen_state"], "unknown")

    def test_sleep_hook_does_not_probe_displays(self):
        with patch("wattbench.collectors._run_cmd", return_value=None) as run:
            collect_sleep_snapshot(self.root)
        self.assertFalse(any(c.args[0][0] in ("hyprctl", "busctl") for c in run.call_args_list))

    def test_old_log_migrates_once_and_keeps_unknowns(self):
        with closing(sqlite3.connect(self.db)) as conn, conn:
            conn.execute("""CREATE TABLE samples (
                id INTEGER PRIMARY KEY, ts REAL, kernel TEXT, status TEXT, power_profile TEXT,
                discharge_w REAL, energy_full_wh REAL, brightness_pct REAL, refresh_hz REAL
            )""")
            conn.execute("INSERT INTO samples VALUES (1, ?, 'k', 'Discharging', 'balanced', 5, 55, 80, 120)",
                         (time.time(),))
        for _ in range(2):
            with WattbenchStore(self.db) as store:
                self.assertFalse(store.query_report(screen_state="on")["awake_by_kernel"])
                report = store.query_report(screen_state="unknown", lid_state="unknown")
                rows = report["awake_by_kernel"]["k"]
                self.assertEqual(len(rows), 1)
                self.assertEqual((rows[0]["brightness_pct"], rows[0]["refresh_hz"]), (80, 120))
                self.assertIn("screen=unknown lid=unknown", format_report(report))

    def test_report_and_cli_keep_awake_states_separate(self):
        self.write("sys/class/input/input1/capabilities/sw", "1")
        with WattbenchStore(self.db) as store:
            for dpms, lid, watts in ((True, "b false", 7), (False, "b false", 2), (True, "b true", 4)):
                store.save_sample({
                    "system": {"kernel": "k", "power_profile": "balanced"},
                    "battery": {"status": "Discharging", "discharge_w": watts},
                    "display": self.display([{"name": "DP-1", "dpmsStatus": dpms}], lid),
                })
            extra = json.loads(store.conn.execute("SELECT extra_json FROM samples WHERE id=2").fetchone()[0])
            self.assertIs(extra["monitors"][0]["dpms"], False)
            self.assertEqual(extra["screen_source"], "hyprland")
            report = store.query_report()
            md = format_report(report, markdown=True)
            self.assertIn("| on | open | 1 | 7.00 W |", md)
            self.assertIn("| off | open | 1 | 2.00 W |", md)
            self.assertIn("| on | closed | 1 | 4.00 W |", md)
            self.assertEqual(len(report["awake_by_kernel_profile"][0]["samples"]), 3)
            self.assertIn("No passive battery samples match", format_report(store.query_report(lid_state="unknown")))
        out = io.StringIO()
        with redirect_stdout(out):
            rc = main(["--db", str(self.db), "report", "--profile", "balanced",
                       "--screen", "on", "--lid", "open", "--json"])
        self.assertEqual(rc, 0)
        rows = json.loads(out.getvalue())["awake_by_kernel"]["k"]
        self.assertEqual([r["discharge_w"] for r in rows], [7])
        self.assertEqual((rows[0]["screen_state"], rows[0]["lid_state"]), ("on", "open"))

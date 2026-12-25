"""Passive deltas must be cheap and preserve partial visibility and privacy."""
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from wattbench.activity import (
    _audio, _blocks, _cache_path, _leaders, _locked, _rates, _system_counts, _unit_counts,
    _unit_leaders, collect_activity,
)
from wattbench.collectors import _power_profile, collect_passive_snapshot
from wattbench.storage import WattbenchStore


class ActivityTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.db = self.root / "data.db"
        self.db.touch()
        env = patch.dict(os.environ, XDG_RUNTIME_DIR=temp.name)
        env.start()
        self.addCleanup(env.stop)
        lock = patch("wattbench.activity._locked", return_value=None)
        lock.start()
        self.addCleanup(lock.stop)

    def write(self, name, text):
        p = self.root / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)

    def test_compute_interval_and_ignore_missing_or_reset_counters(self):
        a = {"busy": 70, "intr": 100, "ctxt": 3, "deep_us": 0, "cpus": 4,
             "gpu_active": 500, "gpu_suspended": 200, "wifi_rx/3": 5, "disk_write/sda": 300}
        b = {"busy": 82, "intr": 680, "ctxt": 0, "deep_us": 32e6, "cpus": 4,
             "gpu_active": 3000, "gpu_suspended": 7700, "wifi_rx/9": 55, "disk_write/sda": 1300}
        self.assertEqual(_rates(a, b, 10), {
            "cpu_cores": 1.2, "irq_s": 58, "gpu_awake_pct": 25, "deep_idle_pct": 80, "disk_write_Bps": 100,
        })

    def test_process_reuse_aggregation_redaction_and_missing_permissions(self):
        old = {"1": [100, 5, 0], "2": [20, 40, 1], "3": [80, 0, None], "4": [90, 100, 5]}
        new = {"1": [101, 500, 9999], "2": [20, 140, 101], "3": [80, 100, 500], "4": [90, 100, 4]}
        labels = {"1": "reused", "2": "app /private/file", "3": "app", "4": "reset"}
        with patch("wattbench.activity.os.sysconf", return_value=100):
            self.assertEqual(_leaders(old, new, labels, 2), {
                "cpu_pct": {"app": 100}, "writes_Bps": {"app": 50}, "busy_writers": {},
            })

    def test_busy_writers_require_both_rates_on_same_visible_process(self):
        before = {str(i): [10, 0, 0] for i in range(5)}
        after = {"0": [10, 50, 20_000_000], "1": [10, 500, 0], "2": [10, 0, 50_000_000],
                 "3": [11, 500, 80_000_000], "4": [10, 500, None]}
        names = {"0": "repeat", "1": "app", "2": "app", "3": "reused", "4": "hidden"}
        with patch("wattbench.activity.os.sysconf", return_value=100):
            w = _leaders(before, after, names, 2)
            self.assertEqual(w["busy_writers"], {"repeat": {"cpu_pct": 25, "writes_Bps": 10_000_000}})
            self.assertNotIn("busy_writers", _leaders({}, after, names, 2))

    def test_physical_disk_not_virtual_and_wifi_counters_separate(self):
        self.write("proc/stat", "cpu  10 3 2 100 5 2 3 0 5 1\nintr 100 20 30\nprocesses 42\n")
        self.write("sys/block/nvme0n1/device/info", "test")
        self.write("sys/block/nvme0n1/stat", "5 0 10 0 4 0 20 0")
        self.write("sys/block/dm-0/stat", "5 0 10 0 4 0 20 0")
        self.write("sys/class/net/wlan0/wireless/data", "")
        for idx, device in enumerate(("wlan0", "tailscale0", "lo")):
            self.write(f"sys/class/net/{device}/ifindex", str(idx))
            self.write(f"sys/class/net/{device}/statistics/tx_bytes", "650")
        with patch("wattbench.activity.os.sysconf", return_value=100):
            self.assertEqual(_system_counts(self.root, []), {
                "busy": 0.2, "intr": 100, "processes": 42, "disk_read/nvme0n1": 5120,
                "disk_write/nvme0n1": 10240, "wifi_tx/0": 650, "tailscale_tx/1": 650,
            })

    def test_context_and_direct_profile_fallback(self):
        with patch("wattbench.activity._run_cmd", side_effect=["true", "false", None, "unsupported"]) as cmd:
            self.assertTrue(_locked())
            self.assertFalse(_locked())
            self.assertIsNone(_locked())
            self.assertIsNone(_locked())
            cmd.assert_called_with(["omarchy-shell", "lock", "isLocked"], timeout=1.0)
        self.assertIsNone(_audio(self.root, "p"))
        self.write("proc/asound/card0/pcm0p/sub0/status", "state: RUNNING\n")
        self.write("proc/asound/card0/pcm1c/sub0/status", "closed\n")
        self.assertTrue(_audio(self.root, "p"))
        self.assertFalse(_audio(self.root, "c"))
        with patch("wattbench.activity._run_cmd", side_effect=['s "sleep:handle-lid-switch"', None]):
            self.assertEqual(_blocks(), {"sleep": True, "lid": True, "idle": False})
            self.assertIsNone(_blocks())
        with patch("wattbench.collectors._run_cmd", side_effect=['s "power-saver"', None, "balanced"]):
            self.assertEqual(_power_profile(), "power-saver")
            self.assertEqual(_power_profile(), "balanced")

    def test_cache_and_durable_storage(self):
        self.write("proc/sys/kernel/random/boot_id", "this-boot")
        self.write("proc/stat", "intr 100\n")
        snap = {"timestamp": 1000, "monotonic_sec": 10}
        with patch("wattbench.activity._blocks", return_value=None):
            self.assertNotIn("interval", collect_activity(snap, self.db, self.root))
            path = _cache_path(self.db)
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            self.assertNotEqual(_cache_path(path), path)
            self.write("proc/stat", "intr 400\n")
            snap.update(timestamp=1060, monotonic_sec=70)
            snap["activity"] = collect_activity(snap, self.db, self.root)
            self.assertEqual(snap["activity"]["interval"]["irq_s"], 5)
            with WattbenchStore(self.db) as db:
                db.save_sample(snap)
                raw = db.conn.execute("SELECT extra_json FROM samples").fetchone()[0]
                self.assertEqual(json.loads(raw)["activity"], snap["activity"])
                self.assertNotIn("this-boot", raw)
                self.assertNotIn('"proc"', raw)
            for ts, mono, boot in ((1120, 90, "this-boot"), (1180, 150, "new-boot"),
                                  (1360, 330, "new-boot"), (1359, 331, "new-boot")):
                self.write("proc/sys/kernel/random/boot_id", boot)
                snap.update(timestamp=ts, monotonic_sec=mono)
                self.assertNotIn("interval", collect_activity(snap, self.db, self.root))
            path.write_text("{")
            self.assertNotIn("interval", collect_activity(snap, self.db, self.root))
            self.assertEqual(json.loads(path.read_text())["ts"], 1359)

    def test_shared_or_absent_runtime_is_safe(self):
        self.root.chmod(0o755)
        self.assertIsNone(_cache_path(self.db))
        self.assertNotIn("interval", collect_activity({}, self.db, self.root))

    def test_passive_sample_skips_expensive_probes(self):
        with patch("wattbench.collectors._run_cmd", return_value=None) as cmd:
            snap = collect_passive_snapshot(self.root)
        self.assertNotIn("lspci", [call.args[0][0] for call in cmd.call_args_list])
        self.assertNotIn("video", snap)
        self.assertNotIn("qcom_stats", snap)
        self.assertIn("display", snap)

    def test_units_cover_descendants_once_and_omit_instance_identifiers(self):
        uid = os.getuid()
        base = f"sys/fs/cgroup/user.slice/user-{uid}.slice/user@{uid}.service/"
        for path, usec in (
            ("app.slice/app-graphical.slice", 4_000_000),
            ("app.slice/app-graphical.slice/app-web-12345.scope", 1_000_000),
            ("app.slice/app-graphical.slice/app-web-56789.scope", 2_000_000),
            ("app.slice/app-test.slice", 3_000_000),
            ("app.slice/app-test.slice/private-name.service", 2_000_000),
            ("app.slice/backup@private.service", 100_000),
            ("session.slice/wayland.service", 800_000),
            ("session.slice/libpod-12345678.scope", 3_000_000),
        ):
            self.write(base + path + "/cpu.stat", f"usage_usec {usec}\n")
        totals, names = _unit_counts(self.root)
        self.assertEqual(len(totals), 5)
        before = {k: 0 for k in totals}
        self.assertEqual(_unit_leaders(before, totals, names, 10), {
            "web.scope": 30, "app-test.slice": 30, "backup.service": 1, "wayland.service": 8,
        })
        self.assertEqual(_unit_leaders({}, totals, names, 10), {})
        self.assertEqual(_unit_leaders(totals, before, names, 10), {})

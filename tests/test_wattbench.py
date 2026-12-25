"""Unit tests for wattbench collectors, doctor, benchmark diffs, and storage."""

from __future__ import annotations

import tempfile
import time
import unittest
from pathlib import Path

from wattbench.bench import _cpuidle_residency, diff_runs
from wattbench.collectors import (
    _parse_qcom_stats_text,
    collect_battery,
    collect_cpuidle,
    collect_pcie,
    compute_interrupt_deltas,
    compute_lifetime_heavy_processes,
    compute_process_deltas,
    read_interrupts,
)
from wattbench.doctor import analyze_snapshot
from wattbench.formatting import format_diff, format_doctor, format_report
from wattbench.storage import WattbenchStore


class TestCollectorsAndDoctor(unittest.TestCase):
    def test_qcom_negative_battery_power_normalized(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            bat = root / "sys/class/power_supply/qcom-battmgr-bat"
            bat.mkdir(parents=True)
            (bat / "type").write_text("Battery\n")
            (bat / "status").write_text("Discharging\n")
            (bat / "capacity").write_text("60\n")
            (bat / "power_now").write_text("-5500000\n")
            (bat / "voltage_now").write_text("11750000\n")
            (bat / "energy_now").write_text("33000000\n")
            (bat / "energy_full").write_text("55000000\n")
            (bat / "energy_full_design").write_text("52330000\n")

            res = collect_battery(root)
            self.assertTrue(res["present"])
            self.assertEqual(res["discharge_w"], 5.5)
            self.assertEqual(res["net_power_w"], -5.5)
            self.assertEqual(res["est_hours_full"], 10.0)
            self.assertEqual(res["est_hours_remaining"], 6.0)

    def test_qcom_stats_parser(self) -> None:
        sample = """
AOSD
  Count                : 42
  Last Entered At      : 1000
  Accumulated Duration : 987654321

CXSD
  Count                : 15
  Accumulated Duration : 123456789
"""
        parsed = _parse_qcom_stats_text(sample)
        self.assertEqual(parsed["aosd"]["count"], 42)
        self.assertEqual(parsed["aosd"]["accumulated_duration"], 987654321)
        self.assertEqual(parsed["cxsd"]["count"], 15)

    def test_cpuidle_and_residency(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for cpu in ("cpu0", "cpu1"):
                s0 = root / f"sys/devices/system/cpu/{cpu}/cpuidle/state0"
                s1 = root / f"sys/devices/system/cpu/{cpu}/cpuidle/state1"
                s0.mkdir(parents=True)
                s1.mkdir(parents=True)
                (s0 / "name").write_text("WFI\n")
                (s0 / "desc").write_text("ARM WFI\n")
                (s0 / "time").write_text("1000000\n")
                (s0 / "usage").write_text("100\n")
                (s1 / "name").write_text("cpu-sleep-0\n")
                (s1 / "desc").write_text("ret\n")
                (s1 / "time").write_text("8000000\n")
                (s1 / "usage").write_text("200\n")

            # Offline CPU (like cpu7/cpu11 on 10-core X1P) must be skipped
            off = root / "sys/devices/system/cpu/cpu7/cpuidle/state0"
            off.mkdir(parents=True)
            (root / "sys/devices/system/cpu/cpu7/online").write_text("0\n")
            (off / "name").write_text("WFI\n")
            (off / "desc").write_text("ARM WFI\n")
            (off / "time").write_text("0\n")
            (off / "usage").write_text("0\n")

            before = collect_cpuidle(root)
            self.assertEqual(before["cpu_count"], 2)

            after = {
                "cpu_count": 2,
                "states": [
                    {"name": "WFI", "desc": "ARM WFI", "time_us": 4_000_000, "usage": 300},
                    {"name": "cpu-sleep-0", "desc": "ret", "time_us": 30_000_000, "usage": 600},
                ],
            }
            res = _cpuidle_residency(before, after, elapsed_sec=10.0)
            # 2 CPUs * 10s = 20_000_000 us total; WFI delta = 2M (10%), sleep delta = 14M (70%), active = 20%
            by_name = {r["name"]: r["residency_pct"] for r in res}
            self.assertEqual(by_name["WFI"], 10.0)
            self.assertEqual(by_name["cpu-sleep-0"], 70.0)
            self.assertEqual(by_name["ACTIVE (C0)"], 20.0)

    def test_pcie_aspm_and_doctor_findings(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            aspm = root / "sys/module/pcie_aspm/parameters"
            aspm.mkdir(parents=True)
            (aspm / "policy").write_text("[default] performance powersave powersupersave\n")
            dev = root / "sys/bus/pci/devices/0004:01:00.0/power"
            dev.mkdir(parents=True)
            (dev / "control").write_text("on\n")
            (dev / "runtime_status").write_text("active\n")

            pcie = collect_pcie(root)
            self.assertEqual(pcie["aspm_policy"], "default")
            self.assertEqual(len(pcie["devices"]), 1)

            snap = {
                "system": {"model": "SL7", "kernel": "7.3.6", "arch": "aarch64", "os_pretty": "Omarchy", "is_qualcomm_x1e": True, "power_profile": "power-saver"},
                "battery": {"present": True, "status": "Discharging", "capacity_pct": 60, "discharge_w": 5.5, "energy_full_wh": 55.0, "est_hours_full": 10.0},
                "display": {"primary_refresh_hz": 120.0, "backlight_pct": 40.0, "monitors": [{"vrr": False}]},
                "pcie": pcie,
                "wifi": [{"interface": "wlP4p1s0", "operstate": "up", "power_save": False}],
                "usb_pm": {"total_devices": 6, "forced_on": []},
                "cpuidle": {"states": [{"name": "WFI", "desc": "ARM WFI"}, {"name": "cpu-sleep-0", "desc": "ret"}]},
                "qcom_stats": {"accessible": False},
                "gpu_devfreq": [{"name": "3d00000.gpu", "cur_mhz": 300.0, "runtime_active_ms": 1000, "runtime_suspended_ms": 9000}],
                "video": {"hw_decoders": ["/dev/video0 (Iris Decoder)"]},
                "thermals": {"max_fan_rpm": 0, "temps_c": {}},
            }
            lifetime = [{"pid": 1251, "comm": "v4l2-relayd", "avg_cpu_pct": 11.1, "uptime_hours": 26.8}]
            doc = analyze_snapshot(snap, lifetime_procs=lifetime)
            areas = {f["area"]: f["severity"] for f in doc["findings"]}
            self.assertEqual(areas["display"], "WARN")
            self.assertEqual(areas["wifi"], "WARN")
            self.assertEqual(areas["pcie-aspm"], "WARN")
            self.assertEqual(areas["pcie-pm"], "WARN")
            self.assertEqual(areas["daemon-leak"], "WARN")
            md = format_doctor(doc, markdown=True)
            self.assertIn("v4l2-relayd", md)

    def test_proc_and_irq_deltas(self) -> None:
        before = {10: ("v4l2-relayd", 100, 50), 20: ("idle", 10, 50)}
        after = {10: ("v4l2-relayd", 150, 50), 20: ("idle", 10, 50)}
        deltas = compute_process_deltas(before, after, elapsed_sec=10.0, clk_tck=100)
        self.assertEqual(deltas[0]["comm"], "v4l2-relayd")
        self.assertEqual(deltas[0]["cpu_pct"], 5.0)

        heavy = compute_lifetime_heavy_processes(uptime_sec=10000.0, procs={10: ("v4l2-relayd", 100000, 0)}, clk_tck=100)
        self.assertEqual(heavy[0]["avg_cpu_pct"], 10.0)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "proc").mkdir()
            (root / "proc/interrupts").write_text("           CPU0       CPU1\n 10:        100        200   GICv3  arch_timer\n")
            i1 = read_interrupts(root)
            (root / "proc/interrupts").write_text("           CPU0       CPU1\n 10:        250        350   GICv3  arch_timer\n")
            i2 = read_interrupts(root)
            d = compute_interrupt_deltas(i1, i2, elapsed_sec=10.0)
            self.assertEqual(d["total_per_sec"], 30.0)


class TestStorageAndDiff(unittest.TestCase):
    def test_store_runs_diff_and_sleep_sessions(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "test.db"
            with WattbenchStore(db) as store:
                run_a = {
                    "created_at": 1000.0,
                    "label": "baseline-120hz",
                    "scenario": "idle",
                    "notes": "stock",
                    "environment": {
                        "model": "SL7", "kernel": "7.3.6", "os_version": "4.6.1",
                        "power_profile": "power-saver", "brightness_pct": 40.0,
                        "refresh_hz": 120.0, "wifi_power_save": False,
                        "aspm_policy": "default", "pcie_forced_on_count": 2, "max_fan_rpm": 0,
                    },
                    "summary": {
                        "duration_sec": 60.0, "samples_count": 30, "median_w": 5.5,
                        "mean_w": 5.6, "p10_w": 5.1, "p90_w": 6.0, "energy_full_wh": 55.0,
                        "est_hours_full": 10.0, "irq_per_sec": 800.0, "gpu_suspended_pct": 70.0,
                    },
                    "cpuidle_residency": [{"name": "ACTIVE (C0)", "residency_pct": 12.0}, {"name": "cpu-sleep-0", "residency_pct": 80.0}],
                    "top_procs": [{"comm": "v4l2-relayd", "cpu_pct": 11.0}],
                }
                run_b = {
                    "created_at": 2000.0,
                    "label": "60hz-no-relayd",
                    "scenario": "idle",
                    "notes": "60hz + stopped relayd",
                    "environment": {
                        "model": "SL7", "kernel": "7.3.6", "os_version": "4.6.1",
                        "power_profile": "power-saver", "brightness_pct": 40.0,
                        "refresh_hz": 60.0, "wifi_power_save": True,
                        "aspm_policy": "powersave", "pcie_forced_on_count": 0, "max_fan_rpm": 0,
                    },
                    "summary": {
                        "duration_sec": 60.0, "samples_count": 30, "median_w": 3.5,
                        "mean_w": 3.6, "p10_w": 3.2, "p90_w": 3.9, "energy_full_wh": 55.0,
                        "est_hours_full": 15.71, "irq_per_sec": 300.0, "gpu_suspended_pct": 92.0,
                    },
                    "cpuidle_residency": [{"name": "ACTIVE (C0)", "residency_pct": 3.0}, {"name": "cpu-sleep-0", "residency_pct": 94.0}],
                    "top_procs": [{"comm": "Hyprland", "cpu_pct": 1.2}],
                }
                id_a = store.save_run(run_a)
                id_b = store.save_run(run_b)

                loaded_a = store.get_run(str(id_a))
                loaded_b = store.get_run("60hz-no-relayd")
                self.assertIsNotNone(loaded_a)
                self.assertIsNotNone(loaded_b)

                d = diff_runs(loaded_a, loaded_b)
                self.assertEqual(d["metrics"]["median_w"]["delta"], -2.0)
                self.assertEqual(d["metrics"]["est_hours_full"]["delta"], 5.71)
                md = format_diff(d, markdown=True)
                self.assertIn("-2.00 W", md)
                self.assertIn("+5.7 h", md)

                # Test sleep session tracking
                now = time.time()
                store.record_sleep_pre({
                    "timestamp": now - 3600.0,
                    "system": {"kernel": "7.3.6", "mem_sleep": "deep"},
                    "battery": {"capacity_pct": 80, "energy_now_wh": 44.0},
                    "qcom_stats": {"accessible": True, "stats": {"soc": {"aosd": {"count": 10}}}},
                })
                sleep_res = store.record_sleep_post({
                    "timestamp": now,
                    "system": {"kernel": "7.3.6", "mem_sleep": "deep"},
                    "battery": {"capacity_pct": 79, "energy_now_wh": 43.7},
                    "qcom_stats": {"accessible": True, "stats": {"soc": {"aosd": {"count": 11}}}},
                })
                self.assertIsNotNone(sleep_res)
                self.assertEqual(sleep_res["avg_sleep_w"], 0.3)
                self.assertFalse(sleep_res["suspicious_short_wake"])

                rep = store.query_report(days=30)
                txt = format_report(rep, markdown=False)
                self.assertIn("0.300 W", txt)

    def test_report_splits_and_filters_by_power_profile(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "test.db"
            now = time.time()
            with WattbenchStore(db) as store:
                for i, w in enumerate((4.4, 4.5, 4.6)):
                    store.save_sample({
                        "timestamp": now - 600 + i * 60,
                        "system": {"kernel": "7.3.8-26-omarchy", "power_profile": "power-saver"},
                        "battery": {"status": "Discharging", "capacity_pct": 80, "discharge_w": w, "net_power_w": -w, "energy_now_wh": 44.0, "energy_full_wh": 55.69},
                        "display": {"backlight_pct": 55.0, "primary_refresh_hz": 60.0},
                        "thermals": {"max_fan_rpm": 0, "temps_c": {"cpu": 38.0}},
                    })
                for i, w in enumerate((20.0, 22.0, 45.0)):
                    store.save_sample({
                        "timestamp": now - 300 + i * 60,
                        "system": {"kernel": "7.3.8-26-omarchy", "power_profile": "performance"},
                        "battery": {"status": "Discharging", "capacity_pct": 50, "discharge_w": w, "net_power_w": -w, "energy_now_wh": 28.0, "energy_full_wh": 55.69},
                        "display": {"backlight_pct": 55.0, "primary_refresh_hz": 120.0},
                        "thermals": {"max_fan_rpm": 5000, "temps_c": {"cpu": 92.0}},
                    })

                rep = store.query_report(days=7)
                groups = {(g["kernel"], g["power_profile"]): g["samples"] for g in rep["awake_by_kernel_profile"]}
                self.assertEqual(len(groups[("7.3.8-26-omarchy", "power-saver")]), 3)
                self.assertEqual(len(groups[("7.3.8-26-omarchy", "performance")]), 3)

                txt = format_report(rep, markdown=False)
                self.assertIn("power-saver", txt)
                self.assertIn("performance", txt)
                self.assertIn("4.50W", txt)
                self.assertIn("22.00W", txt)

                md = format_report(rep, markdown=True)
                self.assertIn("| `7.3.8-26-omarchy` | `power-saver` | unknown | unknown | 3 | 4.50 W |", md)
                self.assertIn("| `7.3.8-26-omarchy` | `performance` | unknown | unknown | 3 | 22.00 W |", md)

                filtered = store.query_report(days=7, power_profile="power-saver")
                self.assertEqual(len(filtered["awake_by_kernel_profile"]), 1)
                self.assertEqual(filtered["awake_by_kernel_profile"][0]["power_profile"], "power-saver")
                self.assertIn("profile=power-saver", format_report(filtered, markdown=False))

    def test_unfinished_sleep_hard_reset_detection_and_archival(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "test.db"
            now = time.time()
            pre_ts = now - 7200.0
            boot_ts = now - 3600.0
            with WattbenchStore(db) as store:
                # 1. Sleep started before boot_ts and never completed (mid-sleep hard reset)
                store.record_sleep_pre(
                    {
                        "timestamp": pre_ts,
                        "system": {"kernel": "7.3.8-26-omarchy", "mem_sleep": "deep"},
                        "battery": {"capacity_pct": 77, "energy_now_wh": 43.44},
                    },
                    boot_time=boot_ts,
                )

                # Normal in-progress sleep (boot_time before pre_ts) must NOT be flagged
                rep_normal = store.query_report(days=7, boot_time=pre_ts - 600.0)
                self.assertIsNone(rep_normal["unfinished_sleep"])

                # With boot_ts after pre_ts, report flags unfinished_sleep in plain & Markdown
                rep_reset = store.query_report(days=7, boot_time=boot_ts)
                self.assertIsNotNone(rep_reset["unfinished_sleep"])
                self.assertEqual(rep_reset["unfinished_sleep"]["capacity_pct"], 77)
                self.assertAlmostEqual(rep_reset["unfinished_sleep"]["elapsed_to_boot_sec"], 3600.0, places=0)
                txt = format_report(rep_reset, markdown=False)
                md = format_report(rep_reset, markdown=True)
                self.assertIn("likely mid-sleep hard reset", txt)
                self.assertIn("43.44 Wh", txt)
                self.assertIn("**WARNING:** Unfinished sleep", md)

                # 2. Next sleep-pre must archive the pre-boot orphan instead of silently overwriting it
                store.record_sleep_pre(
                    {
                        "timestamp": now - 300.0,
                        "system": {"kernel": "7.3.8-26-omarchy", "mem_sleep": "deep"},
                        "battery": {"capacity_pct": 90, "energy_now_wh": 50.0},
                    },
                    boot_time=boot_ts,
                )

                rep_after = store.query_report(days=7, boot_time=boot_ts)
                # New sleep_state is from this boot, so no longer flagged as unfinished
                self.assertIsNone(rep_after["unfinished_sleep"])
                # Previous hard-reset sleep is preserved in sleep_sessions
                self.assertEqual(len(rep_after["sleep_sessions"]), 1)
                archived = rep_after["sleep_sessions"][0]
                self.assertEqual(archived["mem_sleep"], "deep (hard-reset)")
                self.assertEqual(archived["cap_pre"], 77)
                self.assertIsNone(archived["cap_post"])
                txt_after = format_report(rep_after, markdown=False)
                self.assertIn("hard resets: 1", txt_after)
                self.assertIn("[HARD RESET!]", txt_after)


if __name__ == "__main__":
    unittest.main()

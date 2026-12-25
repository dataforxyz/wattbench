"""Power-leak diagnostic analyzer (`wattbench doctor`)."""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

from .collectors import (
    busy_writer,
    collect_snapshot,
    compute_interrupt_deltas,
    compute_lifetime_heavy_processes,
    compute_process_deltas,
    read_interrupts,
    read_proc_cpu_ticks,
    read_proc_write_bytes,
)


def analyze_snapshot(
    snap: dict[str, Any],
    live_procs: list[dict[str, Any]] | None = None,
    lifetime_procs: list[dict[str, Any]] | None = None,
    irq_delta: dict[str, Any] | None = None,
    live_writers: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Turn a hardware snapshot + optional activity deltas into prioritized findings."""
    findings: list[dict[str, str]] = []

    def add(severity: str, area: str, summary: str, suggestion: str) -> None:
        findings.append(
            {
                "severity": severity,
                "area": area,
                "summary": summary,
                "suggestion": suggestion,
            }
        )

    sys_info = snap.get("system", {})
    bat = snap.get("battery", {})
    display = snap.get("display", {})
    pcie = snap.get("pcie", {})
    wifi = snap.get("wifi", [])
    usb_pm = snap.get("usb_pm", {})
    cpuidle = snap.get("cpuidle", {})
    qcom_stats = snap.get("qcom_stats", {})
    gpu_list = snap.get("gpu_devfreq", [])
    video = snap.get("video", {})

    # 1. Power profile
    profile = sys_info.get("power_profile")
    if bat.get("status") == "Discharging" and profile and profile != "power-saver":
        add(
            "WARN",
            "power-profile",
            f"On battery with power profile '{profile}' instead of 'power-saver'",
            "Switch to `powerprofilesctl set power-saver` (or configure Omarchy battery profile).",
        )
    elif profile:
        add("OK", "power-profile", f"Active profile: {profile}", "")

    # 2. Display refresh rate & VRR
    hz = display.get("primary_refresh_hz")
    monitors = display.get("monitors", [])
    vrr = monitors[0].get("vrr") if monitors else None
    if display.get("screen_state") == "off":
        add("OK", "display", "All displays are off", "")
    elif hz and hz >= 90 and not vrr:
        add(
            "WARN",
            "display",
            f"Panel running at {hz:.0f} Hz with VRR disabled (backlight {display.get('backlight_pct')}%)",
            "Test 60 Hz on battery (`omarchy-power-refresh power-saver` or `hyprctl eval 'hl.monitor(...)'`) and compare with `wattbench diff`.",
        )
    elif hz:
        add(
            "OK",
            "display",
            f"Panel at {hz:.0f} Hz (VRR={'on' if vrr else 'off'}, backlight {display.get('backlight_pct')}%)",
            "",
        )

    # 3. Wi-Fi power save
    for w in wifi:
        if w.get("operstate") == "up" and w.get("power_save") is False:
            add(
                "WARN",
                "wifi",
                f"Wi-Fi {w['interface']} power_save is OFF",
                f"Test `sudo iw dev {w['interface']} set power_save on` (A/B test stability & latency).",
            )
        elif w.get("operstate") == "up" and w.get("power_save") is True:
            add("OK", "wifi", f"Wi-Fi {w['interface']} power_save is ON", "")

    # 4. PCIe ASPM & runtime PM
    aspm = pcie.get("aspm_policy")
    endpoints_with_link = [d for d in pcie.get("devices", []) if d.get("l1_aspm") is not None]
    all_l1_enabled = bool(endpoints_with_link) and all(d.get("l1_aspm") == 1 for d in endpoints_with_link)
    if aspm and aspm not in ("powersave", "powersupersave"):
        if all_l1_enabled:
            add(
                "OK",
                "pcie-aspm",
                f"PCIe ASPM policy '{aspm}' (all {len(endpoints_with_link)} endpoint(s) already have L1 ASPM active)",
                "",
            )
        else:
            add(
                "WARN",
                "pcie-aspm",
                f"PCIe ASPM policy is '{aspm}' (not powersave/powersupersave)",
                "Benchmark `powersave` / `powersupersave` via sysfs or kernel cmdline `pcie_aspm.policy=powersupersave`.",
            )
    elif aspm:
        add("OK", "pcie-aspm", f"PCIe ASPM policy: {aspm}", "")

    pci_on = [d for d in pcie.get("devices", []) if d.get("control") == "on"]
    if pci_on:
        names = ", ".join(f"{d['slot']} ({d.get('driver') or 'unknown'})" for d in pci_on[:4])
        add(
            "WARN",
            "pcie-pm",
            f"{len(pci_on)} PCIe device(s) have runtime PM forced 'on': {names}",
            "Test setting `/sys/bus/pci/devices/<slot>/power/control` to `auto` one device at a time.",
        )
    elif pcie.get("devices"):
        add("OK", "pcie-pm", "All PCIe devices have runtime PM set to 'auto'", "")

    # 5. USB autosuspend
    usb_forced = usb_pm.get("forced_on", [])
    if usb_forced:
        names = ", ".join(u["product"] for u in usb_forced[:4])
        add(
            "INFO",
            "usb-pm",
            f"{len(usb_forced)} USB device(s) not set to autosuspend: {names}",
            "Check `/etc/udev/rules.d/` autosuspend rules if unused USB peripherals draw idle power.",
        )

    # 6. CPU idle states (especially Qualcomm X1E)
    states = cpuidle.get("states", [])
    state_names = [s["name"] for s in states]
    if sys_info.get("is_qualcomm_x1e") and len(states) <= 2:
        desc_str = ", ".join(f"{s['name']}({s['desc']})" for s in states)
        add(
            "INFO",
            "cpuidle",
            f"Only {len(states)} CPU idle states exposed: {desc_str}",
            "Deeper power-collapse states depend on upstream kernel/DTB; track changes across kernel updates.",
        )
    elif states:
        add("OK", "cpuidle", f"{len(states)} CPU idle states available ({', '.join(state_names)})", "")

    # 7. Qualcomm RPMh / AOP sleep stats
    if sys_info.get("is_qualcomm_x1e") and not qcom_stats.get("accessible"):
        add(
            "INFO",
            "qcom-stats",
            "Qualcomm RPMh sleep stats (AOSD/CXSD/DDR) unreadable without root",
            "Run `sudo wattbench doctor` or install the root sleep hook to verify AOSD/CXSD residency.",
        )
    elif qcom_stats.get("accessible"):
        add("OK", "qcom-stats", "Qualcomm RPMh sleep stats accessible", "")

    # 8. GPU runtime PM
    for gpu in gpu_list:
        act = gpu.get("runtime_active_ms") or 0
        susp = gpu.get("runtime_suspended_ms") or 0
        total = act + susp
        if total > 0:
            susp_pct = (susp / total) * 100.0
            if susp_pct < 20.0:
                add(
                    "WARN",
                    "gpu",
                    f"{gpu['name']} only runtime-suspended {susp_pct:.1f}% of uptime (cur {gpu.get('cur_mhz')} MHz)",
                    "Check compositor animations/blur or apps continuously submitting frames.",
                )
            else:
                add(
                    "OK",
                    "gpu",
                    f"{gpu['name']} runtime-suspended {susp_pct:.1f}% of uptime (cur {gpu.get('cur_mhz')} MHz)",
                    "",
                )

    # 9. Hardware video decoder visibility
    if video.get("hw_decoders"):
        add(
            "OK",
            "video",
            f"Hardware video decoder present: {', '.join(video['hw_decoders'])}",
            "Verify browser/mpv actually uses hardware decode during video benchmarks.",
        )

    # 10. Separate an old CPU spike from an active drain.
    if lifetime_procs:
        for p in lifetime_procs:
            live = p.get("live_cpu_pct")
            if p["avg_cpu_pct"] >= 5.0 and (live is None or live >= 5.0):
                add(
                    "WARN",
                    "daemon-leak",
                    f"Long-running `{p['comm']}` (PID {p['pid']}) averaged {p['avg_cpu_pct']:.1f}% CPU over {p['uptime_hours']:.1f}h",
                    "Check for sustained background activity during an idle window.",
                )

    # A short sample alone cannot distinguish a retry loop from a busy backup.
    for p in live_writers or []:
        if busy_writer(p["cpu_pct"], p["write_bytes_per_sec"]):
            add(
                "INFO",
                "process-io",
                f"`{p['comm']}` (PID {p['pid']}) used {p['cpu_pct']:.1f}% CPU and "
                f"wrote {p['write_bytes_per_sec'] / 1e6:.1f} MB/s during the sample",
                "Recheck with `wattbench doctor --window 30`. If unexpected, look for repeated errors or retries.",
            )

    # 11. Watt budget table based on actual full battery capacity
    full_wh = bat.get("energy_full_wh")
    limit = bat.get("charge_limit_pct")
    budget = [
        {"target_hours": h, "max_avg_watts": round(full_wh / h, 2)}
        for h in (8, 10, 12, 15, 20) if full_wh and full_wh > 0
    ]
    if budget and limit and 0 < limit < 100:
        available = full_wh * limit / 100
        add("INFO", "charge-limit",
            f"{limit}% charge limit gives {available:.2f} Wh and a 20-hour budget of {available / 20:.2f} W before reserve.",
            "")

    severity_order = {"WARN": 0, "INFO": 1, "OK": 2}
    findings.sort(key=lambda f: severity_order.get(f["severity"], 9))

    return {
        "snapshot": snap,
        "findings": findings,
        "live_procs": live_procs or [],
        "live_writers": live_writers or [],
        "lifetime_procs": lifetime_procs or [],
        "irq_delta": irq_delta or {},
        "watt_budget": budget,
    }


def run_doctor(
    sample_window_sec: float = 2.0,
    root: Path = Path("/"),
    battery_name: str | None = None,
) -> dict[str, Any]:
    """Collect a snapshot plus a short CPU, write and IRQ sample."""
    # Bracket the I/O reads with process identities so PID reuse cannot
    # attach a new process's write counter to an old one.
    t0 = time.monotonic()
    _, procs_before = read_proc_cpu_ticks(root)
    writes_before = read_proc_write_bytes(procs_before, root)
    irqs_before = read_interrupts(root)

    if sample_window_sec > 0:
        time.sleep(sample_window_sec)

    irqs_after = read_interrupts(root)
    writes_after = read_proc_write_bytes(writes_before, root)
    elapsed = time.monotonic() - t0 if sample_window_sec > 0 else 0.0
    up_after, procs_after = read_proc_cpu_ticks(root)

    snap = collect_snapshot(root=root, battery_name=battery_name)
    # Match PID and start time before ranking. A writer can consume no CPU
    # ticks in this window, and a lifetime leader may be idle now.
    activity = compute_process_deltas(procs_before, procs_after, elapsed, limit=None, include_idle=True)
    cpu = {p["pid"]: p["cpu_pct"] for p in activity}
    writers = []
    for p in activity:
        pid = p["pid"]
        if pid in writes_before and pid in writes_after:
            delta = writes_after[pid] - writes_before[pid]
            if delta > 0:
                writers.append({**p, "write_bytes_per_sec": round(delta / elapsed)})
    writers.sort(key=lambda p: p["write_bytes_per_sec"], reverse=True)
    lifetime_procs = compute_lifetime_heavy_processes(up_after, procs_after, limit=8)
    for p in lifetime_procs:
        p["live_cpu_pct"] = cpu.get(p["pid"])
    irq_delta = compute_interrupt_deltas(irqs_before, irqs_after, elapsed, limit=8)

    return analyze_snapshot(
        snap,
        live_procs=[p for p in activity if p["cpu_sec"] > 0][:8],
        live_writers=writers[:8],
        lifetime_procs=lifetime_procs,
        irq_delta=irq_delta,
    )

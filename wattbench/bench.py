"""Repeatable timed power benchmark runner and A/B diff engine."""

from __future__ import annotations

import statistics
import time
from pathlib import Path
from typing import Any, Callable

from .collectors import (
    collect_battery,
    collect_snapshot,
    compute_interrupt_deltas,
    compute_process_deltas,
    read_interrupts,
    read_proc_cpu_ticks,
)
from .storage import _diff_qcom_stats


def _percentile(sorted_vals: list[float], pct: float) -> float:
    if not sorted_vals:
        return 0.0
    if len(sorted_vals) == 1:
        return sorted_vals[0]
    idx = (pct / 100.0) * (len(sorted_vals) - 1)
    lo = int(idx)
    hi = min(lo + 1, len(sorted_vals) - 1)
    frac = idx - lo
    return sorted_vals[lo] * (1.0 - frac) + sorted_vals[hi] * frac


def _cpuidle_residency(
    before: dict[str, Any],
    after: dict[str, Any],
    elapsed_sec: float,
) -> list[dict[str, Any]]:
    cpu_count = after.get("cpu_count") or before.get("cpu_count") or 1
    total_cpu_us = elapsed_sec * 1_000_000.0 * cpu_count
    if total_cpu_us <= 0:
        return []

    b_map = {s["name"]: s for s in before.get("states", [])}
    out: list[dict[str, Any]] = []
    idle_pct_sum = 0.0
    for s in after.get("states", []):
        prev = b_map.get(s["name"], {"time_us": s["time_us"], "usage": s["usage"]})
        dt = max(0, s["time_us"] - prev["time_us"])
        du = max(0, s["usage"] - prev["usage"])
        pct = min(100.0, (dt / total_cpu_us) * 100.0)
        idle_pct_sum += pct
        out.append(
            {
                "name": s["name"],
                "desc": s.get("desc", ""),
                "residency_pct": round(pct, 2),
                "entries_per_sec": round(du / elapsed_sec, 1),
            }
        )
    active_pct = max(0.0, 100.0 - idle_pct_sum)
    out.insert(
        0,
        {
            "name": "ACTIVE (C0)",
            "desc": "executing",
            "residency_pct": round(active_pct, 2),
            "entries_per_sec": None,
        },
    )
    return out


def _gpu_suspend_delta(
    before: list[dict[str, Any]],
    after: list[dict[str, Any]],
) -> tuple[float | None, list[dict[str, Any]]]:
    b_map = {g["name"]: g for g in before}
    details: list[dict[str, Any]] = []
    primary_susp_pct: float | None = None

    for g in after:
        prev = b_map.get(g["name"])
        if not prev:
            continue
        da = (g.get("runtime_active_ms") or 0) - (prev.get("runtime_active_ms") or 0)
        ds = (g.get("runtime_suspended_ms") or 0) - (prev.get("runtime_suspended_ms") or 0)
        tot = da + ds
        susp_pct = round((ds / tot) * 100.0, 1) if tot > 0 else None
        if primary_susp_pct is None and susp_pct is not None:
            primary_susp_pct = susp_pct
        details.append(
            {
                "name": g["name"],
                "active_ms": da,
                "suspended_ms": ds,
                "suspended_pct": susp_pct,
                "end_cur_mhz": g.get("cur_mhz"),
            }
        )
    return primary_susp_pct, details


def run_benchmark(
    label: str,
    scenario: str = "idle",
    duration_sec: float = 60.0,
    interval_sec: float = 2.0,
    notes: str = "",
    allow_ac: bool = False,
    root: Path = Path("/"),
    battery_name: str | None = None,
    progress_cb: Callable[[int, int, float | None], None] | None = None,
) -> dict[str, Any]:
    """Run a controlled timed power benchmark and capture full root-cause telemetry."""
    start_snap = collect_snapshot(root=root, battery_name=battery_name)
    bat0 = start_snap.get("battery", {})
    if not bat0.get("present"):
        raise RuntimeError("No battery detected in /sys/class/power_supply.")
    if bat0.get("status") != "Discharging" and not allow_ac:
        raise RuntimeError(
            f"Battery status is '{bat0.get('status')}'. Unplug AC for accurate watt measurement "
            "(or pass --allow-ac to test anyway)."
        )

    _, procs_before = read_proc_cpu_ticks(root)
    irqs_before = read_interrupts(root)

    started_at = time.time()
    t_start = time.monotonic()
    samples: list[dict[str, Any]] = []
    total_steps = max(1, int(round(duration_sec / interval_sec)))

    for step in range(total_steps):
        if step > 0:
            target = t_start + step * interval_sec
            sleep_for = target - time.monotonic()
            if sleep_for > 0:
                time.sleep(sleep_for)
        b = collect_battery(root=root, battery_name=battery_name)
        w = b.get("discharge_w")
        samples.append(
            {
                "t": round(time.monotonic() - t_start, 2),
                "discharge_w": w,
                "net_power_w": b.get("net_power_w"),
                "energy_now_wh": b.get("energy_now_wh"),
                "capacity_pct": b.get("capacity_pct"),
                "status": b.get("status"),
            }
        )
        if progress_cb:
            progress_cb(step + 1, total_steps, w)

    # Wait out the remainder of the last interval if we sampled at t=0
    rem = (t_start + duration_sec) - time.monotonic()
    if rem > 0.05 and duration_sec >= interval_sec:
        time.sleep(rem)

    elapsed = time.monotonic() - t_start
    finished_at = time.time()
    end_snap = collect_snapshot(root=root, battery_name=battery_name)
    _, procs_after = read_proc_cpu_ticks(root)
    irqs_after = read_interrupts(root)

    watts = sorted(
        s["discharge_w"]
        for s in samples
        if s.get("discharge_w") is not None and s["discharge_w"] > 0.0
    )

    median_w = round(statistics.median(watts), 3) if watts else None
    mean_w = round(statistics.fmean(watts), 3) if watts else None
    p10_w = round(_percentile(watts, 10), 3) if watts else None
    p90_w = round(_percentile(watts, 90), 3) if watts else None

    # Also compute coulomb-counter energy delta average (good sanity check on long runs)
    e0 = start_snap["battery"].get("energy_now_wh")
    e1 = end_snap["battery"].get("energy_now_wh")
    energy_delta_w = None
    if e0 is not None and e1 is not None and elapsed >= 30.0 and e0 >= e1:
        energy_delta_w = round((e0 - e1) / (elapsed / 3600.0), 3)

    full_wh = end_snap["battery"].get("energy_full_wh") or start_snap["battery"].get("energy_full_wh")
    est_hours = (
        round(full_wh / median_w, 2)
        if full_wh and median_w and median_w > 0.05
        else None
    )

    cpuidle_res = _cpuidle_residency(start_snap["cpuidle"], end_snap["cpuidle"], elapsed)
    gpu_susp_pct, gpu_details = _gpu_suspend_delta(
        start_snap["gpu_devfreq"], end_snap["gpu_devfreq"]
    )
    top_procs = compute_process_deltas(procs_before, procs_after, elapsed, limit=10)
    irq_delta = compute_interrupt_deltas(irqs_before, irqs_after, elapsed, limit=10)
    qcom_delta = _diff_qcom_stats(start_snap["qcom_stats"], end_snap["qcom_stats"])

    wifi_list = end_snap.get("wifi", [])
    wifi_ps = wifi_list[0].get("power_save") if wifi_list else None
    pci_on = [d["slot"] for d in end_snap.get("pcie", {}).get("devices", []) if d.get("control") == "on"]

    return {
        "started_at": started_at,
        "created_at": finished_at,
        "label": label,
        "scenario": scenario,
        "notes": notes,
        "environment": {
            "hostname": end_snap["system"].get("hostname"),
            "model": end_snap["system"].get("model"),
            "kernel": end_snap["system"].get("kernel"),
            "arch": end_snap["system"].get("arch"),
            "os_pretty": end_snap["system"].get("os_pretty"),
            "os_version": end_snap["system"].get("os_version"),
            "power_profile": end_snap["system"].get("power_profile"),
            "screen_state": end_snap["display"].get("screen_state", "unknown"),
            "lid_state": end_snap["display"].get("lid_state", "unknown"),
            "brightness_pct": end_snap["display"].get("backlight_pct"),
            "refresh_hz": end_snap["display"].get("primary_refresh_hz"),
            "wifi_power_save": wifi_ps,
            "aspm_policy": end_snap["pcie"].get("aspm_policy"),
            "pcie_forced_on_count": len(pci_on),
            "pcie_forced_on": pci_on,
            "max_fan_rpm": end_snap["thermals"].get("max_fan_rpm"),
        },
        "summary": {
            "duration_sec": round(elapsed, 2),
            "samples_count": len(samples),
            "median_w": median_w,
            "mean_w": mean_w,
            "p10_w": p10_w,
            "p90_w": p90_w,
            "energy_delta_w": energy_delta_w,
            "energy_full_wh": full_wh,
            "est_hours_full": est_hours,
            "irq_per_sec": irq_delta.get("total_per_sec"),
            "gpu_suspended_pct": gpu_susp_pct,
        },
        "cpuidle_residency": cpuidle_res,
        "gpu_delta": gpu_details,
        "qcom_delta": qcom_delta,
        "top_procs": top_procs,
        "irq_delta": irq_delta,
        "samples": samples,
    }


def diff_runs(run_a: dict[str, Any], run_b: dict[str, Any]) -> dict[str, Any]:
    """Compute a structured A/B comparison between baseline run_a and candidate run_b."""
    sa = run_a["summary"]
    sb = run_b["summary"]
    ea = run_a["environment"]
    eb = run_b["environment"]

    def delta(va: float | None, vb: float | None) -> float | None:
        if va is None or vb is None:
            return None
        return round(vb - va, 3)

    dw = delta(sa.get("median_w"), sb.get("median_w"))
    pct_w = (
        round((dw / sa["median_w"]) * 100.0, 1)
        if dw is not None and sa.get("median_w")
        else None
    )
    dh = delta(sa.get("est_hours_full"), sb.get("est_hours_full"))

    # Environment changes
    env_keys = [
        "kernel",
        "power_profile",
        "screen_state",
        "lid_state",
        "refresh_hz",
        "brightness_pct",
        "wifi_power_save",
        "aspm_policy",
        "pcie_forced_on_count",
        "max_fan_rpm",
    ]
    env_changes = [
        {"field": k, "before": ea.get(k), "after": eb.get(k)}
        for k in env_keys
        if ea.get(k) != eb.get(k)
    ]

    # CPU idle residency comparison
    ia_map = {s["name"]: s["residency_pct"] for s in run_a.get("cpuidle_residency", [])}
    ib_map = {s["name"]: s["residency_pct"] for s in run_b.get("cpuidle_residency", [])}
    idle_names = list(dict.fromkeys([*ia_map.keys(), *ib_map.keys()]))
    cpuidle_diff = [
        {
            "state": name,
            "before_pct": ia_map.get(name),
            "after_pct": ib_map.get(name),
            "delta_pct": delta(ia_map.get(name), ib_map.get(name)),
        }
        for name in idle_names
    ]

    # Process CPU delta comparison (aggregated by comm)
    def agg_procs(procs: list[dict[str, Any]]) -> dict[str, float]:
        agg: dict[str, float] = {}
        for p in procs:
            agg[p["comm"]] = round(agg.get(p["comm"], 0.0) + p["cpu_pct"], 2)
        return agg

    pa = agg_procs(run_a.get("top_procs", []))
    pb = agg_procs(run_b.get("top_procs", []))
    proc_names = sorted(
        set(pa) | set(pb),
        key=lambda c: abs(pb.get(c, 0.0) - pa.get(c, 0.0)),
        reverse=True,
    )
    proc_diff = [
        {
            "comm": c,
            "before_pct": pa.get(c, 0.0),
            "after_pct": pb.get(c, 0.0),
            "delta_pct": round(pb.get(c, 0.0) - pa.get(c, 0.0), 2),
        }
        for c in proc_names[:8]
    ]

    return {
        "run_a": {"id": run_a.get("id"), "label": run_a["label"], "scenario": run_a["scenario"]},
        "run_b": {"id": run_b.get("id"), "label": run_b["label"], "scenario": run_b["scenario"]},
        "metrics": {
            "median_w": {"before": sa.get("median_w"), "after": sb.get("median_w"), "delta": dw, "delta_pct": pct_w},
            "mean_w": {"before": sa.get("mean_w"), "after": sb.get("mean_w"), "delta": delta(sa.get("mean_w"), sb.get("mean_w"))},
            "est_hours_full": {"before": sa.get("est_hours_full"), "after": sb.get("est_hours_full"), "delta": dh},
            "irq_per_sec": {"before": sa.get("irq_per_sec"), "after": sb.get("irq_per_sec"), "delta": delta(sa.get("irq_per_sec"), sb.get("irq_per_sec"))},
            "gpu_suspended_pct": {"before": sa.get("gpu_suspended_pct"), "after": sb.get("gpu_suspended_pct"), "delta": delta(sa.get("gpu_suspended_pct"), sb.get("gpu_suspended_pct"))},
        },
        "env_changes": env_changes,
        "cpuidle_diff": cpuidle_diff,
        "proc_diff": proc_diff,
    }

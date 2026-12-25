"""Hardware-agnostic and Qualcomm Snapdragon X1E telemetry collectors.

All core collectors run without root by reading sysfs/procfs and standard
userspace utilities. Optional root-only debugfs metrics (such as Qualcomm
RPMh `qcom_stats` and DRM eDP PSR status) are collected when accessible.
"""

from __future__ import annotations

import json
import os
import platform
import re
import shutil
import socket
import subprocess
import time
from collections.abc import Iterable
from pathlib import Path
from typing import Any


def _read_text(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return None


def _read_int(path: Path) -> int | None:
    raw = _read_text(path)
    if raw is None:
        return None
    try:
        return int(raw)
    except ValueError:
        return None


def _run_cmd(cmd: list[str], timeout: float = 3.0) -> str | None:
    if not shutil.which(cmd[0]):
        return None
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
        if proc.returncode != 0:
            return None
        return proc.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return None


def _power_profile() -> str | None:
    # Avoid starting the Python powerprofilesctl CLI on each timer tick.
    service = "org.freedesktop.UPower.PowerProfiles"
    value = _run_cmd([
        "busctl", "--auto-start=no", "--timeout=1s", "get-property", service,
        "/org/freedesktop/UPower/PowerProfiles", service, "ActiveProfile",
    ])
    match = re.fullmatch(r's "([a-zA-Z0-9_-]+)"', value or "")
    return match[1] if match else _run_cmd(["powerprofilesctl", "get"])


def collect_system_info(root: Path = Path("/")) -> dict[str, Any]:
    os_release: dict[str, str] = {}
    os_rel_text = _read_text(root / "etc/os-release")
    if os_rel_text:
        for line in os_rel_text.splitlines():
            if "=" in line and not line.startswith("#"):
                k, v = line.split("=", 1)
                os_release[k.strip()] = v.strip().strip('"')

    dt_model = _read_text(root / "proc/device-tree/model")
    if dt_model:
        dt_model = dt_model.replace("\x00", "").strip()

    dt_compat_raw = None
    try:
        raw_bytes = (root / "proc/device-tree/compatible").read_bytes()
        dt_compat_raw = [x.decode("utf-8", "replace") for x in raw_bytes.split(b"\x00") if x]
    except OSError:
        dt_compat_raw = []

    dmi_product = _read_text(root / "sys/class/dmi/id/product_name")
    dmi_vendor = _read_text(root / "sys/class/dmi/id/sys_vendor")
    model = dt_model or (f"{dmi_vendor} {dmi_product}".strip() if dmi_product else "Unknown")

    power_profile = _run_cmd(["powerprofilesctl", "get"])
    mem_sleep_raw = _read_text(root / "sys/power/mem_sleep")
    mem_sleep_active = None
    if mem_sleep_raw:
        m = re.search(r"\[([^\]]+)\]", mem_sleep_raw)
        mem_sleep_active = m.group(1) if m else mem_sleep_raw

    return {
        "hostname": socket.gethostname(),
        "kernel": platform.release(),
        "arch": platform.machine(),
        "os_id": os_release.get("ID", "linux"),
        "os_pretty": os_release.get("PRETTY_NAME", "Linux"),
        "os_version": os_release.get("VERSION_ID") or os_release.get("BUILD_ID"),
        "model": model,
        "dt_compatible": dt_compat_raw,
        "is_qualcomm_x1e": any("x1e" in c or "x1p" in c or "glymur" in c for c in dt_compat_raw),
        "power_profile": power_profile,
        "mem_sleep": mem_sleep_active,
        "mem_sleep_raw": mem_sleep_raw,
    }


def collect_battery(root: Path = Path("/"), battery_name: str | None = None) -> dict[str, Any]:
    ps_dir = root / "sys/class/power_supply"
    bat_dir: Path | None = None

    if battery_name:
        candidate = ps_dir / battery_name
        if candidate.exists():
            bat_dir = candidate
    elif ps_dir.exists():
        for entry in sorted(ps_dir.iterdir()):
            if _read_text(entry / "type") == "Battery":
                bat_dir = entry
                break

    if bat_dir is None:
        return {"present": False}

    status = _read_text(bat_dir / "status") or "Unknown"
    capacity = _read_int(bat_dir / "capacity")
    voltage_uv = _read_int(bat_dir / "voltage_now")
    power_uw = _read_int(bat_dir / "power_now")
    current_ua = _read_int(bat_dir / "current_now")

    if power_uw is None and current_ua is not None and voltage_uv is not None:
        power_uw = int((current_ua * voltage_uv) / 1_000_000)

    energy_now_uwh = _read_int(bat_dir / "energy_now")
    energy_full_uwh = _read_int(bat_dir / "energy_full")
    energy_design_uwh = _read_int(bat_dir / "energy_full_design")

    if energy_now_uwh is None:
        charge_now = _read_int(bat_dir / "charge_now")
        v_ref = voltage_uv or _read_int(bat_dir / "voltage_max_design")
        if charge_now is not None and v_ref is not None:
            energy_now_uwh = int((charge_now * v_ref) / 1_000_000)

    if energy_full_uwh is None:
        charge_full = _read_int(bat_dir / "charge_full")
        v_ref = voltage_uv or _read_int(bat_dir / "voltage_max_design")
        if charge_full is not None and v_ref is not None:
            energy_full_uwh = int((charge_full * v_ref) / 1_000_000)

    if energy_design_uwh is None:
        charge_design = _read_int(bat_dir / "charge_full_design")
        v_ref = _read_int(bat_dir / "voltage_max_design") or voltage_uv
        if charge_design is not None and v_ref is not None:
            energy_design_uwh = int((charge_design * v_ref) / 1_000_000)

    net_power_w: float | None = None
    discharge_w: float | None = None
    if power_uw is not None:
        mag_w = abs(power_uw) / 1_000_000.0
        if status == "Discharging" or (status == "Unknown" and power_uw < 0):
            net_power_w = -mag_w
            discharge_w = mag_w
        elif status == "Charging":
            net_power_w = mag_w
            discharge_w = 0.0
        else:
            net_power_w = power_uw / 1_000_000.0
            discharge_w = mag_w if power_uw < 0 else 0.0

    energy_now_wh = energy_now_uwh / 1_000_000.0 if energy_now_uwh is not None else None
    energy_full_wh = energy_full_uwh / 1_000_000.0 if energy_full_uwh is not None else None
    energy_design_wh = energy_design_uwh / 1_000_000.0 if energy_design_uwh is not None else None

    health_pct = (
        round((energy_full_wh / energy_design_wh) * 100.0, 1)
        if energy_full_wh and energy_design_wh
        else None
    )
    est_hours_full = (
        round(energy_full_wh / discharge_w, 2)
        if energy_full_wh and discharge_w and discharge_w > 0.05
        else None
    )
    est_hours_rem = (
        round(energy_now_wh / discharge_w, 2)
        if energy_now_wh and discharge_w and discharge_w > 0.05
        else None
    )

    charge_limit = _read_int(bat_dir / "charge_control_end_threshold")
    temp_raw = _read_int(bat_dir / "temp")
    temp_c = round(temp_raw / 10.0, 1) if temp_raw is not None else None

    return {
        "present": True,
        "name": bat_dir.name,
        "status": status,
        "capacity_pct": capacity,
        "charge_limit_pct": charge_limit if charge_limit and 0 < charge_limit <= 100 else None,
        "voltage_v": round(voltage_uv / 1_000_000.0, 3) if voltage_uv is not None else None,
        "net_power_w": round(net_power_w, 3) if net_power_w is not None else None,
        "discharge_w": round(discharge_w, 3) if discharge_w is not None else None,
        "energy_now_wh": round(energy_now_wh, 3) if energy_now_wh is not None else None,
        "energy_full_wh": round(energy_full_wh, 3) if energy_full_wh is not None else None,
        "energy_design_wh": round(energy_design_wh, 3) if energy_design_wh is not None else None,
        "health_pct": health_pct,
        "cycle_count": _read_int(bat_dir / "cycle_count"),
        "temp_c": temp_c,
        "est_hours_full": est_hours_full,
        "est_hours_remaining": est_hours_rem,
    }


def collect_cpuidle(root: Path = Path("/")) -> dict[str, Any]:
    cpu_root = root / "sys/devices/system/cpu"
    totals: dict[str, dict[str, Any]] = {}
    cpu_count = 0
    driver = None

    if cpu_root.exists():
        for cpu_dir in sorted(cpu_root.glob("cpu[0-9]*")):
            if _read_text(cpu_dir / "online") == "0":
                continue
            idle_dir = cpu_dir / "cpuidle"
            if not idle_dir.exists():
                continue
            cpu_count += 1
            if driver is None:
                driver = _read_text(idle_dir / "driver/name") or _read_text(
                    cpu_root / "cpuidle/current_driver"
                )
            states = (d for d in idle_dir.glob("state[0-9]*") if d.name[5:].isdigit())
            for state_dir in sorted(states, key=lambda d: int(d.name[5:])):
                name = _read_text(state_dir / "name") or state_dir.name
                desc = _read_text(state_dir / "desc") or ""
                time_us = _read_int(state_dir / "time") or 0
                usage = _read_int(state_dir / "usage") or 0
                entry = totals.setdefault(
                    name, {"name": name, "desc": desc, "time_us": 0, "usage": 0}
                )
                entry["time_us"] += time_us
                entry["usage"] += usage

    return {
        "driver": driver,
        "cpu_count": cpu_count,
        "states": list(totals.values()),
    }


def collect_cpufreq(root: Path = Path("/")) -> dict[str, Any]:
    cpu_root = root / "sys/devices/system/cpu"
    driver = None
    governors: set[str] = set()
    cur_mhz: list[float] = []
    min_mhz: list[float] = []
    max_mhz: list[float] = []

    if cpu_root.exists():
        for cpu_dir in sorted(cpu_root.glob("cpu[0-9]*")):
            freq_dir = cpu_dir / "cpufreq"
            if not freq_dir.exists():
                continue
            if driver is None:
                driver = _read_text(freq_dir / "scaling_driver")
            gov = _read_text(freq_dir / "scaling_governor")
            if gov:
                governors.add(gov)
            cur = _read_int(freq_dir / "scaling_cur_freq")
            mn = _read_int(freq_dir / "scaling_min_freq")
            mx = _read_int(freq_dir / "scaling_max_freq")
            if cur is not None:
                cur_mhz.append(cur / 1000.0)
            if mn is not None:
                min_mhz.append(mn / 1000.0)
            if mx is not None:
                max_mhz.append(mx / 1000.0)

    return {
        "driver": driver,
        "governors": sorted(governors),
        "avg_cur_mhz": round(sum(cur_mhz) / len(cur_mhz), 1) if cur_mhz else None,
        "max_cur_mhz": round(max(cur_mhz), 1) if cur_mhz else None,
        "min_floor_mhz": round(min(min_mhz), 1) if min_mhz else None,
        "max_cap_mhz": round(max(max_mhz), 1) if max_mhz else None,
    }


def _parse_qcom_stats_text(text: str) -> dict[str, dict[str, int]]:
    """Parse Qualcomm soc_sleep_stats / subsystem_sleep_stats style blocks."""
    parsed: dict[str, dict[str, int]] = {}
    current_section: str | None = None

    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        # Section headers like "AOSD", "CXSD", "DDR", "APSS", "MPSS" or "AOSD:"
        if ":" not in line and not line.startswith("=") and len(line) <= 32:
            current_section = line.lower()
            parsed.setdefault(current_section, {})
            continue
        if ":" in line:
            k, v = line.split(":", 1)
            k_clean = k.strip().lower().replace(" ", "_")
            v_clean = v.strip()
            if not v_clean:
                current_section = k_clean
                parsed.setdefault(current_section, {})
                continue
            m = re.match(r"^(0x[0-9a-fA-F]+|\d+)", v_clean)
            if m:
                val = int(m.group(1), 0)
                section = current_section or "global"
                parsed.setdefault(section, {})[k_clean] = val
    return parsed


def collect_qcom_stats(root: Path = Path("/")) -> dict[str, Any]:
    qcom_path = root / "sys/kernel/debug/qcom_stats"
    try:
        exists = qcom_path.exists()
    except PermissionError:
        return {"accessible": False, "reason": "debugfs requires root (run with sudo for AOSD/CXSD stats)"}

    if not exists:
        # Check if parent debugfs itself is blocked
        try:
            list((root / "sys/kernel/debug").iterdir())
        except PermissionError:
            return {"accessible": False, "reason": "debugfs requires root (run with sudo for AOSD/CXSD stats)"}
        except OSError:
            pass
        return {"accessible": False, "reason": "not present on this platform/kernel"}

    files: dict[str, dict[str, dict[str, int]]] = {}
    try:
        if qcom_path.is_dir():
            for child in sorted(qcom_path.iterdir()):
                if child.is_file():
                    txt = _read_text(child)
                    if txt:
                        files[child.name] = _parse_qcom_stats_text(txt)
        elif qcom_path.is_file():
            txt = _read_text(qcom_path)
            if txt:
                files["qcom_stats"] = _parse_qcom_stats_text(txt)
    except PermissionError:
        return {"accessible": False, "reason": "debugfs requires root"}

    return {"accessible": True, "stats": files}


def _lid_state(root: Path) -> str:
    for path in (root / "proc/acpi/button/lid").glob("*/state"):
        match = re.fullmatch(r"state:\s*(open|closed)", _read_text(path) or "")
        if match:
            return match[1]

    # On device-tree laptops logind tracks SW_LID. Without a switch it
    # reports false too, so verify bit 0 of the last bitmap word first.
    for path in (root / "sys/class/input").glob("input*/capabilities/sw"):
        words = (_read_text(path) or "").split()
        if not words or not re.fullmatch(r"[0-9a-fA-F]+", words[-1]):
            continue
        if (int(words[-1], 16) & 1) == 0:
            continue
        value = _run_cmd([
            "busctl", "--auto-start=no", "--timeout=1s", "get-property",
            "org.freedesktop.login1", "/org/freedesktop/login1",
            "org.freedesktop.login1.Manager", "LidClosed",
        ])
        return {"b true": "closed", "b false": "open"}.get(value, "unknown")
    return "unknown"


def _hyprland_monitors() -> list[dict[str, Any]]:
    raw = _run_cmd(["hyprctl", "monitors", "all", "-j"])
    if not raw:
        return []
    try:
        data = json.loads(raw)
    except ValueError:
        return []
    if not isinstance(data, list):
        return []

    monitors = []
    for m in data:
        if not isinstance(m, dict) or str(m.get("name")).startswith(("HEADLESS-", "FALLBACK")):
            continue
        disabled = m.get("disabled") is True
        dpms = False if disabled else m.get("dpmsStatus")
        hz = m.get("refreshRate")
        monitors.append({
            "name": m.get("name"),
            "width": m.get("width"),
            "height": m.get("height"),
            "refresh_hz": round(hz, 2) if isinstance(hz, (int, float)) and not disabled else None,
            "vrr": bool(m.get("vrr", False)),
            "dpms": dpms if isinstance(dpms, bool) else None,
            "disabled": disabled,
            "available_modes": m.get("availableModes", []),
        })
    return monitors


def _drm_monitors(root: Path) -> list[dict[str, Any]]:
    monitors = []
    drm_dir = root / "sys/class/drm"
    for conn in sorted(drm_dir.glob("card*-*")):
        status = _read_text(conn / "status")
        if status != "connected" or "-Writeback-" in conn.name:
            continue
        # Disconnected and disabled connectors can still advertise DPMS On.
        enabled = _read_text(conn / "enabled")
        dpms = _read_text(conn / "dpms")
        power = None
        if enabled == "disabled" or dpms in {"Off", "Standby", "Suspend"}:
            power = False
        elif enabled == "enabled" and dpms == "On":
            power = True
        modes = (_read_text(conn / "modes") or "").splitlines()
        monitors.append({
            "name": conn.name,
            "status": status,
            "mode": modes[0] if modes else None,
            "dpms": power,
            "disabled": enabled == "disabled",
        })
    return monitors


def _screen_state(monitors: list[dict[str, Any]]) -> str:
    if any(m["dpms"] is True for m in monitors):
        return "on"
    if monitors and all(m["dpms"] is False for m in monitors):
        return "off"
    return "unknown"


def collect_display(root: Path = Path("/")) -> dict[str, Any]:
    bl_dir = root / "sys/class/backlight"
    backlight_pct: float | None = None
    backlight_raw: int | None = None
    backlight_max: int | None = None
    if bl_dir.exists():
        for entry in sorted(bl_dir.iterdir()):
            cur = _read_int(entry / "actual_brightness")
            if cur is None:
                cur = _read_int(entry / "brightness")
            mx = _read_int(entry / "max_brightness")
            if cur is not None and mx and mx > 0:
                backlight_raw = cur
                backlight_max = mx
                backlight_pct = round((cur / mx) * 100.0, 1)
                break

    monitors = _hyprland_monitors()
    source = "hyprland"
    if not monitors:
        monitors = _drm_monitors(root)
        source = "drm" if monitors else None

    # Prefer a powered output for the refresh-rate reference when docked.
    monitors.sort(key=lambda m: (m["disabled"], m["dpms"] is not True))

    # Try DRM PSR status (root-only debugfs)
    psr_status = None
    try:
        dri_dbg = root / "sys/kernel/debug/dri"
        if dri_dbg.exists():
            for psr_file in dri_dbg.glob("*/eDP-*/i915_edp_psr_status"):
                psr_status = _read_text(psr_file)
                break
            if psr_status is None:
                for psr_file in dri_dbg.glob("*/*psr*"):
                    if psr_file.is_file():
                        psr_status = _read_text(psr_file)
                        break
    except PermissionError:
        psr_status = None

    primary_hz = monitors[0].get("refresh_hz") if monitors else None
    return {
        "backlight_pct": backlight_pct,
        "backlight_raw": backlight_raw,
        "backlight_max": backlight_max,
        "primary_refresh_hz": primary_hz,
        "screen_state": _screen_state(monitors),
        "screen_source": source,
        "lid_state": _lid_state(root),
        "monitors": monitors,
        "psr_status": psr_status,
    }


def collect_gpu_devfreq(root: Path = Path("/")) -> list[dict[str, Any]]:
    devfreq_dir = root / "sys/class/devfreq"
    devices: list[dict[str, Any]] = []
    if not devfreq_dir.exists():
        return devices

    for entry in sorted(devfreq_dir.iterdir()):
        cur = _read_int(entry / "cur_freq")
        mn = _read_int(entry / "min_freq")
        mx = _read_int(entry / "max_freq")
        gov = _read_text(entry / "governor")
        pdir = entry / "device/power"
        devices.append(
            {
                "name": entry.name,
                "cur_mhz": round(cur / 1_000_000.0, 1) if cur is not None else None,
                "min_mhz": round(mn / 1_000_000.0, 1) if mn is not None else None,
                "max_mhz": round(mx / 1_000_000.0, 1) if mx is not None else None,
                "governor": gov,
                "runtime_status": _read_text(pdir / "runtime_status"),
                "runtime_control": _read_text(pdir / "control"),
                "runtime_active_ms": _read_int(pdir / "runtime_active_time"),
                "runtime_suspended_ms": _read_int(pdir / "runtime_suspended_time"),
            }
        )
    return devices


def _aspm_policy(root: Path) -> tuple[str | None, str | None]:
    aspm_raw = _read_text(root / "sys/module/pcie_aspm/parameters/policy")
    aspm_active = None
    if aspm_raw:
        m = re.search(r"\[([^\]]+)\]", aspm_raw)
        aspm_active = m.group(1) if m else aspm_raw

    return aspm_active, aspm_raw


def collect_pcie(root: Path = Path("/")) -> dict[str, Any]:
    aspm_active, aspm_raw = _aspm_policy(root)
    lspci_names: dict[str, str] = {}
    lspci_out = _run_cmd(["lspci", "-D"])
    if lspci_out:
        for line in lspci_out.splitlines():
            parts = line.split(" ", 1)
            if len(parts) == 2:
                lspci_names[parts[0]] = parts[1].strip()

    pci_dir = root / "sys/bus/pci/devices"
    devices: list[dict[str, Any]] = []
    if pci_dir.exists():
        for dev in sorted(pci_dir.iterdir()):
            driver_link = dev / "driver"
            driver = None
            try:
                if driver_link.is_symlink():
                    driver = driver_link.resolve().name
            except OSError:
                driver = None

            link_dir = dev / "link"
            l1_aspm = _read_int(link_dir / "l1_aspm")
            l1_1_aspm = _read_int(link_dir / "l1_1_aspm")
            l1_2_aspm = _read_int(link_dir / "l1_2_aspm")

            devices.append(
                {
                    "slot": dev.name,
                    "name": lspci_names.get(dev.name, f"{driver or 'pci'} ({dev.name})"),
                    "driver": driver,
                    "control": _read_text(dev / "power/control"),
                    "runtime_status": _read_text(dev / "power/runtime_status"),
                    "runtime_active_ms": _read_int(dev / "power/runtime_active_time"),
                    "runtime_suspended_ms": _read_int(dev / "power/runtime_suspended_time"),
                    "l1_aspm": l1_aspm,
                    "l1_1_aspm": l1_1_aspm,
                    "l1_2_aspm": l1_2_aspm,
                }
            )

    return {
        "aspm_policy": aspm_active,
        "aspm_raw": aspm_raw,
        "devices": devices,
    }


def collect_wifi(root: Path = Path("/")) -> list[dict[str, Any]]:
    net_dir = root / "sys/class/net"
    ifaces: list[dict[str, Any]] = []
    if not net_dir.exists():
        return ifaces

    for entry in sorted(net_dir.iterdir()):
        if not (entry / "wireless").exists():
            continue
        operstate = _read_text(entry / "operstate")
        ps_out = _run_cmd(["iw", "dev", entry.name, "get", "power_save"])
        power_save: bool | None = None
        if ps_out:
            low = ps_out.lower()
            if "on" in low:
                power_save = True
            elif "off" in low:
                power_save = False
        ifaces.append(
            {
                "interface": entry.name,
                "operstate": operstate,
                "power_save": power_save,
            }
        )
    return ifaces


def collect_usb_pm(root: Path = Path("/")) -> dict[str, Any]:
    usb_dir = root / "sys/bus/usb/devices"
    total = 0
    forced_on: list[dict[str, str]] = []
    if usb_dir.exists():
        for dev in sorted(usb_dir.iterdir()):
            ctrl = _read_text(dev / "power/control")
            if ctrl is None:
                continue
            total += 1
            if ctrl != "auto":
                product = _read_text(dev / "product") or _read_text(dev / "manufacturer") or dev.name
                forced_on.append({"id": dev.name, "product": product, "control": ctrl})
    return {"total_devices": total, "forced_on": forced_on}


def collect_video_devices(root: Path = Path("/")) -> dict[str, Any]:
    v4l_dir = root / "sys/class/video4linux"
    decoders: list[str] = []
    encoders: list[str] = []
    loopbacks: list[str] = []
    isp_nodes = 0

    if v4l_dir.exists():
        for entry in sorted(v4l_dir.iterdir()):
            name = _read_text(entry / "name") or ""
            low = name.lower()
            if "decoder" in low or "iris" in low and "dec" in low:
                decoders.append(f"/dev/{entry.name} ({name})")
            elif "encoder" in low or "iris" in low and "enc" in low:
                encoders.append(f"/dev/{entry.name} ({name})")
            elif "loopback" in low or "ir camera" in low or "front camera" in low:
                loopbacks.append(f"/dev/{entry.name} ({name})")
            elif "camera subsystem" in low or "isp" in low or "camss" in low:
                isp_nodes += 1

    return {
        "hw_decoders": decoders,
        "hw_encoders": encoders,
        "virtual_cameras": loopbacks,
        "isp_nodes": isp_nodes,
    }


def collect_thermals_and_fan(root: Path = Path("/"), *, cpu_only: bool = False) -> dict[str, Any]:
    hwmon_dir = root / "sys/class/hwmon"
    fans: list[dict[str, Any]] = []
    temps: dict[str, float] = {}
    cpu_temps: list[float] = []

    if hwmon_dir.exists():
        for entry in sorted(hwmon_dir.iterdir()):
            # Never read hwmon sensors backed by a runtime-suspended device:
            # reading temp1_input on e.g. wsa884x wakes the entire SoundWire
            # / LPASS audio chain for >3s (and can block CXSD/AOSD if done
            # shortly before suspend).
            if _read_text(entry / "device/power/runtime_status") == "suspended":
                continue
            name = _read_text(entry / "name") or entry.name
            for fan_file in sorted(entry.glob("fan*_input")):
                rpm = _read_int(fan_file)
                if rpm is not None:
                    fans.append({"sensor": name, "rpm": rpm})
            low = name.lower()
            is_cpu = "cpu" in low
            is_tracked = any(k in low for k in ("nvme", "ath12k", "iwlwifi", "qcom_battmgr", "gpuss"))
            if not (is_cpu or (is_tracked and not cpu_only)):
                continue
            for temp_file in sorted(entry.glob("temp*_input")):
                val = _read_int(temp_file)
                if val is None or val <= -100000:
                    continue
                c = round(val / 1000.0, 1)
                if is_cpu:
                    cpu_temps.append(c)
                else:
                    temps[name] = max(temps.get(name, -999.0), c)

    if cpu_temps:
        temps["cpu_max"] = max(cpu_temps)

    return {
        "fans": fans,
        "max_fan_rpm": max((f["rpm"] for f in fans), default=0),
        "temps_c": temps,
    }


def read_proc_cpu_ticks(root: Path = Path("/")) -> tuple[float, dict[int, tuple[str, int, int]]]:
    """Return (uptime_sec, {pid: (comm, total_ticks, starttime_ticks)})."""
    uptime_txt = _read_text(root / "proc/uptime")
    uptime_sec = float(uptime_txt.split()[0]) if uptime_txt else time.monotonic()

    procs: dict[int, tuple[str, int, int]] = {}
    proc_dir = root / "proc"
    if not proc_dir.exists():
        return uptime_sec, procs

    for entry in proc_dir.iterdir():
        if not entry.name.isdigit():
            continue
        pid = int(entry.name)
        stat_txt = _read_text(entry / "stat")
        if not stat_txt:
            continue
        rparen = stat_txt.rfind(")")
        lparen = stat_txt.find("(")
        if lparen == -1 or rparen == -1:
            continue
        comm = stat_txt[lparen + 1 : rparen]
        fields = stat_txt[rparen + 2 :].split()
        # After ')': field 0 is state (index 2 in full stat).
        # utime = 13 -> index 11, stime = 14 -> index 12, starttime = 21 -> index 19
        if len(fields) <= 19:
            continue
        try:
            utime = int(fields[11])
            stime = int(fields[12])
            starttime = int(fields[19])
        except ValueError:
            continue
        procs[pid] = (comm, utime + stime, starttime)

    return uptime_sec, procs


def busy_writer(cpu_pct: float, bytes_per_sec: float) -> bool:
    """A diagnostic signal shared by doctor and the passive process sampler."""
    return cpu_pct >= 25 and bytes_per_sec >= 10_000_000


def read_proc_write_bytes(pids: Iterable[int], root: Path = Path("/")) -> dict[int, int]:
    """Read kernel-accounted storage writes where procfs permissions allow."""
    counts: dict[int, int] = {}
    for pid in pids:
        data = _read_text(root / "proc" / str(pid) / "io")
        if data and (match := re.search(r"^write_bytes:\s*([0-9]+)$", data, re.MULTILINE)):
            counts[pid] = int(match[1])
    return counts


def compute_process_deltas(
    before: dict[int, tuple[str, int, int]],
    after: dict[int, tuple[str, int, int]],
    elapsed_sec: float,
    clk_tck: int | None = None,
    limit: int | None = 10,
    *,
    include_idle: bool = False,
) -> list[dict[str, Any]]:
    if elapsed_sec <= 0:
        return []
    hz = clk_tck or int(os.sysconf("SC_CLK_TCK"))
    rows: list[dict[str, Any]] = []
    for pid, (comm, ticks_after, start_after) in after.items():
        prev = before.get(pid)
        if not prev or prev[2] != start_after:
            continue
        dticks = ticks_after - prev[1]
        if dticks < 0 or (dticks == 0 and not include_idle):
            continue
        cpu_sec = dticks / hz
        cpu_pct = (cpu_sec / elapsed_sec) * 100.0
        rows.append(
            {
                "pid": pid,
                "comm": comm,
                "cpu_pct": round(cpu_pct, 2),
                "cpu_sec": round(cpu_sec, 3),
            }
        )
    rows.sort(key=lambda r: r["cpu_pct"], reverse=True)
    return rows[:limit]


def compute_lifetime_heavy_processes(
    uptime_sec: float,
    procs: dict[int, tuple[str, int, int]],
    min_age_sec: float = 300.0,
    min_avg_pct: float = 1.5,
    clk_tck: int | None = None,
    limit: int = 8,
) -> list[dict[str, Any]]:
    """Find long-running processes with high lifetime average CPU % (catches leaks like v4l2-relayd)."""
    hz = clk_tck or int(os.sysconf("SC_CLK_TCK"))
    rows: list[dict[str, Any]] = []
    for pid, (comm, total_ticks, starttime) in procs.items():
        age_sec = uptime_sec - (starttime / hz)
        if age_sec < min_age_sec:
            continue
        cpu_sec = total_ticks / hz
        avg_pct = (cpu_sec / age_sec) * 100.0
        if avg_pct >= min_avg_pct:
            rows.append(
                {
                    "pid": pid,
                    "comm": comm,
                    "avg_cpu_pct": round(avg_pct, 2),
                    "uptime_hours": round(age_sec / 3600.0, 2),
                }
            )
    rows.sort(key=lambda r: r["avg_cpu_pct"], reverse=True)
    return rows[:limit]


def read_interrupts(root: Path = Path("/")) -> dict[str, tuple[str, int]]:
    """Return {irq_id: (description, total_count_across_cpus)}."""
    txt = _read_text(root / "proc/interrupts")
    if not txt:
        return {}
    lines = txt.splitlines()
    if not lines:
        return {}
    num_cpus = len(lines[0].split())
    result: dict[str, tuple[str, int]] = {}
    for line in lines[1:]:
        if ":" not in line:
            continue
        irq_part, rest = line.split(":", 1)
        irq_id = irq_part.strip()
        tokens = rest.split()
        if len(tokens) < num_cpus:
            # Lines like ERR or MIS have a single counter
            try:
                result[irq_id] = (irq_id, int(tokens[0]))
            except (IndexError, ValueError):
                pass
            continue
        try:
            count = sum(int(t) for t in tokens[:num_cpus])
        except ValueError:
            continue
        desc = " ".join(tokens[num_cpus:]).strip() or irq_id
        result[irq_id] = (desc, count)
    return result


def compute_interrupt_deltas(
    before: dict[str, tuple[str, int]],
    after: dict[str, tuple[str, int]],
    elapsed_sec: float,
    limit: int = 10,
) -> dict[str, Any]:
    if elapsed_sec <= 0:
        return {"total_per_sec": 0.0, "top": []}
    total_delta = 0
    rows: list[dict[str, Any]] = []
    for irq_id, (desc, cnt_after) in after.items():
        cnt_before = before.get(irq_id, (desc, cnt_after))[1]
        delta = cnt_after - cnt_before
        if delta <= 0:
            continue
        total_delta += delta
        rows.append(
            {
                "irq": irq_id,
                "desc": desc,
                "count": delta,
                "per_sec": round(delta / elapsed_sec, 1),
            }
        )
    rows.sort(key=lambda r: r["count"], reverse=True)
    return {
        "total_per_sec": round(total_delta / elapsed_sec, 1),
        "top": rows[:limit],
    }


def collect_sleep_snapshot(root: Path = Path("/"), battery_name: str | None = None) -> dict[str, Any]:
    """Minimal snapshot for systemd-sleep pre/post hooks so we never wake peripherals."""
    return {
        "timestamp": time.time(),
        "system": collect_system_info(root),
        "battery": collect_battery(root, battery_name=battery_name),
        "qcom_stats": collect_qcom_stats(root),
    }


def collect_passive_snapshot(root: Path = Path("/"), battery_name: str | None = None) -> dict[str, Any]:
    """Fields actually used by the passive logger. Leave device audits to doctor."""
    return {
        "timestamp": time.time(),
        "monotonic_sec": time.monotonic(),
        "system": {"kernel": platform.release(), "power_profile": _power_profile()},
        "battery": collect_battery(root, battery_name=battery_name),
        "display": collect_display(root),
        "gpu_devfreq": collect_gpu_devfreq(root),
        "pcie": {"aspm_policy": _aspm_policy(root)[0]},
        "wifi": collect_wifi(root),
        "thermals": collect_thermals_and_fan(root, cpu_only=True),
    }


def collect_snapshot(root: Path = Path("/"), battery_name: str | None = None) -> dict[str, Any]:
    return {
        "timestamp": time.time(),
        # Linux CLOCK_MONOTONIC excludes suspend and ignores wall-clock steps.
        "monotonic_sec": time.monotonic(),
        "system": collect_system_info(root),
        "battery": collect_battery(root, battery_name=battery_name),
        "cpuidle": collect_cpuidle(root),
        "cpufreq": collect_cpufreq(root),
        "qcom_stats": collect_qcom_stats(root),
        "display": collect_display(root),
        "gpu_devfreq": collect_gpu_devfreq(root),
        "pcie": collect_pcie(root),
        "wifi": collect_wifi(root),
        "usb_pm": collect_usb_pm(root),
        "video": collect_video_devices(root),
        "thermals": collect_thermals_and_fan(root),
    }

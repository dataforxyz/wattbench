"""Low-overhead deltas for the existing minute timer. No extra polling."""

from __future__ import annotations

import json
import os
import re
import tempfile
from collections import Counter
from pathlib import Path
from typing import Any

from .collectors import (
    _read_int, _read_text, _run_cmd, busy_writer, collect_cpuidle, read_proc_cpu_ticks, read_proc_write_bytes,
)
from .screen_time import MAX_GAP_SEC


def _audio(root: Path, direction: str) -> bool | None:
    """ALSA PCM status, with no audio stream or device opened."""
    states = []
    for path in (root / "proc/asound").glob(f"card*/pcm*{direction}/sub*/status"):
        data = _read_text(path)
        if data:
            state = data.splitlines()[0].partition(":")[-1].strip()
            states.append(state in {"RUNNING", "DRAINING"})
    return any(states) if states else None


def _locked() -> bool | None:
    # Logind's LockedHint can stay false while the Wayland session is locked.
    # Ask for just the boolean, never the shell's detailed authentication state.
    value = _run_cmd(["omarchy-shell", "lock", "isLocked"], timeout=1.0)
    return {"true": True, "false": False}.get(value)


def _blocks() -> dict[str, bool] | None:
    # Only flags. Inhibitor descriptions can contain document names or URLs.
    value = _run_cmd([
        "busctl", "--auto-start=no", "--timeout=1s", "get-property",
        "org.freedesktop.login1", "/org/freedesktop/login1",
        "org.freedesktop.login1.Manager", "BlockInhibited",
    ])
    if not value or not re.fullmatch(r's "[a-z:-]*"', value):
        return None
    flags = value[3:-1].split(":")
    return {"sleep": "sleep" in flags, "lid": "handle-lid-switch" in flags, "idle": "idle" in flags}


def _system_counts(root: Path, gpu: list[dict[str, Any]]) -> dict[str, int | float]:
    counts: dict[str, int | float] = {}
    for line in (_read_text(root / "proc/stat") or "").splitlines():
        key, _, rest = line.partition(" ")
        vals = rest.split()
        if key == "cpu" and len(vals) >= 8 and all(v.isdigit() for v in vals[:8]):
            # Exclude iowait and idle. Guest ticks are already in user/nice.
            counts["busy"] = sum(int(vals[i]) for i in (0, 1, 2, 5, 6, 7)) / os.sysconf("SC_CLK_TCK")
        if key in {"intr", "ctxt", "processes"} and vals and vals[0].isdigit():
            counts[key] = int(vals[0])
    idle = collect_cpuidle(root)
    if idle["cpu_count"] and idle["states"]:
        counts["cpus"] = idle["cpu_count"]
        counts["idle_entries"] = sum(s["usage"] for s in idle["states"])
        # State indices increase with depth. Require a state beyond shallow idle.
        if len(idle["states"]) > 1:
            counts["deep_us"] = idle["states"][-1]["time_us"]
    for device in gpu:
        if "gpu" in device["name"].lower() and all(
            device.get(k) is not None for k in ("runtime_suspended_ms", "runtime_active_ms")
        ):
            counts["gpu_active"] = device["runtime_active_ms"]
            counts["gpu_suspended"] = device["runtime_suspended_ms"]
            break
    # Physical disks only. Summing dm-crypt and the underlying SSD counts twice.
    for disk in (root / "sys/block").glob("*"):
        if not (disk / "device").exists():
            continue
        fields = (_read_text(disk / "stat") or "").split()
        if len(fields) >= 7 and fields[2].isdigit() and fields[6].isdigit():
            for name, index in (("disk_read", 2), ("disk_write", 6)):
                counts[f"{name}/{disk.name}"] = int(fields[index]) * 512
    for dev in (root / "sys/class/net").glob("*"):
        if (dev / "wireless").is_dir():
            kind = "wifi"
        elif dev.name.startswith("tailscale"):
            kind = "tailscale"
        else:
            continue
        identity = _read_int(dev / "ifindex")
        if identity is None:
            continue
        for direction in ("rx", "tx"):
            val = _read_int(dev / "statistics" / f"{direction}_bytes")
            if val is not None:
                counts[f"{kind}_{direction}/{identity}"] = val
    return counts


def _rates(old: dict, new: dict, seconds: float) -> dict:
    rates: dict[str, float] = {}
    diff = {k: v - old[k] for k, v in new.items() if k in old and v >= old[k]}
    for key, label in (("busy", "cpu_cores"), ("intr", "irq_s"), ("ctxt", "context_switches_s"),
                       ("processes", "forks_s"), ("idle_entries", "idle_entries_s")):
        if key in diff:
            rates[label] = round(diff[key] / seconds, 3)
    for field in ("wifi_rx", "wifi_tx", "tailscale_rx", "tailscale_tx", "disk_read", "disk_write"):
        # A new interface or a reset counter isn't a transfer.
        keys = {k for k in old.keys() | new.keys() if k.startswith(field + "/")}
        if keys and keys <= diff.keys():
            rates[field + "_Bps"] = round(sum(diff[k] for k in keys) / seconds)
    if "deep_us" in diff and new.get("cpus") and new["cpus"] == old.get("cpus"):
        pct = diff["deep_us"] / (seconds * 10000 * new["cpus"])
        if pct <= 101:
            rates["deep_idle_pct"] = round(min(100, pct), 2)
    if "gpu_active" in diff and "gpu_suspended" in diff:
        total = diff["gpu_active"] + diff["gpu_suspended"]
        if total > 0:
            rates["gpu_awake_pct"] = round(100 * diff["gpu_active"] / total, 2)
    return rates


def _leaders(old: dict, current: dict, names: dict, seconds: float) -> dict:
    cpu: Counter[str] = Counter()
    writes: Counter[str] = Counter()
    busy: dict[str, dict] = {}
    visible = False
    hz = os.sysconf("SC_CLK_TCK")
    for key, (start, ticks, written) in current.items():
        prev = old.get(key)
        if not prev or start != prev[0] or ticks < prev[1]:
            continue
        # Some applications replace comm with a command containing a path.
        # Keep only the short leading process name.
        name = re.split(r"[^a-zA-Z0-9_+.:-]", names[key], maxsplit=1)[0][:32] or "unknown"
        cpu[name] += ticks - prev[1]
        if written is not None and prev[2] is not None and written >= prev[2]:
            visible = True
            if written == prev[2]:
                continue
            writes[name] += written - prev[2]
            # Both conditions must hold for one process before grouping by name.
            pct = 100 * (ticks - prev[1]) / (hz * seconds)
            rate = (written - prev[2]) / seconds
            if busy_writer(pct, rate) and rate > busy.get(name, {}).get("writes_Bps", 0):
                busy[name] = {"cpu_pct": round(pct, 2), "writes_Bps": round(rate)}
    leaders = {
        "cpu_pct": {k: round(100 * v / (hz * seconds), 2) for k, v in cpu.most_common(5) if v},
        "writes_Bps": {k: round(v / seconds) for k, v in writes.most_common(4)},
    }
    if visible:
        leaders["busy_writers"] = dict(sorted(busy.items(), key=lambda r: -r[1]["writes_Bps"])[:5])
    return leaders


def _unit_counts(root: Path) -> tuple[dict[str, int], dict[str, str]]:
    """Non-overlapping cgroup v2 CPU totals. Descendant tasks count even after exit."""
    uid = os.getuid()
    base = root / f"sys/fs/cgroup/user.slice/user-{uid}.slice/user@{uid}.service"
    usage, names = {}, {}
    # Walk fixed levels only. Never look inside transient agent or container groups.
    apps = base / "app.slice"
    graphical = apps / "app-graphical.slice"
    for parent in (apps, graphical, base / "session.slice"):
        for path in parent.glob("*"):
            if path == graphical or path.suffix not in {".scope", ".service", ".slice"}:
                continue
            name = path.stem.split("@", 1)[0].replace(r"\x2d", "-")
            if path.suffix == ".scope":
                # Only standard app scope names. Drop PID/random instance suffixes.
                m = re.fullmatch(r"app-(.+)-[0-9a-f]+", name)
                if not m:
                    continue
                name = m[1]
            if not re.fullmatch(r"[A-Za-z0-9._+-]{1,64}", name) or re.search(r"[0-9a-f]{12,}", name):
                continue
            try:
                key = str(path.stat().st_ino)
                match = re.search(r"^usage_usec (\d+)$", _read_text(path / "cpu.stat") or "", re.M)
                if match:
                    usage[key] = int(match[1])
                    names[key] = name + path.suffix
            except OSError:
                continue
    return usage, names


def _unit_leaders(old: dict, new: dict, names: dict, seconds: float) -> dict:
    cpu: Counter[str] = Counter()
    for key, total in new.items():
        if key in old and total > old[key]:
            cpu[names[key]] += total - old[key]
    return {name: round(us / (10000 * seconds), 2) for name, us in cpu.most_common(5)}


def _cache_path(db_path: Path) -> Path | None:
    # One session-only counter baseline per database, never a PID history.
    runtime = Path(os.getenv("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}")
    if not runtime.is_absolute() or not runtime.is_dir():
        return None
    stat = runtime.stat()
    if stat.st_uid != os.getuid() or stat.st_mode & 0o077:
        return None
    folder = runtime / "wattbench"
    folder.mkdir(mode=0o700, exist_ok=True)
    db = db_path.stat()
    return folder / f"counters-{db.st_dev}-{db.st_ino}.json"


def _write_cache(path: Path, state: dict) -> None:
    with tempfile.NamedTemporaryFile("w", dir=path.parent, delete=False) as f:
        tmp = Path(f.name)
        try:
            json.dump(state, f, separators=(",", ":"))
            f.flush()
            os.replace(tmp, path)
        finally:
            tmp.unlink(missing_ok=True)


def collect_activity(snap: dict, db_path: Path, root: Path = Path("/")) -> dict:
    """Only durable aggregates and current context belong in samples.extra_json."""
    activity = {
        "playback": _audio(root, "p"), "capture": _audio(root, "c"),
        "blocked": _blocks(), "locked": _locked(),
    }
    try:
        path = _cache_path(db_path)
        if path is None:
            return activity
        previous = _read_text(path)
        counts = _system_counts(root, snap.get("gpu_devfreq", []))
        units, unit_names = _unit_counts(root)
        _, processes = read_proc_cpu_ticks(root)
        writes = read_proc_write_bytes(processes, root)
        now = {
            "ts": snap["timestamp"], "mono": snap["monotonic_sec"],
            "boot": _read_text(root / "proc/sys/kernel/random/boot_id"),
            "counts": counts, "units": units,
            "proc": {str(pid): (start, ticks, writes.get(pid)) for pid, (_, ticks, start) in processes.items()},
        }
        _write_cache(path, now)
        if previous:
            old = json.loads(previous)
            seconds = now["mono"] - old["mono"]
            dt = now["ts"] - old["ts"]
            if (now["boot"] and now["boot"] == old["boot"] and 1 <= seconds <= MAX_GAP_SEC
                    and 0 < dt <= MAX_GAP_SEC and abs(seconds - dt) <= 1):
                names = {str(pid): row[0] for pid, row in processes.items()}
                activity["interval"] = {
                    "from_ts": old["ts"], "seconds": round(seconds, 3),
                    **_rates(old["counts"], counts, seconds),
                    **_leaders(old["proc"], now["proc"], names, seconds),
                }
                if units and old.get("units"):
                    activity["interval"]["unit_cpu_pct"] = _unit_leaders(
                        old["units"], units, unit_names, seconds
                    )
    except (OSError, ValueError, KeyError, TypeError, IndexError, AttributeError):
        # Telemetry is optional. Even a corrupt baseline must not lose battery data.
        pass
    return activity

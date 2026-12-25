"""Time-weighted battery budgets and workload evidence from validated pairs."""

from __future__ import annotations

import json
import math
from collections import Counter, defaultdict, deque
from collections.abc import Iterable
from dataclasses import dataclass
from sqlite3 import Row
from typing import Any

TARGET_HOURS = 20
STEADY_SECONDS = 15 * 60
MEASURES = (
    "cpu_cores", "deep_idle_pct", "gpu_awake_pct", "irq_s", "context_switches_s",
    "forks_s", "idle_entries_s", "disk_read_Bps", "disk_write_Bps", "wifi_rx_Bps",
    "wifi_tx_Bps", "tailscale_rx_Bps", "tailscale_tx_Bps",
)


@dataclass
class Energy:
    seconds: float = 0.0
    joules: float = 0.0

    def add(self, seconds: float, watts: float) -> None:
        self.seconds += seconds
        self.joules += seconds * watts

    def summary(self, full_wh: float | None) -> dict:
        watts = self.joules / self.seconds if self.seconds else None
        return {
            "seconds": self.seconds,
            "wh": self.joules / 3600,
            "mean_w": watts,
            "projected_hours": full_wh / watts if full_wh and watts else None,
            "gap_w": watts - full_wh / TARGET_HOURS if full_wh and watts else None,
        }


def _number(value: Any) -> bool:
    return type(value) in (int, float) and math.isfinite(value)


def _positive(value: Any) -> bool:
    return _number(value) and value > 0.05


def _extra(row: Row) -> dict:
    try:
        data = json.loads(row["extra_json"] or "{}")
    except (TypeError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _activity(row: Row) -> dict:
    data = _extra(row).get("activity")
    return data if isinstance(data, dict) else {}


def _same_flag(first: dict, last: dict, flag: str) -> bool:
    return all(isinstance(data, dict) and data.get(flag) is True for data in (first, last))


class Workload:
    """Summaries only cover complete pairs with a matching counter baseline."""

    def __init__(self) -> None:
        self.seconds = 0.0
        self.totals: Counter = Counter()
        self.coverage: Counter = Counter()
        self.cpu_sec: Counter = Counter()
        self.unit_sec: Counter = Counter()
        self.write_bytes: Counter = Counter()
        self.peak_write: Counter = Counter()
        self.load: dict[str, Energy] = defaultdict(Energy)
        self.peaks: list[dict] = []
        self.wifi: dict[str, Energy] = defaultdict(Energy)

    def add(self, end: float, seconds: float, watts: float, data: dict) -> None:
        self.seconds += seconds
        for key in MEASURES:
            value = data.get(key)
            if _number(value) and value >= 0:
                self.totals[key] += seconds * value
                self.coverage[key] += seconds
        cpu = data.get("cpu_cores")
        if _number(cpu) and cpu >= 0:
            group = "below_0.25" if cpu < 0.25 else "0.25_to_1" if cpu < 1 else "at_least_1"
            self.load[group].add(seconds, watts)
        rx, tx = data.get("wifi_rx_Bps"), data.get("wifi_tx_Bps")
        if _number(rx) and _number(tx) and min(rx, tx) >= 0:
            total = rx + tx
            band = "below_100k" if total < 100_000 else "100k_to_1M" if total < 1_000_000 else "at_least_1M"
            self.wifi[band].add(seconds, watts)
        for key, counter, scale in (
            ("cpu_pct", self.cpu_sec, 0.01), ("unit_cpu_pct", self.unit_sec, 0.01),
            ("writes_Bps", self.write_bytes, 1),
        ):
            values = data.get(key)
            if not isinstance(values, dict):
                continue
            self.coverage[key] += seconds
            for name, rate in values.items():
                if not _number(rate) or rate <= 0:
                    continue
                counter[name] += seconds * rate * scale
                if key == "writes_Bps":
                    self.peak_write[name] = max(self.peak_write[name], rate)
        if len(self.peaks) < 3 or watts > self.peaks[-1]["mean_w"]:
            self.peaks.append({"end_ts": end, "seconds": seconds, "mean_w": watts, "activity": data})
            self.peaks.sort(key=lambda v: v["mean_w"], reverse=True)
            del self.peaks[3:]

    def summary(self, full_wh: float | None) -> dict:
        return {
            "seconds": self.seconds,
            "means": {key: value / self.coverage[key] for key, value in self.totals.items()},
            "coverage_sec": dict(self.coverage),
            "cpu_load": {name: bucket.summary(full_wh) for name, bucket in self.load.items()},
            "wifi_load": {name: bucket.summary(full_wh) for name, bucket in self.wifi.items()},
            "cpu_leaders": [
                {"name": name, "cpu_sec": value} for name, value in self.cpu_sec.most_common(5)
            ],
            "unit_leaders": [
                {"name": name, "cpu_sec": value} for name, value in self.unit_sec.most_common(5)
            ],
            "write_leaders": [
                {"name": name, "bytes": value, "peak_Bps": self.peak_write[name]}
                for name, value in self.write_bytes.most_common(5)
            ],
            "highest_draw": self.peaks,
        }


class WriterWatch:
    """Longest repeated high CPU and high write intervals for each short name."""

    def __init__(self) -> None:
        self.seconds = 0.0
        self.active: dict[str, dict] = {}
        self.longest: dict[str, dict] = {}
        self.last_id: int | None = None

    def add(self, left: Row, right: Row, writers: dict) -> None:
        seconds = right["ts"] - left["ts"]
        self.seconds += seconds
        previous = self.active if self.last_id == left["id"] else {}
        self.active = {}
        self.last_id = right["id"]
        for name, values in writers.items():
            if not isinstance(values, dict) or not _positive(values.get("writes_Bps")):
                continue
            old = previous.get(name, {})
            span = {
                "name": name, "start_ts": old.get("start_ts", left["ts"]), "end_ts": right["ts"],
                "seconds": old.get("seconds", 0) + seconds,
                "bytes": old.get("bytes", 0) + values["writes_Bps"] * seconds,
            }
            self.active[name] = span
            if old and span["seconds"] >= 90 and span["seconds"] > self.longest.get(name, {}).get("seconds", 0):
                self.longest[name] = span

    def summary(self) -> dict:
        return {
            "seconds": self.seconds,
            "sustained": sorted(self.longest.values(), key=lambda s: -s["seconds"])[:5],
        }


class RepeatedReadings:
    """Find long runs with identical power and remaining energy, even on a busy CPU."""

    def __init__(self) -> None:
        self.last_id: int | None = None
        self.start_ts = 0.0
        self.longest: dict[str, dict] = {}

    def add(self, left: Row, right: Row, lo: float, hi: float) -> None:
        if (left["discharge_w"] != right["discharge_w"]
                or left["energy_now_wh"] is None or left["energy_now_wh"] != right["energy_now_wh"]):
            return
        if left["id"] != self.last_id:
            self.start_ts = lo
        self.last_id = right["id"]
        seconds = hi - self.start_ts
        screen = right["screen_state"]
        if seconds >= 90 and seconds > self.longest.get(screen, {}).get("seconds", 0):
            self.longest[screen] = {
                "start_ts": self.start_ts, "end_ts": hi, "seconds": seconds, "watts": right["discharge_w"],
            }


class GaugeCheck:
    """Compare the longest uninterrupted lit interval against the fuel gauge."""

    def __init__(self) -> None:
        self.best: dict | None = None
        self.start_ts = self.start_wh = self.joules = 0.0
        self.last_id: int | None = None

    def add(self, left: Row, right: Row, watts: float) -> None:
        a, b = left["energy_now_wh"], right["energy_now_wh"]
        capacity = left["energy_full_wh"]
        # A recalibrated pack, charging or a missing measurement breaks a span.
        if (not _positive(capacity) or right["energy_full_wh"] != capacity
                or not _number(a) or not _number(b) or not 0 <= b <= a <= capacity):
            return
        if left["id"] != self.last_id:
            self.start_ts = left["ts"]
            self.start_wh = a
            self.joules = 0.0
        self.last_id = right["id"]
        self.joules += (right["ts"] - left["ts"]) * watts
        seconds = right["ts"] - self.start_ts
        # This machine's gauge moves in ~1% steps. Short spans of a step
        # or two are too coarse for an independent comparison.
        wh = self.start_wh - b
        if seconds < STEADY_SECONDS or wh < capacity * 0.05:
            return
        if self.best is None or self.best["seconds"] < seconds:
            self.best = {
                "start_ts": self.start_ts, "end_ts": right["ts"], "seconds": seconds,
                "gauge_wh": wh, "sampled_wh": self.joules / 3600,
                "gauge_w": wh * 3600 / seconds, "sampled_w": self.joules / seconds,
            }


class TaggedWork:
    """Union of explicitly tagged work runs, intersected with valid, unlocked display time."""

    def __init__(self, runs: Iterable[Row], cutoff: float) -> None:
        windows = []
        for run in runs:
            try:
                data = json.loads(run["data_json"])
            except (TypeError, ValueError):
                continue
            start = data.get("started_at") if isinstance(data, dict) else None
            end = run["created_at"]
            # Older benchmarks lack exact starting times. Leave them in run history.
            if _number(start) and max(start, cutoff) < end:
                windows.append((max(start, cutoff), end))
        self.windows: deque[tuple[float, float]] = deque()
        for start, end in sorted(windows):
            if self.windows and self.windows[-1][1] >= start:
                a, b = self.windows.pop()
                start, end = a, max(b, end)
            self.windows.append((start, end))
        self.seconds = sum(end - start for start, end in self.windows)
        self.covered = Energy()

    def add(self, lo: float, hi: float, first: float, last: float) -> None:
        while self.windows and self.windows[0][1] <= lo:
            self.windows.popleft()
        for start, end in self.windows:
            if start >= hi:
                break
            a, b = max(start, lo), min(end, hi)
            mid = (a + b) / 2
            self.covered.add(b - a, first + (last - first) * (mid - lo) / (hi - lo))


class PowerBudget:
    """Estimate whole-system energy separately for each known screen state."""

    def __init__(self, capacity: Row | None, work: TaggedWork, timeline: bool = False):
        full_wh = capacity["energy_full_wh"] if capacity is not None else None
        self.full_wh = full_wh if _positive(full_wh) else None
        limit = _extra(capacity).get("charge_limit_pct") if capacity is not None else None
        self.limit = limit if _number(limit) and 0 < limit <= 100 else None
        self.energy: dict[str, Energy] = defaultdict(Energy)
        self.groups: dict[tuple, Energy] = defaultdict(Energy)
        self.workloads = {"on": Workload(), "off": Workload()}
        self.gauge = GaugeCheck()
        self.repeated = RepeatedReadings()
        self.writers = WriterWatch()
        self.work = work
        self.series: list[dict] | None = [] if timeline else None
        self.best: dict | None = None
        self._window: deque = deque()
        self._joules = 0.0
        self._last: tuple | None = None

    def _steady(self, lo: float, hi: float, first: float, last: float, key: tuple, row_id: int) -> None:
        # Evaluate a fixed-duration window ending at each sample. Reset at
        # every change of condition, unsupported interval or gap.
        if self._last != (lo, key, row_id - 1):
            self._window.clear()
            self._joules = 0.0
        self._last = hi, key, row_id
        self._window.append((lo, hi, first, last))
        self._joules += (hi - lo) * (first + last) / 2
        start = hi - STEADY_SECONDS
        while self._window[0][1] <= start:
            a, b, p, q = self._window.popleft()
            self._joules -= (b - a) * (p + q) / 2
        a, b, p, q = self._window[0]
        if a > start:
            return
        at_start = p + (q - p) * (start - a) / (b - a)
        watts = (self._joules - (start - a) * (p + at_start) / 2) / STEADY_SECONDS
        if self.best is None or watts < self.best["mean_w"]:
            self.best = {"start_ts": start, "end_ts": hi, "mean_w": watts, **_conditions(key)}

    def observe(self, left: Row, right: Row, lo: float, hi: float) -> None:
        a, b = left["ts"], right["ts"]
        seconds = hi - lo
        after = _activity(right)
        data = after.get("interval")
        aligned = (isinstance(data, dict) and data.get("from_ts") == a and lo == a and hi == b
                   and _positive(data.get("seconds")) and abs(data["seconds"] - seconds) <= 1.01)
        # Include AC and unknown display states in the independent process check.
        if aligned and isinstance(data.get("busy_writers"), dict):
            self.writers.add(left, right, data["busy_writers"])

        # Transitions count toward estimated screen time, but a pair spanning
        # a plug or a display switch cannot price either state reliably.
        screen = right["screen_state"]
        if (screen != left["screen_state"] or screen not in self.workloads
                or any(r["status"] != "Discharging" or not _positive(r["discharge_w"])
                       for r in (left, right))):
            return
        w0, w1 = left["discharge_w"], right["discharge_w"]
        first = w0 + (w1 - w0) * (lo - a) / (b - a)
        last = w0 + (w1 - w0) * (hi - a) / (b - a)
        watts = (first + last) / 2
        self.energy[screen].add(seconds, watts)
        self.repeated.add(left, right, lo, hi)
        before = _activity(left)
        if _same_flag(before, after, "locked"):
            self.energy["locked_" + screen].add(seconds, watts)
        elif before.get("locked") is False and after.get("locked") is False:
            self.energy["unlocked_" + screen].add(seconds, watts)
            if screen == "on":
                self.work.add(lo, hi, first, last)
        if left["lid_state"] == right["lid_state"] == "closed":
            self.energy["closed_" + screen].add(seconds, watts)
        if screen == "off":
            if _same_flag(before.get("blocked") or {}, after.get("blocked") or {}, "lid"):
                self.energy["lid_blocked_off"].add(seconds, watts)
        else:
            if lo == a and hi == b:
                self.gauge.add(left, right, watts)
            key = tuple(right[k] for k in CONDITIONS)
            if key == tuple(left[k] for k in CONDITIONS):
                self.groups[key].add(seconds, watts)
                self._steady(lo, hi, first, last, key, right["id"])
            if _same_flag(before, after, "playback"):
                self.energy["playback_on"].add(seconds, watts)
        if _same_flag(before.get("blocked") or {}, after.get("blocked") or {}, "sleep"):
            self.energy["sleep_blocked_" + screen].add(seconds, watts)

        if aligned:
            self.workloads[screen].add(hi, seconds, watts, data)
        if self.series is not None:
            self.series.append({
                "start_ts": lo, "end_ts": hi, "screen": screen,
                "mean_w": watts, "wh": watts * seconds / 3600,
                "profile": right["power_profile"], "brightness_pct": right["brightness_pct"],
                "refresh_hz": right["refresh_hz"], "lid_state": right["lid_state"],
                "playback": after.get("playback"), "capture": after.get("capture"),
                "blocked": after.get("blocked"), "locked": after.get("locked"),
                "activity": data if aligned else None,
            })

    def summary(self) -> dict:
        result = {
            "target_hours": TARGET_HOURS,
            "full_wh": self.full_wh,
            "target_w": self.full_wh / TARGET_HOURS if self.full_wh else None,
            "tagged_work": {"window_sec": self.work.seconds, **self.work.covered.summary(self.full_wh)},
            "screen_on": self.energy["on"].summary(self.full_wh),
            "screen_off": self.energy["off"].summary(self.full_wh),
            "subsets": {k: v.summary(self.full_wh) for k, v in self.energy.items() if k not in {"on", "off"}},
            "screen_on_by_condition": [
                {**_conditions(key), **e.summary(self.full_wh)}
                for key, e in sorted(self.groups.items(), key=lambda item: -item[1].seconds)
            ],
            "lowest_15min": self.best,
            "screen_on_gauge_check": self.gauge.best,
            "longest_repeated_readings": self.repeated.longest,
            "writer_watch": self.writers.summary(),
            "workload": {state: value.summary(self.full_wh) for state, value in self.workloads.items()},
        }
        if self.full_wh and self.limit:
            available = self.full_wh * self.limit / 100
            draw = result["screen_on"]["mean_w"]
            result["charge_limit"] = {
                "pct": self.limit, "wh": available, "target_w": available / TARGET_HOURS,
                "projected_hours": available / draw if draw else None,
            }
        if self.series is not None:
            result["timeline"] = self.series
        return result


CONDITIONS = ("kernel", "power_profile", "lid_state", "brightness_pct", "refresh_hz")


def _conditions(key: tuple) -> dict:
    return dict(zip(CONDITIONS, key))

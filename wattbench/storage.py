"""SQLite persistence for wattbench runs, passive samples, and sleep sessions."""

from __future__ import annotations

import json
import os
import sqlite3
import time
from pathlib import Path
from typing import Any

from .budget import PowerBudget, TaggedWork
from .screen_time import MAX_GAP_SEC, estimate_screen_time


def _system_boot_time(proc_stat: Path = Path("/proc/stat")) -> float | None:
    """Return Linux system boot timestamp (Unix seconds) from /proc/stat btime."""
    try:
        for line in proc_stat.read_text(encoding="utf-8", errors="ignore").splitlines():
            if line.startswith("btime "):
                return float(int(line.split()[1]))
    except (OSError, ValueError, IndexError):
        return None
    return None


def default_db_path() -> Path:
    env_db = os.environ.get("WATTBENCH_DB")
    if env_db:
        return Path(env_db).expanduser()
    xdg = os.environ.get("XDG_DATA_HOME")
    base = Path(xdg).expanduser() if xdg else Path.home() / ".local/share"
    return base / "wattbench/wattbench.db"


SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at REAL NOT NULL,
    label TEXT NOT NULL,
    scenario TEXT NOT NULL,
    notes TEXT,
    kernel TEXT,
    os_version TEXT,
    model TEXT,
    duration_sec REAL,
    samples_count INTEGER,
    median_w REAL,
    mean_w REAL,
    p10_w REAL,
    p90_w REAL,
    energy_full_wh REAL,
    est_hours_full REAL,
    brightness_pct REAL,
    refresh_hz REAL,
    power_profile TEXT,
    wifi_ps INTEGER,
    aspm_policy TEXT,
    irq_per_sec REAL,
    gpu_suspended_pct REAL,
    data_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS samples (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL NOT NULL,
    kernel TEXT,
    status TEXT,
    capacity_pct INTEGER,
    discharge_w REAL,
    net_power_w REAL,
    energy_now_wh REAL,
    energy_full_wh REAL,
    brightness_pct REAL,
    refresh_hz REAL,
    power_profile TEXT,
    max_fan_rpm INTEGER,
    cpu_max_temp_c REAL,
    extra_json TEXT,
    screen_state TEXT NOT NULL DEFAULT 'unknown',
    lid_state TEXT NOT NULL DEFAULT 'unknown',
    monotonic_sec REAL
);

CREATE TABLE IF NOT EXISTS sleep_state (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    pre_ts REAL,
    kernel TEXT,
    mem_sleep TEXT,
    capacity_pct INTEGER,
    energy_wh REAL,
    qcom_stats_json TEXT
);

CREATE TABLE IF NOT EXISTS sleep_sessions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    pre_ts REAL NOT NULL,
    post_ts REAL NOT NULL,
    duration_sec REAL NOT NULL,
    kernel TEXT,
    mem_sleep TEXT,
    cap_pre INTEGER,
    cap_post INTEGER,
    energy_pre_wh REAL,
    energy_post_wh REAL,
    energy_lost_mwh REAL,
    avg_sleep_w REAL,
    pct_per_hour REAL,
    suspicious_short_wake INTEGER NOT NULL DEFAULT 0,
    qcom_delta_json TEXT
);

CREATE INDEX IF NOT EXISTS idx_runs_created ON runs(created_at);
CREATE INDEX IF NOT EXISTS idx_runs_label ON runs(label);
CREATE INDEX IF NOT EXISTS idx_samples_ts ON samples(ts);
CREATE INDEX IF NOT EXISTS idx_sleep_post_ts ON sleep_sessions(post_ts);
"""


class WattbenchStore:
    def __init__(self, db_path: Path | None = None) -> None:
        self.db_path = db_path or default_db_path()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(self.db_path)
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA)
        self._upgrade_samples()

    def _upgrade_samples(self) -> None:
        """Extend old logs without guessing past display states or clock readings."""
        def columns() -> set[str]:
            return {r["name"] for r in self.conn.execute("PRAGMA table_info(samples)")}

        fields = {
            "screen_state": "TEXT NOT NULL DEFAULT 'unknown'",
            "lid_state": "TEXT NOT NULL DEFAULT 'unknown'",
            "monotonic_sec": "REAL",
        }
        if set(fields) <= columns():
            return
        # The timer and an interactive report may open the old DB together.
        with self.conn:
            self.conn.execute("BEGIN IMMEDIATE")
            existing = columns()
            for field, definition in fields.items():
                if field not in existing:
                    self.conn.execute(f"ALTER TABLE samples ADD COLUMN {field} {definition}")

    def close(self) -> None:
        self.conn.close()

    def __enter__(self) -> WattbenchStore:
        return self

    def __exit__(self, *args: object) -> None:
        self.close()

    def save_run(self, run: dict[str, Any]) -> int:
        summary = run["summary"]
        env = run["environment"]
        cur = self.conn.execute(
            """
            INSERT INTO runs (
                created_at, label, scenario, notes, kernel, os_version, model,
                duration_sec, samples_count, median_w, mean_w, p10_w, p90_w,
                energy_full_wh, est_hours_full, brightness_pct, refresh_hz,
                power_profile, wifi_ps, aspm_policy, irq_per_sec, gpu_suspended_pct,
                data_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                run["created_at"],
                run["label"],
                run["scenario"],
                run.get("notes", ""),
                env.get("kernel"),
                env.get("os_version"),
                env.get("model"),
                summary.get("duration_sec"),
                summary.get("samples_count"),
                summary.get("median_w"),
                summary.get("mean_w"),
                summary.get("p10_w"),
                summary.get("p90_w"),
                summary.get("energy_full_wh"),
                summary.get("est_hours_full"),
                env.get("brightness_pct"),
                env.get("refresh_hz"),
                env.get("power_profile"),
                1 if env.get("wifi_power_save") is True else (0 if env.get("wifi_power_save") is False else None),
                env.get("aspm_policy"),
                summary.get("irq_per_sec"),
                summary.get("gpu_suspended_pct"),
                json.dumps(run),
            ),
        )
        self.conn.commit()
        return int(cur.lastrowid)

    def list_runs(self, limit: int = 20) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            """
            SELECT id, created_at, label, scenario, notes, kernel, median_w, mean_w,
                   est_hours_full, brightness_pct, refresh_hz, power_profile,
                   wifi_ps, aspm_policy, irq_per_sec, gpu_suspended_pct, duration_sec
            FROM runs
            ORDER BY created_at DESC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()
        return [dict(r) for r in rows]

    def get_run(self, ref: str) -> dict[str, Any] | None:
        """Resolve a run by numeric ID or most recent matching label."""
        row = None
        if ref.isdigit():
            row = self.conn.execute("SELECT id, data_json FROM runs WHERE id = ?", (int(ref),)).fetchone()
        if row is None:
            row = self.conn.execute(
                "SELECT id, data_json FROM runs WHERE label = ? ORDER BY created_at DESC LIMIT 1",
                (ref,),
            ).fetchone()
        if row is None:
            return None
        data = json.loads(row["data_json"])
        data["id"] = row["id"]
        return data

    def save_sample(self, snap: dict[str, Any]) -> int:
        bat = snap.get("battery", {})
        sys_info = snap.get("system", {})
        disp = snap.get("display", {})
        therm = snap.get("thermals", {})
        extra = {
            "aspm_policy": snap.get("pcie", {}).get("aspm_policy"),
            "wifi": snap.get("wifi", []),
            "gpu_devfreq": snap.get("gpu_devfreq", []),
            "screen_source": disp.get("screen_source"),
            "monitors": [
                {"name": m.get("name"), "dpms": m.get("dpms"), "disabled": m.get("disabled")}
                for m in disp.get("monitors", [])
            ],
        }
        if bat.get("charge_limit_pct") is not None:
            extra["charge_limit_pct"] = bat["charge_limit_pct"]
        if "activity" in snap:
            extra["activity"] = snap["activity"]
        cur = self.conn.execute(
            """
            INSERT INTO samples (
                ts, kernel, status, capacity_pct, discharge_w, net_power_w,
                energy_now_wh, energy_full_wh, brightness_pct, refresh_hz,
                power_profile, max_fan_rpm, cpu_max_temp_c, extra_json,
                screen_state, lid_state, monotonic_sec
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                snap.get("timestamp", time.time()),
                sys_info.get("kernel"),
                bat.get("status"),
                bat.get("capacity_pct"),
                bat.get("discharge_w"),
                bat.get("net_power_w"),
                bat.get("energy_now_wh"),
                bat.get("energy_full_wh"),
                disp.get("backlight_pct"),
                disp.get("primary_refresh_hz"),
                sys_info.get("power_profile"),
                therm.get("max_fan_rpm"),
                therm.get("temps_c", {}).get("cpu_max"),
                json.dumps(extra, separators=(",", ":")),
                disp.get("screen_state") or "unknown",
                disp.get("lid_state") or "unknown",
                snap.get("monotonic_sec"),
            ),
        )
        self.conn.commit()
        return int(cur.lastrowid)

    def _archive_orphaned_sleep_state(self, boot_time: float | None = None) -> bool:
        """Archive an unfinished sleep_state predating boot_time into sleep_sessions."""
        eff_boot = _system_boot_time() if boot_time is None else boot_time
        if eff_boot is None:
            return False
        row = self.conn.execute("SELECT * FROM sleep_state WHERE id = 1").fetchone()
        if not row or row["pre_ts"] is None:
            return False
        pre_ts = float(row["pre_ts"])
        if pre_ts >= eff_boot:
            return False

        mem_sleep = row["mem_sleep"] or "unknown"
        if "(hard-reset)" not in mem_sleep:
            mem_sleep = f"{mem_sleep} (hard-reset)"
        duration_sec = max(0.0, float(eff_boot) - pre_ts)
        self.conn.execute(
            """
            INSERT INTO sleep_sessions (
                pre_ts, post_ts, duration_sec, kernel, mem_sleep,
                cap_pre, cap_post, energy_pre_wh, energy_post_wh,
                energy_lost_mwh, avg_sleep_w, pct_per_hour,
                suspicious_short_wake, qcom_delta_json
            ) VALUES (?, ?, ?, ?, ?, ?, NULL, ?, NULL, NULL, NULL, NULL, 0, '{}')
            """,
            (
                pre_ts,
                float(eff_boot),
                duration_sec,
                row["kernel"],
                mem_sleep,
                row["capacity_pct"],
                row["energy_wh"],
            ),
        )
        self.conn.execute("DELETE FROM sleep_state WHERE id = 1")
        return True

    def record_sleep_pre(self, snap: dict[str, Any], boot_time: float | None = None) -> None:
        self._archive_orphaned_sleep_state(boot_time=boot_time)
        bat = snap.get("battery", {})
        sys_info = snap.get("system", {})
        self.conn.execute(
            """
            INSERT INTO sleep_state (id, pre_ts, kernel, mem_sleep, capacity_pct, energy_wh, qcom_stats_json)
            VALUES (1, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                pre_ts = excluded.pre_ts,
                kernel = excluded.kernel,
                mem_sleep = excluded.mem_sleep,
                capacity_pct = excluded.capacity_pct,
                energy_wh = excluded.energy_wh,
                qcom_stats_json = excluded.qcom_stats_json
            """,
            (
                snap.get("timestamp", time.time()),
                sys_info.get("kernel"),
                sys_info.get("mem_sleep"),
                bat.get("capacity_pct"),
                bat.get("energy_now_wh"),
                json.dumps(snap.get("qcom_stats", {})),
            ),
        )
        self.conn.commit()

    def record_sleep_post(self, snap: dict[str, Any]) -> dict[str, Any] | None:
        row = self.conn.execute("SELECT * FROM sleep_state WHERE id = 1").fetchone()
        if not row or row["pre_ts"] is None:
            return None

        post_ts = snap.get("timestamp", time.time())
        pre_ts = float(row["pre_ts"])
        duration_sec = max(0.0, post_ts - pre_ts)
        bat = snap.get("battery", {})
        energy_pre = row["energy_wh"]
        energy_post = bat.get("energy_now_wh")
        cap_pre = row["capacity_pct"]
        cap_post = bat.get("capacity_pct")

        energy_lost_mwh = None
        avg_sleep_w = None
        if energy_pre is not None and energy_post is not None:
            energy_lost_mwh = round((energy_pre - energy_post) * 1000.0, 2)
            if duration_sec >= 10.0:
                avg_sleep_w = round((energy_pre - energy_post) / (duration_sec / 3600.0), 3)

        pct_per_hour = None
        if cap_pre is not None and cap_post is not None and duration_sec >= 60.0:
            pct_per_hour = round((cap_pre - cap_post) / (duration_sec / 3600.0), 2)

        suspicious = 1 if duration_sec < 120.0 else 0

        qcom_delta = _diff_qcom_stats(
            json.loads(row["qcom_stats_json"] or "{}"),
            snap.get("qcom_stats", {}),
        )

        self.conn.execute(
            """
            INSERT INTO sleep_sessions (
                pre_ts, post_ts, duration_sec, kernel, mem_sleep,
                cap_pre, cap_post, energy_pre_wh, energy_post_wh,
                energy_lost_mwh, avg_sleep_w, pct_per_hour,
                suspicious_short_wake, qcom_delta_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                pre_ts,
                post_ts,
                duration_sec,
                row["kernel"],
                row["mem_sleep"],
                cap_pre,
                cap_post,
                energy_pre,
                energy_post,
                energy_lost_mwh,
                avg_sleep_w,
                pct_per_hour,
                suspicious,
                json.dumps(qcom_delta),
            ),
        )
        self.conn.execute("DELETE FROM sleep_state WHERE id = 1")
        self.conn.commit()
        return {
            "duration_sec": round(duration_sec, 1),
            "energy_lost_mwh": energy_lost_mwh,
            "avg_sleep_w": avg_sleep_w,
            "pct_per_hour": pct_per_hour,
            "suspicious_short_wake": bool(suspicious),
            "qcom_delta": qcom_delta,
        }

    def _latest_discharge(
        self, start: float, end: float, sleeps: list[sqlite3.Row], boot: float | None, pending: float | None,
    ) -> dict[str, Any] | None:
        """Latest sequence of battery readings, including any unobserved time inside it."""
        rows = self.conn.execute(
            """SELECT id, ts, monotonic_sec, kernel, status, screen_state, lid_state,
                      capacity_pct, energy_now_wh, energy_full_wh
               FROM samples WHERE ts BETWEEN ? AND ? ORDER BY ts DESC, id DESC""",
            (start, end),
        )
        series: list[sqlite3.Row] = []
        for row in rows:
            if not series and row["status"] != "Discharging":
                continue
            if row["status"] != "Discharging" or row["energy_now_wh"] is None:
                break
            if series:
                newer = series[-1]
                # Stop on a possible top-up, gauge recalibration or clock correction.
                if (row["id"] + 1 != newer["id"] or row["ts"] >= newer["ts"]
                        or row["energy_now_wh"] < newer["energy_now_wh"]
                        or row["energy_full_wh"] != newer["energy_full_wh"]):
                    break
            series.append(row)
        if len(series) < 2:
            return None
        first, last = series[-1], series[0]
        times = estimate_screen_time(reversed(series), first["ts"], last["ts"], sleeps, boot, pending)
        return {
            "start_ts": first["ts"], "end_ts": last["ts"], "start_pct": first["capacity_pct"],
            "end_pct": last["capacity_pct"], "start_wh": first["energy_now_wh"],
            "end_wh": last["energy_now_wh"], "gauge_drop_wh": first["energy_now_wh"] - last["energy_now_wh"],
            "screen_time": times,
        }

    def query_report(
        self,
        days: int = 30,
        power_profile: str | None = None,
        boot_time: float | None = None,
        *,
        screen_state: str | None = None,
        lid_state: str | None = None,
        minutes: int | None = None,
        timeline: bool = False,
    ) -> dict[str, Any]:
        now = time.time()
        cutoff = now - (minutes * 60.0 if minutes is not None else days * 86400.0)

        sql = """
            SELECT ts, kernel, power_profile, discharge_w, energy_full_wh, brightness_pct, refresh_hz,
                   screen_state, lid_state
            FROM samples
            WHERE ts BETWEEN ? AND ? AND status = 'Discharging' AND discharge_w IS NOT NULL AND discharge_w > 0.05
        """
        params: list[Any] = [cutoff, now]
        if power_profile:
            sql += " AND power_profile = ?"
            params.append(power_profile)
        if screen_state:
            sql += " AND screen_state = ?"
            params.append(screen_state)
        if lid_state:
            sql += " AND lid_state = ?"
            params.append(lid_state)
        sql += " ORDER BY ts ASC"

        sample_rows = self.conn.execute(sql, params).fetchall()

        by_kernel: dict[str, list[dict[str, Any]]] = {}
        by_kp: dict[tuple[str, str], list[dict[str, Any]]] = {}
        for r in sample_rows:
            d = dict(r)
            k = d.get("kernel") or "unknown"
            p = d.get("power_profile") or "unknown"
            by_kernel.setdefault(k, []).append(d)
            by_kp.setdefault((k, p), []).append(d)

        profile_order = {"power-saver": 0, "balanced": 1, "performance": 2}
        awake_by_kernel_profile = [
            {"kernel": k, "power_profile": p, "samples": rows}
            for (k, p), rows in sorted(
                by_kp.items(),
                key=lambda item: (item[0][0], profile_order.get(item[0][1], 99), item[0][1]),
            )
        ]

        # The first screen interval can begin just before the cutoff. A
        # short sleep there invalidates the pair even if it ended before
        # the report window and belongs outside the sleep history.
        sleep_rows = self.conn.execute(
            """
            SELECT * FROM sleep_sessions
            WHERE post_ts BETWEEN ? AND ?
            ORDER BY post_ts DESC
            """,
            (cutoff - MAX_GAP_SEC, now),
        ).fetchall()

        unfinished_sleep = None
        eff_boot = _system_boot_time() if boot_time is None else boot_time
        state_row = self.conn.execute("SELECT * FROM sleep_state WHERE id = 1").fetchone()
        if (
            state_row
            and state_row["pre_ts"] is not None
            and eff_boot is not None
            and float(state_row["pre_ts"]) < eff_boot
            and (float(state_row["pre_ts"]) >= cutoff or eff_boot >= cutoff)
        ):
            pre_ts = float(state_row["pre_ts"])
            unfinished_sleep = {
                "pre_ts": pre_ts,
                "boot_ts": float(eff_boot),
                "elapsed_to_boot_sec": round(max(0.0, float(eff_boot) - pre_ts), 1),
                "kernel": state_row["kernel"],
                "mem_sleep": state_row["mem_sleep"],
                "capacity_pct": state_row["capacity_pct"],
                "energy_wh": state_row["energy_wh"],
            }

        # Duration needs the complete timeline, including charging, missing
        # watt readings and the sample just before the window boundary.
        columns = {r["name"] for r in self.conn.execute("PRAGMA table_info(samples)")}
        extra = "extra_json" if "extra_json" in columns else "NULL AS extra_json"
        energy = "energy_now_wh" if "energy_now_wh" in columns else "NULL AS energy_now_wh"
        capacity = self.conn.execute(
            f"""SELECT energy_full_wh, {extra} FROM samples
            WHERE ts <= ? AND energy_full_wh > 0.05
            ORDER BY ts DESC, id DESC LIMIT 1""",
            (now,),
        ).fetchone()
        work_runs = self.conn.execute(
            "SELECT created_at, data_json FROM runs WHERE scenario = 'work' AND created_at BETWEEN ? AND ?",
            (cutoff, now),
        )
        budget = PowerBudget(capacity, TaggedWork(work_runs, cutoff), timeline=timeline)
        readings = self.conn.execute(
            f"""
            SELECT id, ts, monotonic_sec, kernel, status, screen_state, lid_state,
                   discharge_w, power_profile, brightness_pct, refresh_hz, energy_full_wh, {energy}, {extra}
            FROM samples WHERE ts BETWEEN ? AND ? ORDER BY ts, id
            """,
            (cutoff - MAX_GAP_SEC, now),
        )
        pending = state_row["pre_ts"] if state_row else None
        screen_time = estimate_screen_time(readings, cutoff, now, sleep_rows, eff_boot, pending, observe=budget.observe)
        latest = None
        if {"energy_now_wh", "capacity_pct"} <= columns:
            latest = self._latest_discharge(cutoff, now, sleep_rows, eff_boot, pending)
        runs = [r for r in self.list_runs(limit=15) if cutoff <= r["created_at"] <= now]

        return {
            "days": days if minutes is None else minutes / 1440,
            "minutes": minutes,
            "profile_filter": power_profile,
            "screen_filter": screen_state,
            "lid_filter": lid_state,
            "screen_time": screen_time,
            "latest_discharge": latest,
            "work_budget": budget.summary(),
            "awake_by_kernel": by_kernel,
            "awake_by_kernel_profile": awake_by_kernel_profile,
            "sleep_sessions": [dict(r) for r in sleep_rows if r["post_ts"] >= cutoff],
            "unfinished_sleep": unfinished_sleep,
            "recent_runs": runs,
        }


def _diff_qcom_stats(before: dict[str, Any], after: dict[str, Any]) -> dict[str, Any]:
    if not (before.get("accessible") and after.get("accessible")):
        return {}
    out: dict[str, Any] = {}
    b_stats = before.get("stats", {})
    a_stats = after.get("stats", {})
    for fname, sections in a_stats.items():
        b_sections = b_stats.get(fname, {})
        for sec, metrics in sections.items():
            b_metrics = b_sections.get(sec, {})
            sec_delta: dict[str, int] = {}
            for k, v in metrics.items():
                if k in b_metrics:
                    sec_delta[k] = v - b_metrics[k]
            if sec_delta:
                out.setdefault(fname, {})[sec] = sec_delta
    return out

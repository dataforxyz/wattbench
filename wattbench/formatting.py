"""Terminal and shareable GitHub Markdown formatters for wattbench."""

from __future__ import annotations

import datetime as dt
import statistics
from collections.abc import Iterator
from typing import Any


def _fmt_ts(ts: float | None) -> str:
    if not ts:
        return "-"
    return dt.datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M")


def _fmt(val: Any, suffix: str = "", prec: int = 2) -> str:
    if val is None:
        return "-"
    if isinstance(val, bool):
        return "on" if val else "off"
    if isinstance(val, float):
        return f"{val:.{prec}f}{suffix}"
    return f"{val}{suffix}"


def _fmt_signed(val: float | None, suffix: str = "", prec: int = 2) -> str:
    if val is None:
        return "-"
    sign = "+" if val > 0 else ""
    return f"{sign}{val:.{prec}f}{suffix}"


def _display_power(display: dict[str, Any]) -> str:
    return f"screen={display.get('screen_state', 'unknown')} lid={display.get('lid_state', 'unknown')}"


def format_doctor(result: dict[str, Any], markdown: bool = False) -> str:
    snap = result["snapshot"]
    sys_info = snap["system"]
    bat = snap["battery"]
    disp = snap["display"]
    lines: list[str] = []

    header = f"wattbench doctor — {sys_info.get('model')} ({sys_info.get('kernel')})"
    if markdown:
        lines.append(f"## {header}")
        lines.append("")
        lines.append("| Metric | Value |")
        lines.append("|---|---|")
        lines.append(f"| OS | {sys_info.get('os_pretty')} ({sys_info.get('os_version') or '-'}) |")
        lines.append(f"| Battery | {_fmt(bat.get('capacity_pct'), '%', 0)} ({bat.get('status')}) — {_fmt(bat.get('discharge_w'), ' W')} |")
        lines.append(f"| Full Capacity | {_fmt(bat.get('energy_full_wh'), ' Wh')} (est. {_fmt(bat.get('est_hours_full'), ' h', 1)} at current draw) |")
        lines.append(f"| Display | {_display_power(disp)}, {_fmt(disp.get('primary_refresh_hz'), ' Hz', 0)} @ {_fmt(disp.get('backlight_pct'), '%', 0)} backlight |")
        lines.append(f"| Power Profile | `{sys_info.get('power_profile') or '-'}` |")
        lines.append(f"| PCIe ASPM | `{snap['pcie'].get('aspm_policy') or '-'}` |")
        lines.append(f"| IRQ rate | {_fmt(result.get('irq_delta', {}).get('total_per_sec'), ' /s', 1)} |")
        lines.append("")
        lines.append("### Findings")
        lines.append("")
        lines.append("| Status | Area | Finding | Next Step |")
        lines.append("|---|---|---|---|")
        for f in result["findings"]:
            lines.append(f"| **{f['severity']}** | `{f['area']}` | {f['summary']} | {f['suggestion'] or '-'} |")
    else:
        lines.append(header)
        lines.append("=" * len(header))
        lines.append(
            f"OS:       {sys_info.get('os_pretty')} ({sys_info.get('os_version') or '-'}) | Arch: {sys_info.get('arch')}"
        )
        if bat.get("present"):
            lines.append(
                f"Battery:  {bat.get('status')} {bat.get('capacity_pct')}% | "
                f"Draw: {_fmt(bat.get('discharge_w'), ' W')} | "
                f"Pack: {_fmt(bat.get('energy_now_wh'), ' Wh')} / {_fmt(bat.get('energy_full_wh'), ' Wh')} | "
                f"Est full: {_fmt(bat.get('est_hours_full'), ' h', 1)}"
            )
        lines.append(
            f"Display:  {_display_power(disp)} | {_fmt(disp.get('primary_refresh_hz'), ' Hz', 0)} | "
            f"Backlight: {_fmt(disp.get('backlight_pct'), '%', 0)} | "
            f"Profile: {sys_info.get('power_profile') or '-'} | "
            f"Fan: {snap['thermals'].get('max_fan_rpm', 0)} RPM"
        )
        lines.append("")
        lines.append("Watt Budget (for your actual full capacity):")
        budget_parts = [f"{b['target_hours']}h <= {b['max_avg_watts']:.2f}W" for b in result["watt_budget"]]
        lines.append("  " + (" | ".join(budget_parts) if budget_parts else "Full capacity unavailable."))
        lines.append("")
        lines.append("Findings:")
        for f in result["findings"]:
            tag = f"[{f['severity']:4s}]"
            lines.append(f"  {tag} ({f['area']}) {f['summary']}")
            if f["suggestion"]:
                lines.append(f"         -> {f['suggestion']}")

    if result.get("lifetime_procs"):
        lines.append("")
        lines.append("### Long-Running High-CPU Processes" if markdown else "Long-running high-CPU processes (>5m uptime):")
        for p in result["lifetime_procs"][:6]:
            live = p.get("live_cpu_pct")
            suffix = f" · {live:.1f}% now" if live is not None else ""
            if markdown:
                lines.append(f"- `{p['comm']}` (PID {p['pid']}): **{p['avg_cpu_pct']:.1f}%** avg over {p['uptime_hours']:.1f}h{suffix}")
            else:
                lines.append(f"  {p['comm']:<20s} PID {p['pid']:<8d} avg {p['avg_cpu_pct']:5.1f}% over {p['uptime_hours']:5.1f}h{suffix}")

    if result.get("live_procs"):
        lines.append("")
        lines.append("### Top Live CPU Consumers" if markdown else "Top live CPU consumers (sample window):")
        for p in result["live_procs"][:6]:
            if markdown:
                lines.append(f"- `{p['comm']}` (PID {p['pid']}): {p['cpu_pct']:.1f}%")
            else:
                lines.append(f"  {p['comm']:<20s} PID {p['pid']:<8d} {p['cpu_pct']:5.1f}%")

    if result.get("live_writers"):
        lines.append("")
        lines.append("### Live storage writes (kernel accounting)" if markdown else "Live storage writes (kernel accounting)")
        for p in result["live_writers"][:6]:
            rate = p["write_bytes_per_sec"] / 1e6
            speed = f"{rate:.2f}" if rate >= 0.01 else "<0.01"
            name = f"- `{p['comm']}`" if markdown else f"  {p['comm']:<20s}"
            lines.append(f"{name} (PID {p['pid']}) {speed} MB/s · {p['cpu_pct']:.1f}% CPU")

    if result.get("irq_delta", {}).get("top"):
        tot = result["irq_delta"].get("total_per_sec", 0.0)
        lines.append("")
        lines.append(f"### Interrupts ({tot:.1f}/s)" if markdown else f"Top interrupts ({tot:.1f}/s total):")
        for irq in result["irq_delta"]["top"][:5]:
            if markdown:
                lines.append(f"- IRQ `{irq['irq']}` ({irq['desc']}): {irq['per_sec']:.1f}/s")
            else:
                lines.append(f"  IRQ {irq['irq']:<6s} {irq['per_sec']:7.1f}/s  {irq['desc']}")

    qcom = snap.get("qcom_stats", {})
    if qcom.get("accessible") and qcom.get("stats"):
        key_nodes = ("aosd", "cxsd", "ddr", "apss", "adsp", "cdsp")
        qrows: list[tuple[str, int, float]] = []
        for node in key_nodes:
            sec = qcom["stats"].get(node, {}).get("global") or qcom["stats"].get(node, {}).get(node)
            if sec and "count" in sec and "accumulated_duration" in sec:
                # Qualcomm RPMh sleep stats use the 19.2 MHz XO arch timer
                secs = sec["accumulated_duration"] / 19_200_000.0
                qrows.append((node.upper(), sec["count"], secs))
        if qrows:
            lines.append("")
            lines.append("### Qualcomm RPMh Sleep Stats (since boot)" if markdown else "Qualcomm RPMh Sleep Stats (since boot, 19.2 MHz ticks -> sec):")
            for name, cnt, secs in qrows:
                hrs = secs / 3600.0
                if markdown:
                    lines.append(f"- `{name}`: count={cnt}, accumulated={secs:.1f}s ({hrs:.2f}h)")
                else:
                    lines.append(f"  {name:<8s} count={cnt:<10d} accumulated={secs:10.1f}s ({hrs:5.2f}h)")

    return "\n".join(lines)


def format_run(run: dict[str, Any], markdown: bool = False) -> str:
    s = run["summary"]
    e = run["environment"]
    rid = run.get("id", "?")
    lines: list[str] = []

    title = f"Run #{rid}: {run['label']} ({run['scenario']})"
    if markdown:
        lines.append(f"### {title}")
        lines.append("")
        lines.append("| Metric | Value |")
        lines.append("|---|---|")
        lines.append(f"| Model / Kernel | {e.get('model')} / `{e.get('kernel')}` |")
        lines.append(f"| Duration | {_fmt(s.get('duration_sec'), ' s', 1)} ({s.get('samples_count')} samples) |")
        lines.append(f"| Median / Mean Power | **{_fmt(s.get('median_w'), ' W')}** / {_fmt(s.get('mean_w'), ' W')} (p10={_fmt(s.get('p10_w'), 'W')}, p90={_fmt(s.get('p90_w'), 'W')}) |")
        lines.append(f"| Full battery at median draw | **{_fmt(s.get('est_hours_full'), ' h', 1)}** (on {_fmt(s.get('energy_full_wh'), ' Wh')}) |")
        lines.append(f"| Display at end | {_display_power(e)}, {_fmt(e.get('refresh_hz'), ' Hz', 0)} @ {_fmt(e.get('brightness_pct'), '%', 0)} |")
        lines.append(f"| Profile / Wi-Fi PS / ASPM | `{e.get('power_profile')}` / `{_fmt(e.get('wifi_power_save'))}` / `{e.get('aspm_policy')}` |")
        lines.append(f"| GPU Runtime Suspended | {_fmt(s.get('gpu_suspended_pct'), '%', 1)} |")
        lines.append(f"| Interrupts | {_fmt(s.get('irq_per_sec'), ' /s', 1)} |")
    else:
        lines.append(title)
        lines.append("=" * len(title))
        lines.append(f"System:   {e.get('model')} | Kernel {e.get('kernel')} | {e.get('os_pretty')} {e.get('os_version') or ''}")
        lines.append(
            f"Power:    median {_fmt(s.get('median_w'), ' W')} | mean {_fmt(s.get('mean_w'), ' W')} | "
            f"p10 {_fmt(s.get('p10_w'), ' W')} | p90 {_fmt(s.get('p90_w'), ' W')} | "
            f"full at median {_fmt(s.get('est_hours_full'), ' h', 1)}"
        )
        lines.append(
            f"Config:   {_display_power(e)} at end | {_fmt(e.get('refresh_hz'), ' Hz', 0)} @ {_fmt(e.get('brightness_pct'), '%', 0)} | "
            f"profile={e.get('power_profile')} | wifi_ps={_fmt(e.get('wifi_power_save'))} | "
            f"aspm={e.get('aspm_policy')} | pci_on={e.get('pcie_forced_on_count')}"
        )
        lines.append(
            f"Activity: GPU suspended {_fmt(s.get('gpu_suspended_pct'), '%', 1)} | "
            f"IRQs {_fmt(s.get('irq_per_sec'), '/s', 1)} | "
            f"Fan {e.get('max_fan_rpm')} RPM"
        )

    if run.get("cpuidle_residency"):
        lines.append("")
        lines.append("**CPU Idle Residency:**" if markdown else "CPU Idle Residency:")
        for st in run["cpuidle_residency"]:
            extra = f" ({st['entries_per_sec']:.1f} entries/s)" if st.get("entries_per_sec") is not None else ""
            if markdown:
                lines.append(f"- `{st['name']}`: {st['residency_pct']:.1f}%{extra}")
            else:
                lines.append(f"  {st['name']:<16s} {st['residency_pct']:5.1f}%{extra}")

    if run.get("top_procs"):
        lines.append("")
        lines.append("**Top CPU Consumers:**" if markdown else "Top CPU Consumers:")
        for p in run["top_procs"][:6]:
            if markdown:
                lines.append(f"- `{p['comm']}`: {p['cpu_pct']:.2f}%")
            else:
                lines.append(f"  {p['comm']:<20s} {p['cpu_pct']:6.2f}% ({p['cpu_sec']:.2f}s)")

    if run.get("qcom_delta"):
        lines.append("")
        lines.append("**Qualcomm RPMh Sleep Delta:**" if markdown else "Qualcomm RPMh Sleep Delta:")
        for fname, secs in run["qcom_delta"].items():
            for sec, vals in secs.items():
                kv = ", ".join(f"{k}={v}" for k, v in vals.items())
                lines.append(f"  {fname}/{sec}: {kv}")

    return "\n".join(lines)


def format_run_list(runs: list[dict[str, Any]]) -> str:
    if not runs:
        return "No benchmark runs recorded yet. Run `wattbench bench baseline-idle` to capture one."
    lines = [
        f"{'ID':>3s}  {'Date':<16s}  {'Label':<22s}  {'Scen':<7s}  {'Med W':>6s}  {'Est h':>5s}  {'Hz':>4s}  {'BL%':>4s}  {'Kernel'}"
    ]
    lines.append("-" * 102)
    for r in runs:
        lines.append(
            f"{r['id']:>3d}  {_fmt_ts(r['created_at']):<16s}  {r['label'][:22]:<22s}  "
            f"{(r['scenario'] or '')[:7]:<7s}  {_fmt(r['median_w'], '', 2):>6s}  "
            f"{_fmt(r['est_hours_full'], '', 1):>5s}  {_fmt(r['refresh_hz'], '', 0):>4s}  "
            f"{_fmt(r['brightness_pct'], '', 0):>4s}  {r['kernel'] or '-'}"
        )
    return "\n".join(lines)


def format_diff(diff: dict[str, Any], markdown: bool = False) -> str:
    ra = diff["run_a"]
    rb = diff["run_b"]
    m = diff["metrics"]
    lines: list[str] = []

    title = f"A/B Diff: #{ra['id']} ({ra['label']}) -> #{rb['id']} ({rb['label']})"
    if markdown:
        lines.append(f"### {title}")
        lines.append("")
        lines.append("| Metric | Before | After | Delta |")
        lines.append("|---|---:|---:|---:|")
        mw = m["median_w"]
        pct_str = f" ({_fmt_signed(mw.get('delta_pct'), '%', 1)})" if mw.get("delta_pct") is not None else ""
        lines.append(f"| **Median Power** | {_fmt(mw['before'], ' W')} | {_fmt(mw['after'], ' W')} | **{_fmt_signed(mw['delta'], ' W')}**{pct_str} |")
        eh = m["est_hours_full"]
        lines.append(f"| **Hours at median** | {_fmt(eh['before'], ' h', 1)} | {_fmt(eh['after'], ' h', 1)} | **{_fmt_signed(eh['delta'], ' h', 1)}** |")
        iq = m["irq_per_sec"]
        lines.append(f"| Interrupts | {_fmt(iq['before'], '/s', 1)} | {_fmt(iq['after'], '/s', 1)} | {_fmt_signed(iq['delta'], '/s', 1)} |")
        gp = m["gpu_suspended_pct"]
        lines.append(f"| GPU Suspended | {_fmt(gp['before'], '%', 1)} | {_fmt(gp['after'], '%', 1)} | {_fmt_signed(gp['delta'], '%', 1)} |")
    else:
        lines.append(title)
        lines.append("=" * len(title))
        mw = m["median_w"]
        pct_str = f" ({_fmt_signed(mw.get('delta_pct'), '%', 1)})" if mw.get("delta_pct") is not None else ""
        eh = m["est_hours_full"]
        lines.append(f"Median Power:      {_fmt(mw['before'], ' W'):>8s} -> {_fmt(mw['after'], ' W'):>8s}   ({_fmt_signed(mw['delta'], ' W')}{pct_str})")
        lines.append(f"Hours at median:   {_fmt(eh['before'], ' h', 1):>8s} -> {_fmt(eh['after'], ' h', 1):>8s}   ({_fmt_signed(eh['delta'], ' h', 1)})")
        iq = m["irq_per_sec"]
        lines.append(f"Interrupts/sec:    {_fmt(iq['before'], '/s', 1):>8s} -> {_fmt(iq['after'], '/s', 1):>8s}   ({_fmt_signed(iq['delta'], '/s', 1)})")
        gp = m["gpu_suspended_pct"]
        lines.append(f"GPU Suspended %:   {_fmt(gp['before'], '%', 1):>8s} -> {_fmt(gp['after'], '%', 1):>8s}   ({_fmt_signed(gp['delta'], '%', 1)})")

    if diff["env_changes"]:
        lines.append("")
        lines.append("**Config / Environment Changes:**" if markdown else "Config / Environment Changes:")
        for ch in diff["env_changes"]:
            if markdown:
                lines.append(f"- `{ch['field']}`: `{_fmt(ch['before'])}` -> `{_fmt(ch['after'])}`")
            else:
                lines.append(f"  {ch['field']:<22s} {_fmt(ch['before'])} -> {_fmt(ch['after'])}")

    if diff["cpuidle_diff"]:
        lines.append("")
        lines.append("**CPU Idle Residency Diff:**" if markdown else "CPU Idle Residency Diff:")
        for st in diff["cpuidle_diff"]:
            lines.append(
                f"  {st['state']:<16s} {_fmt(st['before_pct'], '%', 1):>7s} -> {_fmt(st['after_pct'], '%', 1):>7s} ({_fmt_signed(st['delta_pct'], '%', 1)})"
            )

    if diff["proc_diff"]:
        lines.append("")
        lines.append("**Biggest Process CPU Changes:**" if markdown else "Biggest Process CPU Changes:")
        for p in diff["proc_diff"][:6]:
            lines.append(
                f"  {p['comm']:<20s} {p['before_pct']:5.2f}% -> {p['after_pct']:5.2f}% ({_fmt_signed(p['delta_pct'], '%', 2)})"
            )

    return "\n".join(lines)


def _display_groups(groups: list[dict[str, Any]]) -> Iterator[tuple[str, str, str, str, list[dict[str, Any]]]]:
    """Split each kernel/profile without changing the existing JSON group keys."""
    for group in groups:
        states: dict[tuple[str, str], list[dict[str, Any]]] = {}
        for row in group["samples"]:
            key = (row.get("screen_state") or "unknown", row.get("lid_state") or "unknown")
            states.setdefault(key, []).append(row)
        for (screen, lid), rows in sorted(states.items()):
            yield group["kernel"], group["power_profile"], screen, lid, rows


def _duration(seconds: float) -> str:
    if 0 < seconds < 60:
        return "<1m"
    hours, minutes = divmod(round(seconds / 60), 60)
    return f"{hours}h {minutes:02d}m" if hours else f"{minutes}m"


def _screen_time_lines(t: dict[str, float], markdown: bool) -> list[str]:
    header = "Estimated screen time (full window, all profiles)"
    lines = [f"### {header}" if markdown else header]
    prefix = "- " if markdown else "  "
    if t["known_sec"]:
        lines.append(
            f"{prefix}Screen on {_duration(t['on_sec'])} "
            f"({_duration(t['on_while_discharging_sec'])} on battery) · "
            f"Awake with screen off {_duration(t['off_sec'])} "
            f"({_duration(t['off_while_discharging_sec'])} on battery)"
        )
        closed = t["off_lid_closed_while_discharging_sec"]
        if closed:
            lines.append(f"{prefix}Of the screen-off time on battery, {_duration(closed)} had the lid closed.")
        if t["unknown_power_sec"]:
            lines.append(f"{prefix}Battery status unavailable for {_duration(t['unknown_power_sec'])} of screen readings.")
    else:
        lines.append(f"{prefix}Screen-on time unavailable. No consecutive readings with known screen power.")
    lines.append(
        f"{prefix}Screen state known for {_duration(t['known_sec'])} · "
        f"Suspended {_duration(t['suspended_sec'])} · Unknown {_duration(t['unknown_sec'])}"
    )
    return lines


def _timeline_rate(data: dict, key: str) -> str:
    value = data.get(key)
    return f"{value / 1e6:.2f}" if isinstance(value, (int, float)) else "-"


def _timeline_top(data: dict, key: str) -> str:
    values = data.get(key)
    return next(iter(values), "-") if isinstance(values, dict) else "-"


def _budget_lines(budget: dict, markdown: bool) -> list[str]:
    prefix = "- " if markdown else "  "
    title = "20-hour battery budget (whole window, discharging)"
    lines = [f"### {title}" if markdown else title]
    full = budget["full_wh"]
    if full:
        lines.append(f"{prefix}{full:.2f} Wh full · target {budget['target_w']:.2f} W")
    else:
        lines.append(f"{prefix}Full battery capacity unavailable.")
    limit = budget.get("charge_limit")
    if limit and limit["pct"] < 100:
        lines.append(
            f"{prefix}{limit['pct']:.0f}% charge limit · {limit['wh']:.2f} Wh · "
            f"target {limit['target_w']:.2f} W before reserve"
        )
    work = budget["tagged_work"]
    if work["window_sec"]:
        info = f"{_duration(work['seconds'])} on battery, unlocked and lit out of {_duration(work['window_sec'])} tagged"
        if work["mean_w"]:
            info += f" · {work['wh']:.2f} Wh · {work['mean_w']:.2f} W"
            if full and work["seconds"] >= 900:
                info += f" · {work['projected_hours']:.1f}h from full"
                if limit and limit["pct"] < 100:
                    info += f" · {limit['wh'] / work['mean_w']:.1f}h from {limit['pct']:.0f}%"
        lines.append(f"{prefix}Tagged work · {info}")
    else:
        lines.append(f"{prefix}No timed work labels in this window.")
    on = budget["screen_on"]
    if on["seconds"]:
        projection = ""
        if full:
            projection = f" · {on['projected_hours']:.1f}h from full · {on['gap_w']:+.2f} W vs full target"
            if limit and limit["pct"] < 100:
                projection += f" · {limit['projected_hours']:.1f}h from {limit['pct']:.0f}%"
        lines.append(
            f"{prefix}Screen on {_duration(on['seconds'])} · {on['wh']:.2f} Wh · "
            f"{on['mean_w']:.2f} W time-weighted{projection}"
        )
        lines.append(f"{prefix}Screen-on time can include idle use. Plug and display transitions are excluded.")
        if not budget.get("screen_on_gauge_check"):
            lines.append(f"{prefix}Short bursts can skew minute samples. No long gauge comparison yet.")
    else:
        lines.append(f"{prefix}No continuous screen-on draw readings yet.")
    if check := budget.get("screen_on_gauge_check"):
        lines.append(
            f"{prefix}Continuous screen-on check · {_duration(check['seconds'])} · "
            f"gauge {check['gauge_wh']:.2f} Wh ({check['gauge_w']:.2f} W) · "
            f"samples {check['sampled_wh']:.2f} Wh ({check['sampled_w']:.2f} W)"
        )
    best = budget["lowest_15min"]
    if best:
        lines.append(
            f"{prefix}Lowest continuous 15m · {best['mean_w']:.2f} W from {_fmt_ts(best['start_ts'])} · "
            f"{best['power_profile'] or '-'} · {_fmt(best['brightness_pct'], '%', 0)} · "
            f"{_fmt(best['refresh_hz'], ' Hz', 0)}"
        )
    off = budget["screen_off"]
    if off["seconds"]:
        closed = budget["subsets"].get("closed_off")
        detail = f" · {closed['wh']:.2f} Wh with lid closed" if closed else ""
        lines.append(f"{prefix}Awake with screen off {_duration(off['seconds'])} · {off['wh']:.2f} Wh{detail}")
    for screen, repeat in budget.get("longest_repeated_readings", {}).items():
        lines.append(
            f"{prefix}Meter repeated {repeat['watts']:.3f} W and the same energy for "
            f"{_duration(repeat['seconds'])} with screen {screen}. Short estimates may be stale."
        )
    for key, label in (
        ("unlocked_on", "Screen on and unlocked"), ("locked_on", "Screen on and locked"),
        ("closed_on", "Screen on with lid closed"), ("locked_off", "Locked with screen off"),
        ("playback_on", "Playback with screen on"), ("sleep_blocked_off", "Sleep blocked with screen off"),
        ("lid_blocked_off", "Lid handling blocked with screen off"),
    ):
        if entry := budget["subsets"].get(key):
            lines.append(f"{prefix}{label} · {_duration(entry['seconds'])} · {entry['wh']:.2f} Wh · {entry['mean_w']:.2f} W")
    for state, data in budget["workload"].items():
        if not data["seconds"]:
            continue
        stats = data["means"]
        fields = [f"Screen {state} activity over {_duration(data['seconds'])}"]
        for key, unit, factor in (("cpu_cores", " cores", 1), ("gpu_awake_pct", "% GPU awake", 1),
                                  ("irq_s", " IRQ/s", 1), ("disk_write_Bps", " MB/s disk writes", 1e6),
                                  ("wifi_tx_Bps", " MB/s Wi-Fi sent", 1e6)):
            if key in stats:
                fields.append(f"{stats[key] / factor:.2f}{unit}")
        lines.append(prefix + " · ".join(fields))
        for name, label, bands in (
            ("cpu_load", "CPU", (("below_0.25", "<0.25 core"), ("0.25_to_1", "0.25–1 core"), ("at_least_1", "≥1 core"))),
            ("wifi_load", "Wi-Fi RX+TX", (("below_100k", "<0.1 MB/s"), ("100k_to_1M", "0.1–1 MB/s"),
                                         ("at_least_1M", "≥1 MB/s"))),
        ):
            entries = [
                f"{band} · {_duration(item['seconds'])} at {item['mean_w']:.2f} W"
                for key, band in bands if (item := data[name].get(key))
            ]
            if entries:
                lines.append(f"{prefix}System draw by {label} · " + " | ".join(entries))
        if data["cpu_leaders"]:
            top = ", ".join(f"{r['name']} {r['cpu_sec']:.1f}s" for r in data["cpu_leaders"][:4])
            lines.append(f"{prefix}Observed CPU time · {top}")
        if data["unit_leaders"]:
            top = ", ".join(f"{r['name']} {r['cpu_sec']:.1f}s" for r in data["unit_leaders"][:4])
            span = _duration(data["coverage_sec"]["unit_cpu_pct"])
            lines.append(f"{prefix}User groups over {span} (includes child CPU time) · {top}")
        if data["write_leaders"]:
            top = ", ".join(f"{r['name']} {r['bytes'] / 1e6:.1f} MB" for r in data["write_leaders"][:4])
            lines.append(f"{prefix}Observed writes · {top}")
    watch = budget.get("writer_watch")
    if watch and watch["seconds"]:
        lines.extend(["", "### Sustained CPU and writes" if markdown else "Sustained CPU and writes"])
        lines.append(f"{prefix}Visible processes checked over {_duration(watch['seconds'])} · all power sources")
        if not watch["sustained"]:
            lines.append(f"{prefix}No sustained high writers observed.")
        for row in watch["sustained"]:
            lines.append(
                f"{prefix}{row['name']} · {_duration(row['seconds'])} from {_fmt_ts(row['start_ts'])} · "
                f"{row['bytes'] / 1e6:.0f} MB · check for expected builds, sync or retries"
            )
    if "timeline" in budget:
        lines.extend(["", "### Battery intervals" if markdown else "Battery intervals"])
        if markdown:
            lines.extend(["| Ending | Screen | W | Cores | GPU awake | Wi-Fi TX MB/s | Disk write MB/s | CPU leader | Write leader |",
                          "|---|---|---:|---:|---:|---:|---:|---|---|"])
        else:
            lines.append("Ending            Screen     W   Cores   GPU awake   Wi-Fi TX   Disk write   CPU leader / Write leader")
        for row in budget["timeline"]:
            data = row["activity"] or {}
            values = [_fmt_ts(row["end_ts"]), row["screen"], f"{row['mean_w']:.2f}", _fmt(data.get("cpu_cores")),
                      _fmt(data.get("gpu_awake_pct"), "%", 1), _timeline_rate(data, "wifi_tx_Bps"), _timeline_rate(data, "disk_write_Bps"),
                      _timeline_top(data, "cpu_pct"), _timeline_top(data, "writes_Bps")]
            if markdown:
                lines.append("| " + " | ".join(values) + " |")
            else:
                lines.append("  ".join(s.ljust(w) for s, w in zip(values[:7], [16, 5, 5, 6, 10, 9, 11]))
                             + "  " + " / ".join(values[7:]))
    return lines


def format_report(rep: dict[str, Any], markdown: bool = False) -> str:
    days = rep["days"]
    filters = [
        f"{name}={rep[name + '_filter']}"
        for name in ("profile", "screen", "lid") if rep.get(name + "_filter")
    ]
    lines: list[str] = []
    suffix = f" ({', '.join(filters)})" if filters else ""
    window = f"{rep['minutes']}-minute" if rep.get("minutes") else f"{days}-day"
    title = f"wattbench {window} report{suffix}"
    lines.append(f"## {title}" if markdown else f"{title}\n" + "=" * len(title))

    if "screen_time" in rep:
        lines.append("")
        lines.extend(_screen_time_lines(rep["screen_time"], markdown))

    if span := rep.get("latest_discharge"):
        title = "Latest battery stretch in this window"
        prefix = "- " if markdown else "  "
        lines.extend(["", f"### {title}" if markdown else title])
        times = span["screen_time"]
        lines.append(
            f"{prefix}{_fmt_ts(span['start_ts'])} → {_fmt_ts(span['end_ts'])} · "
            f"{_fmt(span['start_pct'], '%', 0)} → {_fmt(span['end_pct'], '%', 0)} · "
            f"gauge drop {span['gauge_drop_wh']:.2f} Wh"
        )
        lit = _duration(times["on_sec"]) if times["known_sec"] else "unavailable"
        off = _duration(times["off_sec"]) if times["known_sec"] else "unavailable"
        lines.append(
            f"{prefix}Elapsed {_duration(times['window_sec'])} · Screen on {lit} · Awake screen off {off} · "
            f"Suspended {_duration(times['suspended_sec'])} · Unknown {_duration(times['unknown_sec'])}"
        )

    if "work_budget" in rep:
        lines.append("")
        lines.extend(_budget_lines(rep["work_budget"], markdown))

    awake_kp = rep.get("awake_by_kernel_profile")
    if awake_kp is None:
        awake_kp = [
            {"kernel": kernel, "power_profile": "all", "samples": rows}
            for kernel, rows in rep.get("awake_by_kernel", {}).items()
        ]

    lines.append("")
    header = "Awake Power by Kernel, Profile, Screen and Lid (passive samples)"
    lines.append(f"### {header}" if markdown else f"{header}:")
    if not awake_kp:
        if filters:
            lines.append("  No passive battery samples match these filters.")
        else:
            lines.append("  No discharging power readings in this window.")
    else:
        if markdown:
            lines.append("| Kernel | Profile | Screen | Lid | Samples | Median W | Mean W | p90 W | Hours at Mean |")
            lines.append("|---|---|---|---|---:|---:|---:|---:|---:|")
        for kernel, profile, screen, lid, rows in _display_groups(awake_kp):
            ws = sorted(r["discharge_w"] for r in rows)
            med = statistics.median(ws)
            avg = statistics.fmean(ws)
            p90 = ws[min(len(ws) - 1, int(len(ws) * 0.9))]
            full_whs = [r["energy_full_wh"] for r in rows if r["energy_full_wh"]]
            est_h = (statistics.median(full_whs) / avg) if full_whs and avg > 0.05 else None
            if markdown:
                lines.append(
                    f"| `{kernel}` | `{profile}` | {screen} | {lid} | {len(ws)} | {med:.2f} W | {avg:.2f} W | {p90:.2f} W | {_fmt(est_h, ' h', 1)} |"
                )
            else:
                lines.append(
                    f"  {kernel:<24s} {profile:<12s} screen={screen:<7s} lid={lid:<7s} "
                    f"n={len(ws):<5d} med={med:5.2f}W  mean={avg:5.2f}W  p90={p90:5.2f}W  hours@mean={_fmt(est_h, 'h', 1)}"
                )

    sleeps = rep["sleep_sessions"]
    unfinished = rep.get("unfinished_sleep")
    lines.append("")
    lines.append("### Suspend Drain Sessions" if markdown else "Suspend Drain Sessions:")
    if unfinished:
        elapsed_h = unfinished["elapsed_to_boot_sec"] / 3600.0
        if markdown:
            lines.append(
                f"> **WARNING:** Unfinished sleep from `{_fmt_ts(unfinished['pre_ts'])}` "
                f"(`{unfinished.get('kernel') or '-'}`, `{unfinished.get('mem_sleep') or '-'}`, "
                f"{_fmt(unfinished.get('capacity_pct'), '%', 0)} / {_fmt(unfinished.get('energy_wh'), ' Wh')}) "
                f"— predates current boot `{_fmt_ts(unfinished['boot_ts'])}` ({elapsed_h:.2f}h gap; likely mid-sleep hard reset)."
            )
            lines.append("")
        else:
            lines.append(
                f"  [WARN] Unfinished sleep from {_fmt_ts(unfinished['pre_ts'])} "
                f"({unfinished.get('kernel') or '-'}, {unfinished.get('mem_sleep') or '-'}, "
                f"{_fmt(unfinished.get('capacity_pct'), '%', 0)} / {_fmt(unfinished.get('energy_wh'), ' Wh')}) "
                f"— predates current boot {_fmt_ts(unfinished['boot_ts'])} ({elapsed_h:.2f}h gap; likely mid-sleep hard reset!)"
            )
    if not sleeps:
        if not unfinished:
            lines.append("  No completed suspend sessions in this window.")
    else:
        short_wakes = sum(1 for s in sleeps if s["suspicious_short_wake"])
        hard_resets = sum(1 for s in sleeps if "(hard-reset)" in (s.get("mem_sleep") or ""))
        valid_w = [s["avg_sleep_w"] for s in sleeps if s["avg_sleep_w"] is not None and not s["suspicious_short_wake"]]
        hr_str = f", hard resets: {hard_resets}" if hard_resets else ""
        if valid_w:
            lines.append(
                f"  Sessions: {len(sleeps)} (short wakes <2m: {short_wakes}{hr_str}) | "
                f"Median sleep draw: {statistics.median(valid_w):.3f} W"
            )
        else:
            lines.append(f"  Sessions: {len(sleeps)} (short wakes <2m: {short_wakes}{hr_str})")
        for s in sleeps[:8]:
            hrs = s["duration_sec"] / 3600.0
            if "(hard-reset)" in (s.get("mem_sleep") or ""):
                lines.append(
                    f"  {_fmt_ts(s['pre_ts'])} -> {_fmt_ts(s['post_ts'])}  {hrs:5.2f}h ({s['mem_sleep']})  "
                    f"pre {_fmt(s['cap_pre'], '%', 0)} / {_fmt(s['energy_pre_wh'], ' Wh')}  [HARD RESET!]"
                )
                continue
            flag = " [SHORT WAKE!]" if s["suspicious_short_wake"] else ""
            q_str = ""
            if s.get("qcom_delta_json") and s["duration_sec"] > 0:
                import json
                try:
                    qd = json.loads(s["qcom_delta_json"])
                    parts = []
                    for node in ("aosd", "cxsd", "ddr"):
                        dsec = qd.get(node, {}).get("global") or qd.get(node, {}).get(node)
                        if dsec and "accumulated_duration" in dsec:
                            pct = min(100.0, (dsec["accumulated_duration"] / 19_200_000.0 / s["duration_sec"]) * 100.0)
                            parts.append(f"{node.upper()}={pct:.0f}%")
                    if parts:
                        q_str = "  [" + " ".join(parts) + "]"
                except (ValueError, TypeError):
                    pass
            lines.append(
                f"  {_fmt_ts(s['post_ts'])}  {hrs:5.2f}h ({s['mem_sleep'] or '-'})  "
                f"lost {_fmt(s['energy_lost_mwh'], ' mWh', 0)}  "
                f"{_fmt(s['avg_sleep_w'], ' W', 3)}  {_fmt(s['pct_per_hour'], '%/h', 2)}{q_str}{flag}"
            )

    if rep["recent_runs"]:
        lines.append("")
        lines.append("### Recent Benchmarks" if markdown else "Recent Benchmarks")
        lines.append(format_run_list(rep["recent_runs"]))
    return "\n".join(lines)

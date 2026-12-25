"""Command-line interface for wattbench."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import __version__
from .activity import collect_activity
from .bench import diff_runs, run_benchmark
from .collectors import collect_passive_snapshot, collect_sleep_snapshot, collect_snapshot
from .doctor import run_doctor
from .formatting import format_diff, format_doctor, format_report, format_run, format_run_list
from .storage import WattbenchStore


def _build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="wattbench",
        description="Linux laptop power diagnostic, A/B benchmark, and regression tracking harness.",
    )
    p.add_argument("--version", action="version", version=f"wattbench {__version__}")
    p.add_argument("--db", type=Path, default=None, help="Path to SQLite database (default: ~/.local/share/wattbench/wattbench.db)")
    p.add_argument("--battery", type=str, default=None, help="Specific battery name under /sys/class/power_supply/")

    sub = p.add_subparsers(dest="command", required=True)

    # doctor
    p_doc = sub.add_parser("doctor", help="Audit active power leaks, runtime PM, display, Wi-Fi, and runaway processes")
    p_doc.add_argument("--window", type=float, default=2.0, help="Live CPU, write and IRQ sampling window in seconds (default: 2.0)")
    p_doc.add_argument("--markdown", action="store_true", help="Output GitHub-ready Markdown")
    p_doc.add_argument("--json", action="store_true", help="Output raw JSON")

    # snapshot
    p_snap = sub.add_parser("snapshot", help="Print raw JSON hardware telemetry snapshot")
    p_snap.add_argument("--pretty", action="store_true", help="Pretty-print JSON")

    # bench
    p_bench = sub.add_parser("bench", help="Run a timed power benchmark and save to SQLite")
    p_bench.add_argument("label", help="Short label for this run (e.g., baseline-120hz, wifi-ps-on, 60hz-idle)")
    p_bench.add_argument("--scenario", default="idle", choices=["idle", "video", "browsing", "work", "custom"], help="Scenario tag")
    p_bench.add_argument("--duration", type=float, default=60.0, help="Benchmark duration in seconds (default: 60)")
    p_bench.add_argument("--interval", type=float, default=2.0, help="Sample interval in seconds (default: 2)")
    p_bench.add_argument("--notes", default="", help="Optional notes about what changed in this run")
    p_bench.add_argument("--allow-ac", action="store_true", help="Allow running while plugged into AC")
    p_bench.add_argument("--markdown", action="store_true", help="Output GitHub-ready Markdown")
    p_bench.add_argument("--json", action="store_true", help="Output raw JSON")
    p_bench.add_argument("--quiet", action="store_true", help="Suppress live progress line on stderr")

    # list
    p_list = sub.add_parser("list", help="List saved benchmark runs")
    p_list.add_argument("--limit", type=int, default=20, help="Number of runs to show")
    p_list.add_argument("--json", action="store_true", help="Output raw JSON")

    # diff
    p_diff = sub.add_parser("diff", help="A/B compare two saved benchmark runs (by ID or label)")
    p_diff.add_argument("run_a", help="Baseline run ID or label")
    p_diff.add_argument("run_b", help="Candidate run ID or label")
    p_diff.add_argument("--markdown", action="store_true", help="Output GitHub-ready Markdown")
    p_diff.add_argument("--json", action="store_true", help="Output raw JSON")

    # sample
    p_samp = sub.add_parser("sample", help="Record one lightweight telemetry sample to SQLite (for systemd timer)")
    p_samp.add_argument("--quiet", action="store_true", help="Suppress stdout confirmation")

    # sleep-hook
    p_sleep = sub.add_parser("sleep-hook", help="Record pre-suspend / post-resume battery and qcom_stats delta")
    p_sleep.add_argument("phase", choices=["pre", "post"], help="Suspend hook phase")

    # report
    p_rep = sub.add_parser("report", help="Summarize screen time, awake power, suspend drain and benchmarks")
    window = p_rep.add_mutually_exclusive_group()
    window.add_argument("--days", type=int, default=30, help="Rolling lookback window in days (default: 30)")
    window.add_argument("--minutes", type=int, help="Rolling lookback window in minutes for a work session")
    p_rep.add_argument("--timeline", action="store_true", help="Include the battery intervals with known display state and system power")
    p_rep.add_argument("--profile", type=str, default=None, help="Filter awake power samples by power profile (e.g. power-saver, balanced, performance)")
    p_rep.add_argument("--screen", choices=["on", "off", "unknown"], help="Filter awake samples by display power")
    p_rep.add_argument("--lid", choices=["open", "closed", "unknown"], help="Filter awake samples by lid position")
    p_rep.add_argument("--markdown", action="store_true", help="Output GitHub-ready Markdown")
    p_rep.add_argument("--json", action="store_true", help="Output raw JSON")

    return p


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)

    if args.command == "doctor":
        res = run_doctor(sample_window_sec=args.window, battery_name=args.battery)
        if args.json:
            print(json.dumps(res, indent=2))
        else:
            print(format_doctor(res, markdown=args.markdown))
        return 0

    if args.command == "snapshot":
        snap = collect_snapshot(battery_name=args.battery)
        print(json.dumps(snap, indent=2 if args.pretty else None))
        return 0

    if args.command == "bench":
        def on_progress(step: int, total: int, watts: float | None) -> None:
            if not args.quiet and sys.stderr.isatty():
                w_str = f"{watts:.2f} W" if watts is not None else "-"
                sys.stderr.write(f"\rSampling [{step}/{total}] live draw: {w_str}   ")
                sys.stderr.flush()

        try:
            run = run_benchmark(
                label=args.label,
                scenario=args.scenario,
                duration_sec=args.duration,
                interval_sec=args.interval,
                notes=args.notes,
                allow_ac=args.allow_ac,
                battery_name=args.battery,
                progress_cb=on_progress,
            )
        except RuntimeError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 2

        if not args.quiet and sys.stderr.isatty():
            sys.stderr.write("\r" + " " * 50 + "\r")
            sys.stderr.flush()

        with WattbenchStore(args.db) as store:
            run_id = store.save_run(run)
        run["id"] = run_id

        if args.json:
            print(json.dumps(run, indent=2))
        else:
            print(format_run(run, markdown=args.markdown))
        return 0

    if args.command == "list":
        with WattbenchStore(args.db) as store:
            runs = store.list_runs(limit=args.limit)
        if args.json:
            print(json.dumps(runs, indent=2))
        else:
            print(format_run_list(runs))
        return 0

    if args.command == "diff":
        with WattbenchStore(args.db) as store:
            ra = store.get_run(args.run_a)
            rb = store.get_run(args.run_b)
        if ra is None:
            print(f"error: run '{args.run_a}' not found", file=sys.stderr)
            return 1
        if rb is None:
            print(f"error: run '{args.run_b}' not found", file=sys.stderr)
            return 1
        d = diff_runs(ra, rb)
        if args.json:
            print(json.dumps(d, indent=2))
        else:
            print(format_diff(d, markdown=args.markdown))
        return 0

    if args.command == "sample":
        snap = collect_passive_snapshot(battery_name=args.battery)
        with WattbenchStore(args.db) as store:
            snap["activity"] = collect_activity(snap, store.db_path)
            sid = store.save_sample(snap)
        if not args.quiet:
            bat = snap.get("battery", {})
            disp = snap.get("display", {})
            print(
                f"sample #{sid}: {bat.get('status')} {bat.get('capacity_pct')}% {bat.get('discharge_w')} W "
                f"screen={disp.get('screen_state', 'unknown')} lid={disp.get('lid_state', 'unknown')}"
            )
        return 0

    if args.command == "sleep-hook":
        snap = collect_sleep_snapshot(battery_name=args.battery)
        with WattbenchStore(args.db) as store:
            if args.phase == "pre":
                store.record_sleep_pre(snap)
            else:
                res = store.record_sleep_post(snap)
                if res:
                    print(json.dumps(res))
        return 0

    if args.command == "report":
        if args.days < 1:
            parser.error("--days must be positive")
        if args.minutes is not None and args.minutes < 1:
            parser.error("--minutes must be positive")
        with WattbenchStore(args.db) as store:
            rep = store.query_report(
                days=args.days, power_profile=args.profile, screen_state=args.screen, lid_state=args.lid,
                minutes=args.minutes, timeline=args.timeline,
            )
        if args.json:
            print(json.dumps(rep, indent=2))
        else:
            print(format_report(rep, markdown=args.markdown))
        return 0

    return 1

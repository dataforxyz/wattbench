# wattbench

A zero-dependency Linux laptop power diagnostic, A/B benchmark, and regression-tracking harness — **plus a public, hardware-measured power-tuning & upstreaming log for the Microsoft Surface Laptop 7 (`x1e80100` / ARM64) on Omarchy Linux**.

Plenty of bar widgets plot live watts; `wattbench` answers **why** your laptop uses those watts and **whether a tweak or kernel update actually moved the needle**.

---

## Project Goals

1. **Match or beat Windows battery life on Linux ARM64** — chasing **15–20 hours of real daily work** (`~2.8–3.5 W` awake) and **`< 0.23 W` deep sleep** (`CXSD` / `AOSD` collapse) without stripping away features or degrading how the laptop is actually used.
2. **Measure everything honestly** — every tweak, kernel bump, and regression is A/B tested with fixed brightness/refresh/workload, logged with exact file paths and rollback steps, and documented even when an experiment fails or gets rolled back.
3. **Upstream the real fixes** — instead of keeping fragile local hacks, root-cause kernel, firmware, compositor, and app power bugs and submit thoroughly reviewed PRs upstream so every Omarchy / Snapdragon X Linux user benefits.

---

## Follow Along — Documentation Index

| Document | What's inside |
|---|---|
| **[docs/SL7-TUNING-LOG.md](docs/SL7-TUNING-LOG.md)** | Chronological changelog of all applied local optimizations, measured watt deltas, exact config files, and one-line rollback commands. |
| **[docs/UPSTREAM-TRACKER.md](docs/UPSTREAM-TRACKER.md)** | Live status tracker of every upstream PR & issue we have filed (merged, open, and investigated/dropped candidates). |
| **[docs/EXPERIMENTS-AND-FINDINGS.md](docs/EXPERIMENTS-AND-FINDINGS.md)** | Deep-dive technical investigations, ruled-out hypotheses, safety warnings (eDP PSR1 wake regression, `CXSD` deep-sleep hard-reset + `prevent_cx_collapse=1` fix, Electron `WaylandExternalBeginFrameSource` freeze), and active bug hunts. |

---

## Test Machine Specs

| Component | Details |
|---|---|
| **Laptop** | Microsoft Surface Laptop 7 (13.8-inch, DT `microsoft,romulus13`) |
| **SoC** | Qualcomm Snapdragon X Plus 10-core (`X1P-64-100` / `qcom,x1e80100`) |
| **Memory** | 32 GB LPDDR5x (`30 GiB` usable) |
| **Battery** | `55.4–55.69 Wh` design/full-charge pack (`qcom-battmgr-bat`) |
| **Display** | LG `LP138WTA_MP17` (`LGD 0x0780`), 2304×1536 @ 60/120 Hz eDP (`DPCD 0x70 = 0x01` PSR1 capable) |
| **Touchscreen** | I²C8 HID (`8-0034`, `1FD2:3001`, `i2c_hid_of`) *(DT also lists SPI `spi1.0`)* |
| **NVMe SSD** | 1 TB Samsung PM9B1 (`MZ9L41T0HBLB-00BMV-SAMSUNG`, FW `HXC75M0Q`; `PS3 = 50 mW / 1.8 ms`, `PS4 = 5 mW / 19.0 ms`) |
| **Wi-Fi / BT** | Qualcomm FastConnect 7800 (`WCN7850`, `ath12k_wifi7_pci` on `1c08000.pcie`) |
| **Front Camera** | OmniVision `OV02C10` (`libcamera` SoftISP → `v4l2-relayd` `/dev/video50`) |
| **BIOS** | `175.361.235` (`08/05/2026`) |
| **OS / Channel** | Omarchy Linux (`edge`, `omarchy-dev 4.6.0.r9555`, `microsoft-surface-laptop-7-support 1-7`) |
| **Kernel** | `linux-omarchy-aarch64 7.3.8-26-omarchy` (baseline started on `7.3.6-47-omarchy`) |

---

## Current Scoreboard

| Milestone | Median Draw | Implied Full Battery | Highlights |
|---|---:|---:|---|
| **Day 1 Start** (`#4`, 120 Hz, 40% BL) | `6.89 W` | `8.0 h` | 120 Hz, PCIe PM on, 300/s PCIe IRQ bug, T3 blur, zombie Steam |
| **Day 1 End** (`#10`, 60 Hz, 40% BL) | `5.00 W` (`p10 4.46 W`) | `11.1 h` | 60 Hz on Power Saver, PCIe PM auto, PCIe IRQ mask fixed, app cleanup |
| **Day 3 Active Media+Work** (`#16`, 55% BL, `7.3.6`) | `6.22 W` (`p10 5.37 W`) | `8.9 h` | Event-driven bar widgets (47 → 0.25 forks/s) + `sl7-hold.py` POLLIN fix |
| **Day 4 Active Work (No PSR, `7.3.8-26`, 55% BL)** (`#18`) | **`4.48 W`** (`p10 4.05 W`) | **`12.4 h`** | Matched to `#16`: **`-1.74 W`**, `GPU_susp 92.3%`, `cpu-sleep-0 93.3%`, Dark Reader off |
| **Day 4 Static Floor w/ PSR1** *(rolled back — see findings)* | `2.383 W` (15% BL, 60 Hz) | `23.4 h` | Historical PSR peak (`DPU_susp 98.4%`, `GPU_susp 99.1%`); rolled back after overnight wake black screen |
| **Deep Sleep (`deep`) — CXSD Hard-Reset Mitigated** | **`qcom_aoss.prevent_cx_collapse=1`** (overnight W TBD; prior baseline `0.383 W`) | — | Fixing `wattbench` `hwmon` wakeup unlocked `100.00% CXSD`/`AOSD` & cleared `regcache.c:530` WARN, but unblocked `CXSD` caused 37–58 min SoC hard-resets (empty `pstore`, matching `omarchy#21444`). Mitigated with `prevent_cx_collapse=1` (`~99.96%` DDR collapse preserved). |

---

## What's in This Repo

```text
wattbench/
├── wattbench/                   # Zero-dependency Python 3.11+ CLI & SQLite logger
├── scripts/                     # Hook installer + helper scripts (e.g. omarchy-power-refresh)
├── systemd/                     # User passive sampling timer + root systemd-sleep hook
├── tests/                       # Unit tests for wattbench parsing & diffing
└── docs/
    ├── SL7-TUNING-LOG.md        # Applied local tuning changelog + rollback commands
    ├── UPSTREAM-TRACKER.md      # Merged, open, and dropped upstream PRs & issues
    └── EXPERIMENTS-AND-FINDINGS.md  # Deep dives, regressions, and ruled-out hypotheses
```

## Planned Additions

- **Deep-sleep stability & overnight watt measurement:** Verify clean overnight deep sleep on `microsoft,romulus13` with `qcom_aoss.prevent_cx_collapse=1` (`~99.96%` DDR collapse, zero mid-sleep hard-resets) and upstream the SL7 boot parameter if verified.
- **Safe eDP PSR1 wake fix:** Capture `DPCD 0x107/0x170/0x2006/0x2008` on a one-shot test boot to isolate the `LGD 0x0780` `enc40 timeout pending` black-screen wake bug and re-enable 20+ hour idle safely.
- **`7.3.8-26` audio resume `WARNING` & Wi-Fi PCIe L2 timeout fixes:** Root-cause and upstream fixes for the PR `#6255` `regcache_sync_region` resume warning and `1c08000.pcie` `LTSSM: 0x11` L2 timeout.
- **Browser & hardware video decode comparisons:** Matched same-page / video battery A/B across Firefox, Chromium, and Ardia (with Qualcomm Iris V4L2 decode enabled).
- **Live upstream status updates:** Keep `docs/UPSTREAM-TRACKER.md` updated as open PRs are reviewed, merged, and shipped in Omarchy releases.

---

## `wattbench` CLI Features

- **`wattbench doctor`** — One-command power audit: battery watt budget (8h / 10h / 12h / 15h / 20h targets), display refresh/VRR/backlight, Wi-Fi power save, PCIe ASPM & per-device runtime PM, GPU runtime suspend %, CPU idle states, Qualcomm RPMh sleep stats (`qcom_stats` when run with root), hardware video decoders (`Iris`), live IRQ/sec, and long-running CPU leaks.
- **`wattbench bench <label>`** — Controlled timed battery benchmarks (`idle`, `video`, `browsing`, `work`, `custom`) storing median/mean/p10/p90 watts, implied full-charge hours, CPU idle residency %, GPU runtime-suspend %, top CPU processes, top IRQs, and full environment fingerprint in SQLite.
- **`wattbench diff <a> <b>`** — Clean A/B comparison between any two runs with `--markdown` output ready to paste into GitHub issues/PRs.
- **`wattbench sample` + `wattbench sleep-hook`** — Lightweight systemd timer (passive awake tracking per kernel) and `systemd-sleep` hook (overnight suspend drain in `W` and `%/hr`, Qualcomm `AOSD`/`CXSD`/`DDR` deltas, and spontaneous wake-loop detection).
- **`wattbench report`** — Estimated screen time, a 20-hour power budget from the latest full capacity and charge limit, workload and energy breakdowns, suspend history and benchmarks.

## Quickstart

Requires Python 3.11+ (standard library only, no third-party packages).

```bash
git clone https://github.com/dataforxyz/wattbench.git
cd wattbench

# Install user CLI (~/.local/bin/wattbench) + 60s passive logger timer
chmod +x scripts/install-hooks.sh
./scripts/install-hooks.sh
```

Or run directly from the checkout:

```bash
python3 -m wattbench doctor
```

## Typical Tuning Workflow

1. **Audit current leaks:**
   ```bash
   wattbench doctor
   # Include Qualcomm /sys/kernel/debug/qcom_stats (AOSD/CXSD/DDR) with sudo:
   sudo wattbench doctor
   ```

   For a suspected retry loop, use `wattbench doctor --window 30`. Compare
   lifetime CPU with current use and check the live writers. Rates use
   Linux `/proc/<pid>/io` counters for processes visible at both ends of
   the window. These measure writes attributed to an app, which can differ
   from physical SSD traffic. Backups and builds can also produce bursts.
   The passive logger also saves bounded summaries of the busiest processes.

2. **Capture a clean baseline on battery** (fixed brightness, clean workspace):
   ```bash
   wattbench bench baseline-120hz --scenario idle --duration 120
   ```

3. **Change ONE thing** and re-run:
   ```bash
   wattbench bench test-60hz --scenario idle --duration 120 --notes "eDP at 60Hz"
   ```

4. **Diff the runs (or export Markdown to share):**
   ```bash
   wattbench diff baseline-120hz test-60hz
   wattbench diff baseline-120hz test-60hz --markdown
   ```

5. **Track trends across kernel updates & overnight suspend:**
   ```bash
   wattbench report --days 30
   wattbench report --days 1
   wattbench report --days 7 --profile power-saver --screen on --lid open
   wattbench report --days 7 --screen off --lid closed
   wattbench report --minutes 60 --timeline
   ```

### Screen power and lid position

Each passive sample records `screen_state` (`on`, `off`, `unknown`) and
`lid_state` (`open`, `closed`, `unknown`) independently. A closed laptop can
still drive an external monitor. A screen can be off while the brightness
setting remains at 60%. A powered screen can also be locked or idle.

Wattbench reads Hyprland's display power management (DPMS) state and falls
back to connected DRM outputs if Hyprland is unavailable. Any powered
display counts as on. Off requires every reported physical output to be
off or disabled. The logger keeps the source and individual output states
in `samples.extra_json`. Lid position comes from ACPI or a lid switch
tracked by systemd-logind. Unavailable readings and older samples appear
as `unknown`.

### What the minute logger records

The existing timer reads counters once per tick. It adds no polling loop
or root service. The `activity` field in `samples.extra_json` records
whether ALSA playback or capture is running and whether logind reports
sleep, idle or lid handling blocked. On Omarchy, a read-only call to
`omarchy-shell lock isLocked` records a lock boolean. No input or
authentication events are collected. Missing sensors stay unknown.

The `interval` inside `activity` covers the time since the preceding
sample. It includes CPU cores in use, interrupts, context switches,
process starts, idle entries, deepest CPU idle residency, GPU runtime
active percentage, physical disk throughput and Wi-Fi traffic. Tailscale
traffic is shown separately because it can also cross the Wi-Fi interface.
GPU runtime activity is the time the device was awake. Neither this nor
CPU usage measures the watts of an individual application.

The logger keeps up to five CPU leaders and four write leaders by short
process name, aggregated across matching names. 100% CPU is one core.
These lists are partial. Processes must survive both samples, and I/O
counters require read access. Linux can also charge a child's writes to
its parent when it exits. Use the disk counters for device throughput.

The report also checks for heavy writers on all power sources. The same
process must use at least 25% of a core and write at least 10 MB/s in one
sample interval to qualify. Up to five matching short names are recorded.
Two or more consecutive intervals totaling at least 90 seconds under the
same name appear under `work_budget.writer_watch.sustained`. A match can
be a normal build or backup. Check for repeated errors before intervening.
The coverage counts intervals with readable process I/O. Missing data and
brief jobs can hide activity.

On cgroup v2, the top five user service and app groups include CPU time
from short-lived children in surviving groups. Process and group CPU times
overlap. Never add them. App scopes use their launcher name, which can
differ from the process name. Instance suffixes are stripped from known
app scopes. A private file in the user runtime directory holds only the
latest numeric baselines, group numbers, PIDs, start times and boot ID.
No process IDs, command lines, window titles, addresses or audio content
are saved to the sample history. Without a private runtime directory the
logger still records power and device state. A reboot, a clock step or
a gap over 90 seconds starts a new baseline.

### Reading the daily screen-time estimate

`wattbench report --days 1` covers the preceding 24 hours. It shows total
screen-on time and the portion recorded while discharging. It also reports
awake time with the screen off, including time on battery with the lid
closed. Confirmed suspend is counted separately. The `--screen`, `--lid`
and `--profile` filters narrow the power breakdown only. Screen time always
covers the whole window, including charging and missing watt readings.

Only consecutive readings at most 90 seconds apart with known screen
states count. Transitions are estimated halfway between readings. A
monotonic clock, boot boundaries and suspend records help reject intervals
that cross short sleeps, reboots or clock corrections. The estimate stops
at the last reading. Gaps, legacy data and unfinished sleeps stay unknown.
Check the duration of known screen state before comparing days.

For automation, `wattbench report --days 1 --json` exposes durations in
seconds under `screen_time`. Use `on_sec`, `on_while_discharging_sec` and
`off_while_discharging_sec` for the totals. If `known_sec` is zero, screen
time is unavailable. The sum of `known_sec`, `suspended_sec` and
`unknown_sec` covers the requested window.

### Tracking the 20-hour target

`wattbench report --days 1` divides the latest full battery energy by 20.
When the battery reports a charge limit, it also shows the budget from
that starting percentage. For example, 53.53 Wh gives 2.68 W from full or
2.14 W from an 80% charge. Both are optimistic ceilings before a reserve,
sleep or other time away from work. Wattbench never changes the limit.

The budget integrates whole-system discharge power over elapsed time
between consecutive readings, interpolating at the window boundary.
It skips pairs spanning a display or power-source transition, missing
watts, a reboot, suspend or a gap over 90 seconds. This stricter coverage
can be shorter than the midpoint screen-time estimate. The budget and
timeline always cover the full window, independent of sample filters.
Screen-on and unlocked time can still include idle time. Neither proves
someone was working. The lock, audio, lid and inhibitor subsets overlap.

The `latest_discharge` section isolates the latest sequence of discharging
readings inside the requested window. It stops at a recorded power change,
energy increase, missing energy value, full-capacity change or out-of-order
row. Endpoints are observations. A charge while logging was offline could
go undetected. The gauge drop includes suspend and any intervening gaps.
Only measured screen time counts, and elapsed time includes unknown time.

The lowest 15-minute screen-on average holds kernel, power profile, lid,
brightness and refresh readings constant. It is a reference for light
use. A minute sample can miss a short burst or catch its peak. For a
cross-check, the report compares the longest continuous screen-on span
with the battery gauge when at least 15 minutes and 5% of a pack were
observed at constant full capacity. A coarse gauge can move in 1% steps.
When both power and remaining energy repeat for at least 90 seconds, the
report flags the longest such span for each display state. Constant values
can be legitimate, so readings are retained.

Use `wattbench report --minutes 60 --timeline` after a session. The
timeline pairs each power interval with activity only when the stored
counters cover that same interval. CPU and Wi-Fi bands describe the
whole machine during a workload. They cannot assign watts to an app.
Compare like workloads at matched brightness, refresh and profile.
For a labeled, higher-frequency work sample, run
`wattbench bench normal-work --scenario work --duration 1800 --interval 2`
on battery while doing normal work.

Completed `work` benchmarks mark time windows in the daily report.
`work_budget.tagged_work.window_sec` counts overlapping labels only once.
The separate `seconds`, `wh` and `mean_w` fields use the portion covered by
valid passive discharge intervals with the display on and both endpoints
known to be unlocked. Lock transitions and unavailable lock sensors reduce
coverage. Benchmark samples have their own higher-frequency statistics.
Historical runs without a recorded start time stay in benchmark history.
The text report shows a work projection after 15 covered minutes. A
projection describes the observed workload and is not a battery rundown.

JSON consumers can read `work_budget.screen_on`, `screen_off`,
`screen_on_by_condition`, `screen_on_gauge_check`, `lowest_15min` and
`workload.on` / `workload.off`. Per-metric coverage is in seconds under
`coverage_sec`. Power is in watts, energy in Wh and throughput in bytes
per second. The `timeline` key is only included with `--timeline`.

## Optional: Overnight Suspend Drain & Qualcomm `qcom_stats` Hook

`systemd-sleep` hooks run as root, which lets `wattbench` read both battery energy and `/sys/kernel/debug/qcom_stats` (`aosd`, `cxsd`, `ddr`, `apss`, `adsp`, `cdsp`) right before suspend and immediately after resume:

```bash
sudo sed "s/TARGET_USER=\".*\"/TARGET_USER=\"$USER\"/" \
  systemd/wattbench-sleep-hook | sudo tee /usr/lib/systemd/system-sleep/wattbench >/dev/null
sudo chmod +x /usr/lib/systemd/system-sleep/wattbench
```

## Development & Tests

```bash
python3 -m unittest discover -s tests -v
```

## License

MIT — see [LICENSE](LICENSE).

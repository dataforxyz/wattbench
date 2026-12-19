# wattbench

A zero-dependency Linux laptop power diagnostic, A/B benchmark, and regression tracking harness — built for **Omarchy Linux** and **Qualcomm Snapdragon X1E (`x1e80100`) / ARM64** laptops (and works on x86 laptops too).

Plenty of bar widgets plot live watts; `wattbench` answers **why** your laptop uses those watts and **whether a tweak or kernel update actually moved the needle**.

## Features

- **`wattbench doctor`** — One-command power audit: battery watt budget (8h / 10h / 12h / 15h / 20h targets), display refresh/VRR/backlight, Wi-Fi power save, PCIe ASPM & per-device runtime PM, GPU runtime suspend %, CPU idle states, Qualcomm RPMh sleep stats (`qcom_stats` when run with root), hardware video decoders (`Iris`), live IRQ/sec, and long-running CPU leaks (e.g. runaway background daemons).
- **`wattbench bench <label>`** — Controlled timed battery benchmarks (`idle`, `video`, `browsing`, `work`, `custom`) storing median/mean/p10/p90 watts, implied full-charge hours, CPU idle state residency %, GPU runtime-suspend %, top CPU processes, top IRQs, and full environment fingerprint (`uname -r`, Omarchy version, refresh rate, brightness, profile, Wi-Fi PS, ASPM) in SQLite.
- **`wattbench diff <a> <b>`** — Clean A/B comparison between any two runs (by ID or label) with `--markdown` output ready to paste directly into GitHub discussions or upstream bug reports.
- **`wattbench sample` + `wattbench sleep-hook`** — Lightweight systemd timer (passive awake tracking per kernel) and `systemd-sleep` hook (overnight suspend drain in `W` and `%/hr`, Qualcomm `AOSD`/`CXSD` delta, and automatic detection of `<2 min` spontaneous wake loops).
- **`wattbench report`** — 30-day progression grouped by kernel version, suspend drain history, and benchmark log.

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

2. **Capture a clean baseline on battery** (fixed brightness, clean workspace):
   ```bash
   wattbench bench baseline-120hz --scenario idle --duration 120
   ```

3. **Change ONE thing** (e.g., drop panel to 60 Hz, enable Wi-Fi power save, stop a leaky daemon, or update the kernel) and re-run:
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
   ```

## Optional: Overnight Suspend Drain & Qualcomm `qcom_stats` Hook

`systemd-sleep` hooks run as root, which lets `wattbench` read both battery energy and `/sys/kernel/debug/qcom_stats` (`aosd`, `cxsd`, `ddr`) right before suspend and immediately after resume:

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

MIT

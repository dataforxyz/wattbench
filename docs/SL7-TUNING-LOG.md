# Surface Laptop 7 (`x1e80100` / X1P-64-100) — Applied Tuning Changelog

Hardware: **Microsoft Surface Laptop 7 (13.8", `microsoft,romulus13`, `qcom,x1e80100` 10-core X1P-64-100, 32 GB RAM, 55.4–55.69 Wh pack, LG `LP138WTA_MP17` 2304×1536@120Hz)**
OS / Kernel: **Omarchy Linux `edge` (`linux-omarchy 7.3.8-26-omarchy`, baseline `7.3.6-47-omarchy`)**

Back to [README](../README.md) · [Upstream PR & Issue Tracker](UPSTREAM-TRACKER.md) · [Experiments & Findings](EXPERIMENTS-AND-FINDINGS.md)

> **Important sleep/wake safety notes:**
> - Keep the SL7 eDP PSR1 override (`msm.psr_enabled=1`) **removed** on `7.3.8-26-omarchy` (rolled back 2026-12-22 after an overnight black-screen wake; see [EXPERIMENTS-AND-FINDINGS.md](EXPERIMENTS-AND-FINDINGS.md#1-warning-edp-psr1-msmpsr_enabled1-overnight-wake-black-screen-2026-12-22)).
> - Keep `qcom_aoss.prevent_cx_collapse=1` **enabled** on `microsoft,romulus13` (`X1P-64-100`) — unlocking full `CXSD`/`AOSD` collapse caused two silent SoC hard-resets 37–58 min into deep sleep (empty `pstore`); see [Entry #14](#14-hold-cx-at-minimum-operating-level-qcom_aossprevent_cx_collapse1-to-prevent-deep-sleep-hard-resets-2026-12-23) and [EXPERIMENTS-AND-FINDINGS.md](EXPERIMENTS-AND-FINDINGS.md#2b-warning-cxsd-deep-sleep-hard-reset-on-surface-laptop-7-x1p-64-100--mitigated-by-qcom_aossprevent_cx_collapse1-2026-12-23).

---

## Scoreboard

| Milestone | Draw (Median) | Implied Full Battery (55.4 Wh) | Notes |
|---|---:|---:|---|
| **Day 1 Start** (`#4: hz-test-120`) | `6.89 W` | `8.0 h` | 120 Hz, 40% BL, Wi-Fi PS off, PCIe PM on, T3 blur+animations, 300/s PCIe IRQ bug, zombie Steam |
| **Day 1 End** (`#10: end-of-day1`) | `5.00 W` (`p10 4.46 W`) | `11.1 h` (`p10 12.4 h`) | 60 Hz, Wi-Fi PS on, PCIe PM auto, PCIe IRQ mask fixed, T3/Steam cleaned |
| **Day 2 Quiet Desk** (`#14: aspm-default-clean`) | `4.52 W` (`p10 3.98 W`, live `3.69 W`) | `12.3 h` (live `15.1 h`) | 60 Hz, 15% BL, GPU suspended `98.2%`, T3 renderer `1%`, Grok GPU `0.1%` |
| **Day 2 Overnight Sleep** (10 sessions) | `0.387 W` med (best `0.308 W` / `0.39%/h`) | — | `DDR=100%` on 4/11 sessions; `CXSD=0% / AOSD=0%` |
| **Day 3 Active Media+Work** (`#15` → `#16`) | `6.75 W` → **`6.22 W`** (`p10 5.37 W`) | `8.2 h` → **`8.9 h`** (`-0.53 W` med / `-1.03 W` mean) | Event-driven bar widgets (47 → 0.25 forks/s) + `sl7-hold.py` POLLIN fix while YouTube+music+T3 running |
| **Day 3 `edge` (`7.3.8-26`) Settled Desk** | **`4.12 W`** (55% BL, 60 Hz) | **`13.5 h`** | Omarchy `edge` (`7.3.8-26` + `sl7-support 1-7`), T3 `battery-saver`, reordered `v4l2-relayd` |
| **Day 4 PSR1 + NVMe PS4 + `teo` + Wi-Fi PS** *(PSR rolled back)* | `2.383 W` (15% BL, 60 Hz, static) | `23.4 h` (on 55.69 Wh) | Historical PSR peak (`DPU_susp = 98.4%`, `GPU_susp = 99.1%`); PSR rolled back after overnight black-screen wake |
| **Day 4 Active Work (No PSR, `7.3.8-26`, 55% BL)** (`#17` → `#18`) | **`5.07 W`** → **`4.48 W`** (`p10 4.05 W`) | **`11.0 h`** → **`12.4 h`** | Matched to `#16` (55% BL, 60 Hz): **`-1.74 W`** vs Day 3 `#16` (`6.22 W`), `GPU_susp = 92.3%`, `cpu-sleep-0 = 93.3%`, IRQs `2,924/s`, Dark Reader off |
| **Day 4–5 Deep Sleep (`7.3.8-26`)** | `CXSD`/`AOSD` unlocked → mitigated with `prevent_cx_collapse=1` (overnight W TBD) | — | Fixed `wattbench` `hwmon` wakeup (`#22` hit `100.00% CXSD`/`AOSD` & `0` `regcache` warns), but unblocked `CXSD` triggered 37–58 min SoC hard-resets (`Boot -4`, `Boot -1`, empty `pstore`). Now holding CX at MOL via `qcom_aoss.prevent_cx_collapse=1` (`~99.96%` DDR collapse preserved). |

---

## Chronological Changelog of Applied Changes

### 1. Display: Auto 60 Hz on Power Saver / 120 Hz on Balanced+ (2026-12-19)
- **Measured win:** **`-1.62 W` (`-23.5%`, `+2.5 h`)** in controlled A/B (`#4: hz-test-120` `6.89 W` → `#5: hz-test-60` `5.28 W`).
- **Files changed:**
  - `~/.local/bin/omarchy-power-refresh` (also in `wattbench/scripts/omarchy-power-refresh`)
  - `~/.config/omarchy/plugins/dxyz.power/Panel.qml` (cloned from `omarchy.power`; added native `60 Hz on Power Saver` toggle, `usage.json` battery history fallback, and `Hyprland.onRawEvent` re-apply on `configreloaded`/`monitoradded`)
- **Upstream reference:** Matches Omarchy discussion [omacom/omarchy#19747](https://github.com/omacom/omarchy/discussions/19747).
- **Rollback:** Toggle off in the top-right Power popup, or `omarchy plugin enable omarchy.power && omarchy plugin disable dxyz.power`.

### 2. Wi-Fi Power Save — Global AC/Battery-Aware (`wlP4p1s0`, Qualcomm FastConnect 7800 / WCN7850) (2026-12-19 → Updated 2026-12-23)
- **Measured win:** **`-0.21 W`** (`#6` → `#7`), gateway ping on `7.3.8-26`: `4.45 ms → 4.55 ms` avg (`+0.10 ms`, `0%` packet loss).
- **Files changed:**
  - Removed the earlier per-SSID `MomHATESwifi` override (`802-11-wireless.powersave` reset to `0 (default)` so all SSIDs behave consistently).
  - Installed global AC/battery-aware WCN7850 (`17cb:1107`) rule running cleanly after `omarchy-network-wifi-powersave` (sharing `/run/omarchy-wifi-powersave.lock`, respecting explicit per-SSID overrides, `on` on battery / `off` on AC across every SSID):
    - `/usr/local/bin/sl7-wifi-powersave`
    - `/etc/NetworkManager/dispatcher.d/95-sl7-wifi-powersave` (runs after `90-omarchy-wifi-powersave`)
    - `/etc/udev/rules.d/99-zz-sl7-wifi-powersave.rules` (`udevadm verify`: 1/1 pass)
- **Rollback:** `sudo rm /usr/local/bin/sl7-wifi-powersave /etc/NetworkManager/dispatcher.d/95-sl7-wifi-powersave /etc/udev/rules.d/99-zz-sl7-wifi-powersave.rules && sudo udevadm control --reload && sudo omarchy-network-wifi-powersave auto`.

### 3. PCIe Runtime PM `auto` (`ath12k_wifi7_pci` + `nvme`) (2026-12-19)
- **Measured win:** **`-0.72 W` (`-12.0%`, `+1.3 h`, `-753 IRQs/s`)** (`#7: ab-wifi-on` `6.03 W` → `#8: ab-pcie-auto` `5.31 W`).
- **Files changed:**
  - `/etc/udev/rules.d/90-sl7-pcie-power.rules` (`power/control="auto"` on `ath12k_wifi7_pci` and `nvme`).
- **Rollback:** `sudo rm /etc/udev/rules.d/90-sl7-pcie-power.rules && sudo udevadm control --reload`.

### 4. Kernel Bug: `pcie-qcom` Non-Sticky `PARF_INT_ALL_MASK` After Resume (~300 Unhandled IRQs/s → 0/s) (2026-12-19 → Shipped 2026-12-21)
- **Measured win:** `IRQ 203` (NVMe `1bf8000.pcie`) **`273.5/s → 0.0/s`**, `IRQ 207` (Wi-Fi `1c08000.pcie`) **`29.0/s → 0.0/s`** (`PARF_INT_ALL_MASK`: `0x7fc0bb2e` → `0x7f800002`).
- **Upstream status:** **MERGED** via [omarchy-pkgs#6149](https://github.com/omacom/omarchy-pkgs/issues/6149) / [#6163](https://github.com/omacom/omarchy-pkgs/pull/6163) (patch `3112` in `7.3.8-25`/`-26`).
- **Local cleanup:** Temporary `/usr/lib/systemd/system-sleep/sl7-pcie-parf-mask` retired 2026-12-21 after verifying `0x7f800002` across 2 suspends on `7.3.8-26`.

### 5. Steam ARM64 Missing Tray Icon (`libappindicator.so.1`) (2026-12-19)
- **Root cause:** `steamrtarm64` `dlopen()`s GTK2 `libappindicator.so.1`, leaving closed Steam windows running as invisible 1.9 GB / ~6% CPU zombies.
- **Files changed:**
  - `~/.local/lib/steam-tray/{libappindicator.so.1,libayatana-indicator.so.7,libdbusmenu-gtk.so.4}` (native `aarch64` libs from Steam's bundled `steamrt3c_platform`)
  - Symlinks in `~/.local/share/Steam/steamrtarm64/` + `~/.local/share/applications/steam.desktop`
- **Rollback:** `rm -rf ~/.local/lib/steam-tray ~/.local/share/applications/steam.desktop`.

### 6. Hardware Video Decode (`mpv` + Verified Chromium) (2026-12-19)
- **Measured win:** `mpv` with `v4l2m2m-copy` cuts H.264/HEVC/VP9 decode user CPU by **5–8×** via `/dev/video0` (`qcom-iris-decoder`).
- **Files changed:** `~/.config/mpv/mpv.conf` (`hwdec=v4l2m2m-copy`, `vo=gpu-next`).
- **Rollback:** `rm ~/.config/mpv/mpv.conf`.

### 7. T3 Code & Grok Bot GPU/CPU Wakeups (2026-12-19)
- **Measured win:** T3 Code total CPU dropped **5.7×** (`37.6% → 6.6%` over 2.1 h, renderer down to `1.0%`), GPU runtime-suspend jumped `1.7% → 64–98%`; Grok Bot GPU process dropped from `21m 17s` software rendering to **`0.1%` CPU**.
- **Files changed:**
  - `~/.t3/userdata/client-settings.json`: `"glassOpacity": 100` (disables 38 `backdrop-filter: blur` rules), removed `machineLoad` from `threadDetailsItems`
  - `~/.t3/userdata/settings.json`: pruned `projectAutoPullOverrides` from `47/50` → `4/40`
  - `~/.local/bin/omarchy-app-space` & `~/.local/share/applications/t3code.desktop`: added `--force-prefers-reduced-motion --use-angle=gles-egl`
  - `gsettings set org.gnome.desktop.interface enable-animations false`
  - `~/.config/grok-bot-flags.conf`: `--use-angle=gles-egl`, `--force-prefers-reduced-motion`

### 8. Bar Fork-Bomb Elimination (47 → 0.25 forks/s) + `sl7-hold.py` 28.6 Hz Busy-Poll Fix (2026-12-21)
- **Measured win:** `quickshell` forks dropped **188×** (`~47/s → 0.25/s`), IRQs dropped **`-1,247/s`**, median power dropped **`-0.53 W`** (`-1.03 W` mean, `-1.27 W` p10) during active YouTube + music + T3 (`#15` `6.75 W` → `#16` `6.22 W`).
- **Files changed:**
  - `~/.config/omarchy/bar/modules/ClockWidget.qml` (minute-aligned native QML clock, 0 forks/s)
  - `~/.config/omarchy/bar/modules/StatusWidget.qml` (added `watchHyprland` event-driven mode with 180 ms debounce)
  - `~/.config/omarchy/bar/modules/LidIndicator.qml` (poll interval `2s → 15s`)
  - `~/.config/omarchy/shell.json` (backup: `shell.json.bak-pre-power`)
  - `/usr/local/lib/sl7-hold.py` (backup: `sl7-hold.py.bak-pre-power`; switched from 35 ms `poll()` busy loop to `POLLIN` blocking → `0.0 Hz` idle)
- **Rollback:** Restore `shell.json.bak-pre-power` and `/usr/local/lib/sl7-hold.py.bak-pre-power` and run `omarchy-restart-shell`.

### 9. Switched to Omarchy `edge` (`linux-omarchy 7.3.8-26`, `microsoft-surface-laptop-7-support 1-7`) (2026-12-21)
- **Changes landed:** Native `#6149`/`#6163` (`3112`) PCIe IRQ mask fix, `#6255` SoundWire/LPASS sleep PM (`3113`/`3114`), Superwhisper `keepMicrophoneReady` off (`1797249403.sh`), Qualcomm PCIe Wi-Fi & ADSP GLINK sleep wakeup fix (`1797591414.sh`), Hexagon NPU access (`1796295003.sh`), `mesa 26.3.2-4`, `hyprland 0.57.2-25`.
- **Settled desk draw on `7.3.8-26`:** **`4.12 W`** (`13.5 h` est at 55% BL, 60 Hz).
- **Rollback:** Pre-update Snapper Btrfs snapshot; `omarchy-channel-set stable`.

### 10. Front Camera Relay (`v4l2-relayd`) Pipeline Reorder (2026-12-21 → Upstreamed 2026-12-22)
- **Measured win:** Reordering `I420` conversion ahead of `videoscale` cut live camera relay CPU from `67.07% → 60.60%` (`I420 → Lanczos`, identical noise rejection) or `56.24%` (`I420 → bilinear`, local override). Full study in [EXPERIMENTS-AND-FINDINGS.md](EXPERIMENTS-AND-FINDINGS.md#4-front-camera-v4l2-relayd-pipeline-quality-vs-cpu-study-2026-12-21--2026-12-22).
- **Files changed:** `/etc/systemd/system/v4l2-relayd@surface-laptop-7.service.d/front.env` (backup: `front.env.bak-pre-reorder`).
- **Upstream status:** [omarchy-pkgs#6379](https://github.com/omacom/omarchy-pkgs/pull/6379) (`I420 → Lanczos`, Greptile **5/5**).
- **Rollback:** Restore `front.env.bak-pre-reorder` and `sudo systemctl restart v4l2-relayd@surface-laptop-7.service`.

### 11. T3 Code `backgroundActivity: battery-saver` + Linux `lowPowerMode` Detection (2026-12-21 – 2026-12-22)
- **Local:** Switched T3 Code `backgroundActivity.profile` to `"battery-saver"`.
- **Upstream:** **MERGED** [pingdotgg/t3code#62557](https://github.com/pingdotgg/t3code/pull/62557) so T3 `balanced` automatically follows Linux `power-saver` mode.
- *(eDP PSR1 was also staged here and later rolled back — see [EXPERIMENTS-AND-FINDINGS.md](EXPERIMENTS-AND-FINDINGS.md#1-warning-edp-psr1-msmpsr_enabled1-overnight-wake-black-screen-2026-12-22).)*

### 12. Samsung PM9B1 NVMe PS4 (`25 ms`) + `cpuidle` `teo` Governor (2026-12-22)
- **Measured wins:**
  - Direct NVMe Identify + APST ioctl showed Samsung PM9B1 `PS3 = 50 mW (1.8 ms)` and **`PS4 = 5 mW (19.0 ms)`** — Omarchy's `15 ms` rule missed it by 4 ms; `25 ms` unlocked **`PS3 → PS4 after 2000 ms`** (`-45 mW` max NVMe idle).
  - `teo` cut `cpu-sleep-0` "too-deep" mispredictions **`-56%`** (`41.7% → 27.0%`, ~800 fewer wasted collapses/sec) at identical `91.0%` deep-idle residency.
- **Files changed:**
  - `/etc/udev/rules.d/61-sl7-nvme-ps4.rules` (`ATTR{model}=="MZ9L41T0HBLB-00BMV-SAMSUNG*"` → `pm_qos_latency_tolerance_us="25000"`).
  - `/etc/tmpfiles.d/90-sl7-cpuidle-teo.conf` (`w /sys/devices/system/cpu/cpuidle/current_governor - - - - teo`).
- **Rollback:** `sudo rm /etc/udev/rules.d/61-sl7-nvme-ps4.rules /etc/tmpfiles.d/90-sl7-cpuidle-teo.conf && sudo udevadm control --reload`.

### 13. Firefox Dark Reader Off + Chromium `WaylandExternalBeginFrameSource` + Ardia Iris HW Video Decode (2026-12-22)
- **Measured wins:**
  - Disabling Dark Reader dropped Firefox `WaylandProxy` wakeups from **`136–255/s → < 20/s`**.
  - Chromium 159 `WaylandExternalBeginFrameSource` dropped hidden `VizCompositorTh` **`64.5 sw/s → 0.0 sw/s`** *(reverted from Electron apps due to freezing — see [EXPERIMENTS-AND-FINDINGS.md](EXPERIMENTS-AND-FINDINGS.md#3-warning-waylandexternalbeginframesource-freezes-electron-apps-2026-12-22))*.
  - Verified Ardia GPU process live with Adreno GLES-EGL + Qualcomm Iris V4L2 hardware decode/encode flags (`0.0 sw/s` hidden natively).
- **Files changed:**
  - `~/.config/chromium-flags.conf`: appended `,WaylandExternalBeginFrameSource` (Chromium 159 only)
  - `~/.local/bin/omarchy-app-space`: added `--use-angle=gles-egl --force-prefers-reduced-motion` for Slack
  - `~/.local/share/applications/ardia.desktop`: Adreno GLES-EGL + Qualcomm Iris V4L2 hardware video decode/encode flags
- **Rollback:** Remove `,WaylandExternalBeginFrameSource` from `~/.config/chromium-flags.conf` and `rm ~/.local/share/applications/ardia.desktop`.

### 14. Hold CX at Minimum Operating Level (`qcom_aoss.prevent_cx_collapse=1`) to Prevent Deep-Sleep Hard-Resets (2026-12-23)
- **Root cause:** Once `wattbench` commit `87d2804` stopped waking `6e80000.pinctrl` pre-sleep and unlocked full `CXSD`/`AOSD` collapse, the Surface Laptop 7 (`microsoft,romulus13`, `X1P-64-100`, BIOS `175.361.235`) suffered **two silent SoC hard-resets** mid-sleep within 24 hours (`Boot -4`: reset after **58 min**; `Boot -1`: reset after **37 min**, booting with lid closed and burning `77% → 5%` at the LUKS prompt over 9h 10m), with an empty `/sys/fs/pstore/`. Matches the upstream Snapdragon X CX-collapse hard-reset bug ([omacom/omarchy#21444](https://github.com/omacom/omarchy/issues/21444), [#22864](https://github.com/omacom/omarchy/issues/22864), kernel patch `3070` from [omacom/omarchy-pkgs#5233](https://github.com/omacom/omarchy-pkgs/pull/5233)). Full timeline in [EXPERIMENTS-AND-FINDINGS.md](EXPERIMENTS-AND-FINDINGS.md#2b-warning-cxsd-deep-sleep-hard-reset-on-surface-laptop-7-x1p-64-100--mitigated-by-qcom_aossprevent_cx_collapse1-2026-12-23).
- **Mitigation:** Holds the CX rail at Minimum Operating Level (`{class: cx_mol, res: cx, val: mol}`) while keeping `~99.96%` DDR self-refresh collapse (expected `~0.26–0.40 W` overnight draw).
- **Files / live state changed:**
  - `/etc/cmdline.d/surface-laptop-7-cx.conf` via `sudo omarchy-boot-cmdline set surface-laptop-7-cx qcom_aoss.prevent_cx_collapse=1 && sudo omarchy-boot-rebuild` (verified present in `omarchy-f9218265-linux-omarchy-59e453ec4f68.efi` via `bootctl list`; `msm.psr_enabled` remains absent).
  - Live current-boot protection applied immediately via `echo Y | sudo tee /sys/kernel/debug/qcom_aoss/prevent_cx_collapse` (works when Secure Boot lockdown is off; exits `0` with no kernel warnings).
- **Rollback:** `sudo omarchy-boot-cmdline unset surface-laptop-7-cx && sudo omarchy-boot-rebuild` (and `echo N | sudo tee /sys/kernel/debug/qcom_aoss/prevent_cx_collapse` live).

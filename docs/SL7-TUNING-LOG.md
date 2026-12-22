# Surface Laptop 7 (`x1e80100` / X1P-64-100) — Omarchy Linux Power Tuning Log

Hardware: **Microsoft Surface Laptop 7 (13.8", `microsoft,romulus13`, `qcom,x1e80100` 10-core X1P-64-100, 55.4 Wh pack, LG `LP138WTA_MP17` 2304×1536@120Hz)**
OS / Baseline Kernel: **Omarchy 4.6.1 / `linux-omarchy 7.3.6-47-omarchy` (`aarch64`)**
Goal: Beat Windows' floor (`~2.3–2.5 W` awake idle / `~0.23 W` Modern Standby sleep) using clean, reproducible, upstreamable fixes.

---

## Scoreboard

| Milestone | Draw (Median) | Implied Full Battery (55.4 Wh) | Notes |
|---|---:|---:|---|
| **Day 1 Start** (`#4: hz-test-120`) | `6.89 W` | `8.0 h` | 120 Hz, 40% BL, Wi-Fi PS off, PCIe PM on, T3 blur+animations, 300/s PCIe IRQ bug, zombie Steam |
| **Day 1 End** (`#10: end-of-day1`) | `5.00 W` (`p10 4.46 W`) | `11.1 h` (`p10 12.4 h`) | 60 Hz, Wi-Fi PS on, PCIe PM auto, PCIe IRQ mask fixed, T3/Steam cleaned |
| **Day 2 Quiet Desk** (`#14: aspm-default-clean`) | `4.52 W` (`p10 3.98 W`, live `3.69 W`) | `12.3 h` (live `15.1 h`) | 60 Hz, 15% BL, GPU suspended `98.2%`, T3 renderer `1%`, Grok GPU `0.1%` |
| **Day 2 Overnight Sleep** (10 sessions) | `0.387 W` med (best `0.308 W` / `0.39%/h`) | — | `DDR=100%` on 4/11 sessions; `CXSD=0% / AOSD=0%` (next frontier) |
| **Day 3 Active Media+Work** (`#15` → `#16`) | `6.75 W` → **`6.22 W`** (`p10 5.37 W`) | `8.2 h` → **`8.9 h`** (`-0.53 W` med / `-1.03 W` mean) | Event-driven bar widgets (47 → 0.25 forks/s) + `sl7-hold.py` POLLIN fix while YouTube+music+T3 running |
| **Day 3 `edge` (`7.3.8-26`) Settled Desk** | **`4.12 W`** (55% BL, 60 Hz) | **`13.5 h`** | Switched to Omarchy `edge` (`7.3.8-26` + `sl7-support 1-7`), T3 `battery-saver`, reordered `v4l2-relayd` (`-26.8%` cam CPU), `msm.psr_enabled=1` staged for next reboot |
| **Day 3 `edge` + PSR1 (`msm.psr_enabled=1`)** | **`3.58 W`** (`2.99 W` quiet, `2.67 W` low) | **`15.6 h`** (`18.6–20.9 h`) | `ae01000.display-controller` suspending `54–77%` (vs `0%` pre-PSR), `ae00000` DDR vote `1.07 GB/s → 0`, zero flicker/stutter; retired temporary `sl7-pcie-parf-mask` after `#6149` verified on `7.3.8-26` |
| **Day 4 PSR1 + NVMe PS4 + `teo` + Wi-Fi PS** | **`2.383 W`** (15% BL, 60 Hz, static) | **`23.4 h`** (on 55.69 Wh) | **Beat Windows' 2.3–2.5 W floor!** `DPU_susp = 98.4%`, `GPU_susp = 99.1%`, NVMe PS4 (`5 mW`, `19 ms` exit) unlocked via `25 ms` udev rule, `cpuidle=teo` (`-56%` wasted collapse cycles), WCN7850 Wi-Fi PS (`+0.10 ms` RTT) |

---

## Complete Changelog of Applied Changes

### 1. Display: Auto 60 Hz on Power Saver / 120 Hz on Balanced+ (2026-12-19)
- **Measured win:** **`-1.62 W` (`-23.5%`, `+2.5 h`)** in controlled A/B (`#4: hz-test-120` `6.89 W` → `#5: hz-test-60` `5.28 W`).
- **Files changed:**
  - `~/.local/bin/omarchy-power-refresh` (also in `wattbench/scripts/omarchy-power-refresh`)
  - `~/.config/omarchy/plugins/dxyz.power/Panel.qml` (cloned from `omarchy.power`; added native `60 Hz on Power Saver` toggle, `usage.json` battery history fallback, and `Hyprland.onRawEvent` re-apply on `configreloaded`/`monitoradded`)
- **Upstream status:** Matches Omarchy discussion [omacom/omarchy#19747](https://github.com/omacom/omarchy/discussions/19747).
- **Rollback:** Toggle off in the top-right Power popup, or `omarchy plugin enable omarchy.power && omarchy plugin disable dxyz.power`.

### 2. Wi-Fi Power Save ON (`wlP4p1s0`, Qualcomm FastConnect 7800 / `ath12k_wifi7_pci`) (2026-12-19 → Updated 2026-12-22)
- **Measured win:** **`-0.21 W`** (`#6` → `#7`), gateway ping on `7.3.8-26`: `4.45 ms → 4.55 ms` avg (`+0.10 ms`, `0%` packet loss).
- **Files changed:**
  - `/etc/NetworkManager/conf.d/zz-sl7-wifi-powersave.conf` (added 2026-12-19, **removed 2026-12-21** after moving to Omarchy `edge` so `omarchy-network-wifi-powersave` owns global policy).
  - **2026-12-22:** Enabled per-connection NM override `802-11-wireless.powersave=3` (`enable`) on `MomHATESwifi` (`0a82f62f-d162-4137-94f7-5cc0f2f43e21`), which `omarchy-network-wifi-powersave`'s `profile_allows_auto()` explicitly respects without fighting system scripts.
- **Upstream status:** **Dropped upstream** after council review — `omacom/omarchy#21495` (`bin/omarchy-network-wifi-powersave`) intentionally omits WCN7850 (`17cb:1107`, ~0.07 W upstream) from the global allowlist; per-connection NM opt-in is the clean supported path.
- **Rollback:** `sudo nmcli con modify 0a82f62f-d162-4137-94f7-5cc0f2f43e21 802-11-wireless.powersave 0 && sudo omarchy-network-wifi-powersave auto`.

### 3. PCIe Runtime PM `auto` (`ath12k_wifi7_pci` + `nvme`) (2026-12-19)
- **Measured win:** **`-0.72 W` (`-12.0%`, `+1.3 h`, `-753 IRQs/s`)** (`#7: ab-wifi-on` `6.03 W` → `#8: ab-pcie-auto` `5.31 W`).
- **Files changed:**
  - `/etc/udev/rules.d/90-sl7-pcie-power.rules` (`power/control="auto"` on `ath12k_wifi7_pci` and `nvme`).
- **Tested & Rejected:** `pcie_aspm = powersave` and `powersupersave` (`#14` `4.52 W` vs `#13` `4.68 W` — zero gain because both endpoints already have `l1_aspm=1, l1_1_aspm=1, l1_2_aspm=1` under `default`).
- **Upstream status:** Matches [omacom/omarchy#18772](https://github.com/omacom/omarchy/discussions/18772).
- **Rollback:** `sudo rm /etc/udev/rules.d/90-sl7-pcie-power.rules && sudo udevadm control --reload`.

### 4. Kernel Bug: `pcie-qcom` Non-Sticky `PARF_INT_ALL_MASK` After Resume (~300 Unhandled IRQs/s → 0/s) (2026-12-19)
- **Measured win:** `IRQ 203` (NVMe `1bf8000.pcie`) **`273.5/s → 0.0/s`**, `IRQ 207` (Wi-Fi `1c08000.pcie`) **`29.0/s → 0.0/s`** (`PARF_INT_ALL_MASK`: `0x7fc0bb2e` → `0x7f800002`).
- **Upstream status:** **FILED & MERGED!** Filed [omacom/omarchy-pkgs#6149](https://github.com/omacom/omarchy-pkgs/issues/6149) → already merged into `linux-omarchy 7.3.8-26` (patch `3112`)! Still needs carrying upstream to `linux-pci` (`Fixes: 4d88cb82a6d9`).
- **Temporary local bridge (RETIRED 2026-12-21):**
  - `/usr/lib/systemd/system-sleep/sl7-pcie-parf-mask` — verified `already 0x7f800002` across 2 suspends on `linux-omarchy 7.3.8-26` (`IRQ 203 = 1`, `IRQ 207 = 1`), then cleanly deleted. Zero temporary workarounds remain.
- **Rollback / Cleanup after kernel update:** `sudo rm /usr/lib/systemd/system-sleep/sl7-pcie-parf-mask`.

### 5. Steam ARM64 Missing Tray Icon (`libappindicator.so.1`) (2026-12-19)
- **Root cause:** `steamrtarm64` links GTK2 and `dlopen()`s `libappindicator.so.1`, which Arch/Omarchy only ships as GTK3 (`libappindicator3.so.1`), leaving closed Steam windows running as invisible 1.9 GB / ~6% CPU zombies.
- **Files changed:**
  - `~/.local/lib/steam-tray/{libappindicator.so.1,libayatana-indicator.so.7,libdbusmenu-gtk.so.4}` (native `aarch64` libs from Steam's bundled `steamrt3c_platform`)
  - Symlinks in `~/.local/share/Steam/steamrtarm64/` + `~/.local/share/applications/steam.desktop`
- **Upstream status:** Candidate fix for Omarchy's ARM64 `steam` launcher (`/usr/bin/steam`).
- **Rollback:** `rm -rf ~/.local/lib/steam-tray ~/.local/share/applications/steam.desktop`.

### 6. Hardware Video Decode (`mpv` + Verified Chromium) (2026-12-19)
- **Measured win:** `mpv` with `v4l2m2m-copy` cuts H.264/HEVC/VP9 decode user CPU by **5–8×** via `/dev/video0` (`qcom-iris-decoder`). Chromium already offloads H.264/VP9/AV1 via Omarchy's `chromium-flags.conf`.
- **Files changed:**
  - `~/.config/mpv/mpv.conf` (`hwdec=v4l2m2m-copy`, `vo=gpu-next`).
- **Rollback:** `rm ~/.config/mpv/mpv.conf`.

### 7. T3 Code & Grok Bot GPU/CPU Wakeups (2026-12-19)
- **Measured win:** T3 Code total CPU dropped **5.7×** (`37.6% → 6.6%` over 2.1h, renderer down to `1.0%`), GPU runtime-suspend jumped from `1.7%` → `64–98%`; Grok Bot GPU process dropped from `21m 17s` software rendering (`--use-gl=disabled`) to **`0.1%` CPU**!
- **Files changed:**
  - `~/.t3/userdata/client-settings.json`: `"glassOpacity": 100` (disables 38 `backdrop-filter: blur` rules), removed `machineLoad` from `threadDetailsItems`
  - `~/.t3/userdata/settings.json`: pruned `projectAutoPullOverrides` from `47/50` → `4/40` (stopped ~430 `git` spawns/min)
  - `~/.local/bin/omarchy-app-space` & `~/.local/share/applications/t3code.desktop`: added `--force-prefers-reduced-motion --use-angle=gles-egl`
  - `gsettings set org.gnome.desktop.interface enable-animations false` (persists `prefers-reduced-motion` across T3 internal auto-updates)
  - `~/.config/grok-bot-flags.conf`: `--use-angle=gles-egl`, `--force-prefers-reduced-motion` (paired with in-app Hardware Acceleration ON)
- **Upstream status:** Submitted T3 Code performance feedback card for HiDPI backdrop blur + `.live-tool-shine` main-thread `background-position` repaints.

### 8. Bar Fork-Bomb Elimination (47 → 0.25 forks/s) + `sl7-hold.py` 28.6 Hz Busy-Poll Fix (2026-12-21)
- **Measured win:** `quickshell` forks dropped **188×** (`~47/s → 0.25/s`), IRQs dropped **`-1,247/s`**, median power dropped **`-0.53 W`** (`-1.03 W` mean, `-1.27 W` p10) even with YouTube + music + T3 running (`#15: before-bar-fix` `6.75 W` → `#16: after-bar-fix` `6.22 W`). Also eliminates the 1 Hz bar clock repaint that would otherwise break eDP PSR1.
- **Files changed:**
  - `~/.config/omarchy/bar/modules/ClockWidget.qml` (new: minute-aligned native QML clock, 0 forks/s, live 1s tooltip only while hovered)
  - `~/.config/omarchy/bar/modules/StatusWidget.qml` (added `watchHyprland` event-driven mode with 180 ms debounce)
  - `~/.config/omarchy/bar/modules/LidIndicator.qml` (poll interval `2s → 15s`)
  - `~/.config/omarchy/shell.json` (backup: `shell.json.bak-pre-power`; `custom.clock → ClockWidget.qml`, 13× `custom.appSpace-* → watchHyprland: true, interval: 300`, `custom.backup → 60s`, `custom.fan` & `custom.sleepTimer → 15s`)
  - `/usr/local/lib/sl7-hold.py` (backup: `/usr/local/lib/sl7-hold.py.bak-pre-power`; switched from 35 ms `poll()` busy loop to `POLLIN` blocking on touchpad evdev fd → `0.0 Hz` idle)
- **Upstream status:** Local personal bar setup + `sl7-hold.py` fix worth sharing with `qbitnaut.sl7-lock` / SL7 gesture-lock users.
- **Rollback:** Restore `shell.json.bak-pre-power` and `/usr/local/lib/sl7-hold.py.bak-pre-power` and run `omarchy-restart-shell`.

### 9. Switched to Omarchy `edge` (`linux-omarchy 7.3.8-26`, `microsoft-surface-laptop-7-support 1-7`, `omarchy-dev`) (2026-12-21)
- **Changes landed:** Native `#6149`/`#6163` (`3112`) PCIe `PARF_INT_ALL_MASK` resume fix, `#6255` SoundWire/LPASS sleep PM (`3113`/`3114`), `1797249403.sh` (Superwhisper `keepMicrophoneReady` disabled for ADSP suspend), `1797591414.sh` (Qualcomm PCIe Wi-Fi & ADSP GLINK sleep wakeup fix), `1796295003.sh` (Hexagon NPU access), `mesa 26.3.2-4`, `hyprland 0.57.2-25`, `omarchy-power-profiles-daemon 0.30-12`.
- **Settled baseline on `7.3.8-26`:** **`4.12 W`** (`13.5 h` est at 55% BL, 60 Hz, T3 open).
- **Rollback:** Pre-update Snapper Btrfs snapshot created prior to switch; `omarchy-channel-set stable`.

### 10. Front Camera Relay (`v4l2-relayd`) Pipeline Reorder — `-26.8%` Total CPU / `-53%` Post-Processing CPU (2026-12-21)
- **Discovery:** Passive `wattbench.db` logging of a 77-min Zoom call showed **`10.48 W` avg** (`+5.1 W` over `5.34 W` desk draw), and isolated `/dev/video50` testing proved `v4l2-relayd` alone added **`+2.46 to +3.15 W`** (`113.5%` CPU on battery).
- **Root cause:** Scaling 4-channel 1080p `RGBA` (`4 B/px`) with `videoscale method=lanczos` *before* converting to planar `I420` (`1.5 B/px`) wastes massive CPU. Controlled same-clock A/B (1080p→720p full FOV, `18.8 fps`, keeping `front-color.yaml`, `gamma=1.28`, `videomedian filtersize=5`):
  - Shipped order (`RGBA → lanczos → I420`): **`72.0%` CPU** (`35.7%` SoftISP floor + `36.3%` GStreamer)
  - Reordered (`RGBA → I420 → lanczos`): **`60.8%` CPU (`-15.6%`)**
  - Reordered + bilinear (`RGBA → I420 → bilinear`): **`52.7%` CPU (`-26.8%` total / `-53%` GStreamer overhead)**
  - *(Note: `LIBCAMERA_SOFTISP_MODE=gpu` at 1080p only hits `3.1 fps` in `libcamera 0.7.2`, and requesting `720p` directly from `libcamerasrc` center-crops FOV ~1.5×.)*
- **Files changed:**
  - `/etc/systemd/system/v4l2-relayd@surface-laptop-7.service.d/front.env` (backup: `front.env.bak-pre-reorder`): moved `videoconvert ! video/x-raw,format=I420` ahead of `videoscale method=bilinear`. Verified live `/dev/video50` `1280×720 NV12` capture clean.
- **Upstream status:** Strong 1-line PR candidate for `microsoft-surface-laptop-7-support` (`/etc/v4l2-relayd.d/surface-laptop-7.conf`) once settled on-battery watt delta is measured.
- **Rollback:** Restore `front.env.bak-pre-reorder` and `sudo systemctl restart v4l2-relayd@surface-laptop-7.service`.

### 11. T3 Code `backgroundActivity: battery-saver` + Staged eDP PSR1 (`msm.psr_enabled=1`) (2026-12-21)
- **T3 Code:** Updated environment preference `backgroundActivity.profile` from `"balanced"` → **`"battery-saver"`** via `t3_environment_preferences_update` (T3 `0.1.18-nightly.20261221.6587`). Also discovered `DesktopTelemetryPublisher.ts` hardcoded `lowPowerMode: "unknown"`, submitted T3 feedback, and **MERGED** upstream PR **[pingdotgg/t3code#62557](https://github.com/pingdotgg/t3code/pull/62557)** (`fix(desktop): detect Linux low power mode for host telemetry`, zero-subprocess `dbus-next` + ACPI fallback + `dbus-next` rejected-`Hello` patch, reviewed by Astra + Opus 5.6 and verified + merged by Julius Marminge on 2026-12-22) — once your next T3 Nightly lands, `balanced` will automatically follow Linux `power-saver` mode!
- **eDP PSR1 (ACTIVE & VERIFIED 2026-12-21):**
  - Verified hardware panel support directly on `/dev/drm_dp_aux2`: **`DPCD 0x70..0x73 = 01 01 00 00`** (PSR1 supported on LG `LP138WTA_MP17`).
  - Created pre-PSR Snapper rollback snapshot, staged via `omarchy-boot-cmdline set surface-laptop-7-psr msm.psr_enabled=1` (`/etc/cmdline.d/surface-laptop-7-psr.conf`), rebuilt UKI (`omarchy-boot-rebuild`), and passed `omarchy-lifecycle-dispatch update-verify`.
  - Booted cleanly with zero PSR errors and zero visible stutter/flicker: `ae01000.display-controller` actively runtime-suspends (`54.0%` even with active apps open, vs `0%` before), hitting a new low of **`3.58 W`** (`15.6 h` implied at 15% BL, 60 Hz).
- **Rollback:** `sudo omarchy-boot-cmdline unset surface-laptop-7-psr && sudo omarchy-boot-rebuild` (or boot the pre-PSR Snapper snapshot from the boot menu).

### 12. Samsung PM9B1 NVMe PS4 (`25 ms`) + `cpuidle` `teo` Governor (2026-12-22)
- **NVMe PS4 discovery:** Direct `NVME_IOCTL_ADMIN_CMD` Identify + APST (`0x0C`) query on `MZ9L41T0HBLB-00BMV-SAMSUNG` (`FW HXC75M0Q`) showed `PS3 = 50 mW` (`exlat = 1.8 ms`) and **`PS4 = 5 mW` (`exlat = 19.0 ms`)**. Omarchy's `/etc/udev/rules.d/60-omarchy-nvme-tuning.rules` capped `pm_qos_latency_tolerance_us` at `15000` µs assuming `50–100 ms` PS4 stalls, missing PM9B1's `19 ms` PS4 by 4 ms (`PS3 → PS0 after 0 ms`). Setting `25000` µs immediately programmed **`PS3 → PS4 after 2000 ms`** (`-45 mW` max NVMe idle).
- **`cpuidle` `teo` discovery:** Controlled 8s live comparison showed `menu` mispredicted `cpu-sleep-0` as "too deep" on **`41.7%`** (`11,349`) of entries vs **`27.0%`** (`4,970`) under `teo` (**`-56%`** wasted collapse cycles, ~800 fewer/sec) at identical `91.0%` deep-idle residency.
- **Files changed:**
  - `/etc/udev/rules.d/61-sl7-nvme-ps4.rules` (`ATTR{model}=="MZ9L41T0HBLB-00BMV-SAMSUNG*"` → `pm_qos_latency_tolerance_us="25000"`).
  - `/etc/tmpfiles.d/90-sl7-cpuidle-teo.conf` (`w /sys/devices/system/cpu/cpuidle/current_governor - - - - teo`).
- **Verified combined static floor:** **`2.383 W` (`23.4 h` implied on 55.69 Wh)** at `DPU_susp = 98.4%`, `GPU_susp = 99.1%`, 15% BL, 60 Hz.
- **Rollback:** `sudo rm /etc/udev/rules.d/61-sl7-nvme-ps4.rules /etc/tmpfiles.d/90-sl7-cpuidle-teo.conf && sudo udevadm control --reload`.

---

## Upcoming Upstream Contributions & Experiments

1. **USB-A Runtime PM (`a400000.usb` + `xhci-hcd.1.auto` + `88e3000.phy` + `88e5000.phy`):** Hardware-verified clean (`gcc_usb30_mp_gdsc` + `ss0`/`ss1` PHY GDSCs `off-0`, all 12 ICC votes `0/0`, 0 `dmesg` errors). Root-causing `omarchy-pkgs#5562`'s USB-C `xhci-hcd.2.auto` `-22` suspend failure with Opus 5.6 before hotplug/sleep testing and upstreaming.
2. **Firefox Wayland 60 Hz PSR1 Killer (`+600–800 mW` awake):** Caught via kernel `ftrace` — `firefox-bin (WaylandProxy)` (`136/s`) + `Hyprland` (`143.5/s`) keep `msm_atomic_commit_tail` firing at 60 fps on an unchanged `fb:112` with `GPU_susp=100%`, pinning `DPU_susp=0%` (`self_refresh_active=0`). Root-causing with Astra.
3. **Unlock `CXSD`/`AOSD` deep sleep (`0.383 W` pooled → `< 0.23 W`, `omarchy#22503`):** `clk_ignore_unused`/`pd_ignore_unused` already disproven on `romulus13` (`omarchy#22503`). Next: Bluetooth soft-block (`a98000.serial`) 10-min `deep` suspend A/B, USB-A wakeup test (`pm_test=platform`), and `7.3.0-77` (`96–97%` AOSD in `#3486`) → `7.3.8-26` regression bisect.
4. **Symmetric `ABA` on-battery watt test for reordered `v4l2-relayd` pipeline:** Lock in clean battery-watt delta on flat idle before filing upstream PR to `omacom/omarchy-pkgs` (`microsoft-surface-laptop-7-support`).
5. **Upstream `msm.psr_enabled=1` for SL7:** After 24h+ soak + suspend/resume verification on `7.3.8-26`, propose SL7 PSR1 enablement following Omarchy's Zenbook A14 migration (`1797807424.sh`).
6. **Watch `ae98000.displayport-controller` (`usage=0` on fresh boot):** Re-check after suspend and USB-C plug/unplug to capture an exact reproducer if the DPCD `-110` refcount leak returns on `7.3.8-26`.

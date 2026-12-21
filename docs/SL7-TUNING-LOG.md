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

---

## Complete Changelog of Applied Changes

### 1. Display: Auto 60 Hz on Power Saver / 120 Hz on Balanced+ (2026-12-19)
- **Measured win:** **`-1.62 W` (`-23.5%`, `+2.5 h`)** in controlled A/B (`#4: hz-test-120` `6.89 W` → `#5: hz-test-60` `5.28 W`).
- **Files changed:**
  - `~/.local/bin/omarchy-power-refresh` (also in `wattbench/scripts/omarchy-power-refresh`)
  - `~/.config/omarchy/plugins/dxyz.power/Panel.qml` (cloned from `omarchy.power`; added native `60 Hz on Power Saver` toggle, `usage.json` battery history fallback, and `Hyprland.onRawEvent` re-apply on `configreloaded`/`monitoradded`)
- **Upstream status:** Matches Omarchy discussion [omacom/omarchy#19747](https://github.com/omacom/omarchy/discussions/19747).
- **Rollback:** Toggle off in the top-right Power popup, or `omarchy plugin enable omarchy.power && omarchy plugin disable dxyz.power`.

### 2. Wi-Fi Power Save ON (`wlP4p1s0`, Qualcomm FastConnect 7800 / `ath12k_wifi7_pci`) (2026-12-19)
- **Measured win:** **`-0.21 W`** (`#6` → `#7`), gateway ping unchanged (`22.6 ms` → `22.1 ms`, `0%` loss).
- **Files changed:**
  - `/etc/NetworkManager/conf.d/zz-sl7-wifi-powersave.conf` (`wifi.powersave = 3`, overriding Omarchy's global `omarchy-wifi-powersave.conf` which disables PS for Intel BE200/BE211)
- **Upstream status:** Candidate for `microsoft-surface-laptop-7-support` (same pattern as Omarchy's `install/hardware/asus/fix-asus-zenbook-14-ux3480qa-power.sh`).
- **Rollback:** `sudo rm /etc/NetworkManager/conf.d/zz-sl7-wifi-powersave.conf && sudo nmcli general reload`.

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
- **Temporary local bridge (self-expiring):**
  - `/usr/lib/systemd/system-sleep/sl7-pcie-parf-mask` (restores `0x7f800002` on `post` resume only if extra bits are unmasked; auto-no-ops once `7.3.8-26+` is installed).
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

---

## Upcoming Upstream Contributions & Experiments

1. **System update + reboot (`linux-omarchy 7.3.8-26` + `microsoft-surface-laptop-7-support 1-7`):** Picks up merged `#6149` (`3112`), SoundWire/LPASS sleep PM (`#6255`), Superwhisper sleep hook (`ADSP/DDR=99.9%`), and `glink-edge` wakeup fix (`#23634`), and clears the stuck `ae98000.displayport-controller` (`usage=8`) leak.
2. **Test eDP PSR1 (`msm.psr_enabled=1`):** Already patched in `linux-omarchy` (`2146` + `3088`). Projected **-0.45 to -0.80 W** awake on static screens — once verified clean on SL7 (`LP138WTA_MP17`), upstream candidate to enable by default on SL7 in `omacom/omarchy`!
3. **Investigate & upstream `pinctrl-sm8550-lpass-lpi` sleep PM:** Omarchy `PR #6255` patched `pinctrl-sm8650-lpass-lpi` (`3115`) for Glymur, missing SL7's `6e80000.pinctrl` (`pinctrl-sm8550-lpass-lpi`).
4. **Unlock `CXSD`/`AOSD` deep sleep (`0.18–0.22 W`):** A/B test BT UART (`a98000.serial`) & USB wakeup flags after updating to `7.3.8-26` + `sl7-support 1-7`.
5. **Upstream `pcie-qcom` static 2,092 MHz LPDDR5x pin (`pcie-qcom.c:1806`):** `qcom_pcie_icc_opp_update()` statically votes `7,876 MB/s` for NVMe Gen4×4 100% of awake time (pinning DDR at 2,092.8 MHz instead of 200–547 MHz and LLCC at 600 MHz instead of 300 MHz). Biggest remaining upstream Snapdragon X awake idle gap vs. Windows!
6. **Upstream `ae98000.displayport-controller` DPCD `-110` runtime PM refcount leak (`usage=8`):** Leaves `ae00000.display-subsystem` & `dispcc` active 95% of uptime after a failed DPCD read on a disconnected USB-C port.

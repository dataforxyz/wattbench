# Surface Laptop 7 (`x1e80100` / X1P-64-100) — Omarchy Linux Power Tuning Log

Hardware: **Microsoft Surface Laptop 7 (13.8", `microsoft,romulus13`, `qcom,x1e80100` 10-core X1P-64-100, 55.4 Wh pack, LG `LP138WTA_MP17` 2304×1536@120Hz)**
OS / Baseline Kernel: **Omarchy 4.6.1 / `linux-omarchy 7.3.6-47-omarchy` (`aarch64`)**
Goal: Beat Windows' floor (`~2.3–2.5 W` awake idle / `~0.23 W` Modern Standby sleep) using clean, reproducible, upstreamable fixes.

---

## Wake regression (2026-12-22)

**Keep the SL7 PSR override removed on 7.3.8-26-omarchy.** The PSR measurements below are historical. The laptop woke from overnight deep sleep with a lit black panel. Cycling DPMS and switching 60 → 120 → 60 Hz did not restore the picture.

| Boot | PSR override | Deep sleep exits | DPU encoder timeouts |
|---|---|---:|---:|
| `c2c7b8e9` | absent | 3 | 0 |
| `6ebd0184` | enabled | 1 | 7 before sleep |
| `e9f7e86a` | removed | 1 at initial retest | 0 at initial retest |

After removing the override and rebuilding, we verified the running command line and the user confirmed a normal lock screen and desktop after a short deep sleep. NVMe latency tolerance (25000 µs), CPU idle governor (`teo`) and Wi-Fi power saving remained in place. An SPI HID resume timeout also occurred on the successful wake. The display failure remains consistent with PSR, though the short test does not establish overnight reliability or prove the driver cause.

### Driver investigation

The kernel reports `Unknown panel LGD 0x0780, using conservative timings` (EDID string `LP138WTA_MP17`). Both `edp_msa_ignore` (`DPCD 0x107 = 0x90`, bit 7 set) and `edp_seamless_vtotal` are enabled, so a 60 → 120 → 60 Hz switch leaves the link running. Before sleep on the PSR boot (`6ebd0184`), the kernel logged 7 occurrences of `[drm:dpu_encoder_virt_atomic_disable:1541] [dpu error]enc40 timeout pending` (0 on non-PSR boots `c2c7b8e9` and `e9f7e86a`). During the black-screen wake, `grim` captured a nonuniform compositor framebuffer (proving Hyprland rendered normally while the panel stayed dark), zero DRM/DP/DPU errors were logged on resume, and an attempted output disable/re-enable also failed to restore the picture (Hyprland reported the panel enabled, so a full `VREG_EDP_3P3` power cycle past `panel_edp`'s 1000 ms autosuspend could not be confirmed).

Two hypotheses remain open after reviewing the Omarchy patches. Patch 3060 (`DP_MSA_TIMING_PAR_IGNORE_EN`) changes how the panel handles timing information alongside PSR1, and patch 3088 only resets `PSR1_SUPPORTED` when `REG_PSR_CMD & (PSR_ENTER | PSR_EXIT)` is pending (never clearing `DPCD 0x170` on disable). No panel status was captured during the failure, so neither mechanism is confirmed. If it recurs, record `/dev/drm_dp_aux2` DPCD registers `0x107`, `0x170`, `0x2006`, `0x2008` and `/sys/kernel/debug/dri/1/state` before resetting the output. Reserve any PSR comparison with `msm.edp_msa_ignore=0` for a separate one-shot test boot with a known working fallback.

*Overnight sleep residency (`wattbench.db` session `#17`, 8.56 h `deep` on AC `56% → 80%`):* `APSS 99.99%`, `DDR 99.88%`, `ADSP 99.89%`, `CDSP 100.00%`, **`CXSD 0.00%`, `AOSD 0.00%`**. (Session `#18`, 32 s non-PSR retest: `APSS 85.19%`, `DDR 85.18%`, `ADSP 98.64%`, `CDSP 100%`, `CXSD 0%`, `AOSD 0%`.)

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
| **Day 4 PSR1 + NVMe PS4 + `teo` + Wi-Fi PS** *(PSR rolled back)* | **`2.383 W`** (15% BL, 60 Hz, static) | **`23.4 h`** (on 55.69 Wh) | Historical PSR peak (`DPU_susp = 98.4%`, `GPU_susp = 99.1%`); PSR rolled back after overnight black-screen wake |
| **Day 4 Active Work (No PSR, `7.3.8-26`, 55% BL)** (`#17` → `#18`) | **`5.07 W`** → **`4.48 W`** (`p10 4.05 W`) | **`11.0 h`** → **`12.4 h`** | Matched to `#16` (55% BL, 60 Hz): **`-1.74 W`** vs Day 3 `#16` (`6.22 W`), `GPU_susp = 92.3%`, `cpu-sleep-0 = 93.3%`, IRQs `2,924/s`, Dark Reader off, `WaylandExternalBeginFrameSource` (`0.0 sw/s` hidden) |

---

## Upstream PR & Issue Tracker

*Last refreshed: 2026-12-22*

| Item | Type | Repo | Summary | Filed | Status | Merged / Closed | Notes |
|---|---|---|---|---|---|---|---|
| [#6149](https://github.com/omacom/omarchy-pkgs/issues/6149) → [#6163](https://github.com/omacom/omarchy-pkgs/pull/6163) | Issue → PR | `omacom/omarchy-pkgs` | `pcie-qcom`: restore `PARF_INT_ALL_MASK` after resume (`~300/s` unhandled IRQs → `0/s`) | 2026-12-19 | **MERGED** | 2026-12-20 | Shipped in `linux-omarchy-aarch64 7.3.8-25`/`-26` (patch `3112`); live-verified `0/s` IRQs after resume |
| [#62557](https://github.com/pingdotgg/t3code/pull/62557) | PR | `pingdotgg/t3code` | `fix(desktop)`: detect Linux OS `lowPowerMode` for host telemetry (zero-subprocess `dbus-next` + ACPI fallback + `dbus-next` rejected-`Hello` patch) | 2026-12-21 | **MERGED** | 2026-12-22 | Merged to `main`; `balanced` background activity will auto-follow Linux `power-saver` in next T3 build |
| [#6379](https://github.com/omacom/omarchy-pkgs/pull/6379) | PR | `omacom/omarchy-pkgs` | `microsoft-surface-laptop-7-support (1-8)`: convert to `I420` before `Lanczos` scaling on front camera (`-10%` live CPU, identical noise floor) | 2026-12-22 | **OPEN** | — | Astra impl + Opus 5.6 APPROVE; Greptile **5/5**; awaiting workflow approval & maintainer review |
| [#6380](https://github.com/omacom/omarchy-pkgs/pull/6380) | PR | `omacom/omarchy-pkgs` | `linux-omarchy-aarch64`: add LG `LP138WTA_MP17` (`LGD 0x0780`) `panel-edp` entry + full 256-byte EDID (SL7 13.8") | 2026-12-22 | **OPEN** | — | Astra impl + Opus 5.6 APPROVE; Greptile **5/5**; awaiting workflow approval & maintainer review |
| [#6387](https://github.com/omacom/omarchy-pkgs/pull/6387) | PR | `omacom/omarchy-pkgs` | `linux-omarchy-aarch64`: skip dead platform xHCI hosts in suspend/resume (`-22` sleep blocker fix, with DWC3 runtime-resume ordering) | 2026-12-22 | **OPEN** | — | Astra impl + Opus 5.6 APPROVE (`-Werror` compiled, 11/11 checks); cross-linked with `#6380`/`#6388` |
| [#6388](https://github.com/omacom/omarchy-pkgs/pull/6388) | PR | `omacom/omarchy-pkgs` | `linux-omarchy-aarch64`: port `2354` QMP PHY clock guard to `phy-qcom-qmp-usb.c` (closes `2356` DWC3 reset race) | 2026-12-22 | **OPEN** | — | Astra impl + Opus 5.6 APPROVE (`-Werror` compiled, 11/11 checks); cross-linked with `#6380`/`#6387` |

*(Also filed separately: [omacom/omarchy#24044](https://github.com/omacom/omarchy/issues/24044) — `superwhisper-bin` ONNX Runtime offline-CPU `SIGABRT`, OPEN.)*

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
- **Upstream status:** **PR FILED!** **[omacom/omarchy-pkgs#6379](https://github.com/omacom/omarchy-pkgs/pull/6379)** (`microsoft-surface-laptop-7-support (1-8): convert to I420 before scaling front camera`, implemented by Astra, adversarially reviewed by Opus 5.6).
  - **Key quality/noise finding from Opus 5.6 review:** Synthetic white-noise + correlated-noise + photo-crop testing in GStreamer 1.28.10 proved `I420 → Lanczos` preserves **identical** noise rejection (`20.89` vs `20.90` Y std dev after 5-px median, `0.24/255` mean luma diff) while cutting ~35% of GStreamer overhead (`67.07% → 60.60%` live CPU, `35.71 → 32.26 ms/frame` across 6 forward+reverse runs @ `18.78 fps`), whereas `bilinear` left `+18%` more white noise (`24.75`). Therefore upstream PR `#6379` keeps `method=lanczos` with zero quality regression.
- **Rollback:** Restore `front.env.bak-pre-reorder` and `sudo systemctl restart v4l2-relayd@surface-laptop-7.service`.

### 11. T3 Code `backgroundActivity: battery-saver` + Staged eDP PSR1 (`msm.psr_enabled=1`) (2026-12-21)
- **T3 Code:** Updated environment preference `backgroundActivity.profile` from `"balanced"` → **`"battery-saver"`** via `t3_environment_preferences_update` (T3 `0.1.18-nightly.20261221.6587`). Also discovered `DesktopTelemetryPublisher.ts` hardcoded `lowPowerMode: "unknown"`, submitted T3 feedback, and **MERGED** upstream PR **[pingdotgg/t3code#62557](https://github.com/pingdotgg/t3code/pull/62557)** (`fix(desktop): detect Linux low power mode for host telemetry`, zero-subprocess `dbus-next` + ACPI fallback + `dbus-next` rejected-`Hello` patch, reviewed by Astra + Opus 5.6 and verified + merged by Julius Marminge on 2026-12-22) — once your next T3 Nightly lands, `balanced` will automatically follow Linux `power-saver` mode!
- **eDP PSR1 (rolled back 2026-12-22 after failed wake):**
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

### 13. Firefox Dark Reader Disabled + `WaylandExternalBeginFrameSource` Live-Verified + Ardia HW Video Decode (2026-12-22)
- **Firefox 60 Hz empty-commit wakeups (`WaylandProxy`):** Kernel `ftrace` caught `firefox-bin (WaylandProxy)` (`136–255/s`) + `Hyprland` (`143.5/s`) driving 60 Hz `msm_atomic_commit_tail` commits on an unchanged framebuffer with `GPU_susp=100%` (Hyprland `0.57.2` `Renderer.cpp:2999-3012` commits on empty damage to service `wl_surface.frame` callbacks). Code audit pointed to Dark Reader `4.9.137`'s perpetual `rAF` stylesheet-polling fallback (`darkreader#1125`). User disabled Dark Reader completely; Firefox `WaylandProxy` immediately dropped from `136–255/s` to `< 20/s` (absent from top wakeups).
- **Hidden Chromium/Electron `VizCompositorTh` (`62.5 Hz` → `0.0/s` — Chromium OK, Electron REVERTED!):** Hyprland `0.57.2` already sends `XDG_TOPLEVEL_STATE_SUSPENDED` (`xdg-shell v7` + `wp_presentation v2`) on hidden `special:*` workspaces, and `--enable-features=WaylandExternalBeginFrameSource` dropped hidden `VizCompositorTh` from `64.5 sw/s → 0.0 sw/s` on Chromium (`web.whatsapp.com`) and `63.0 sw/s → 0.0 sw/s` on Grok Bot. **However, on Electron (`grok-bot`), `WaylandExternalBeginFrameSource` caused visible UI freezing/stalling** — immediately reverted from all Electron apps (`grok-bot`, `slack`, `t3code`), keeping it only on Chromium 159 (`~/.config/chromium-flags.conf`) for now. `ardia` (GPUI + Chromium 159) already runs at **`0.0 sw/s`** natively without the flag!
- **Ardia hardware video decode (`qcom-iris-decoder`):** Verified `/usr/lib/ardia/ardia` compiles in `V4L2VideoDecoder` + `AcceleratedVideoDecodeLinuxGL` / `AcceleratedVideoDecodeLinuxZeroCopyGL` / `AcceleratedVideoEncoder`, but `/usr/share/applications/ardia.desktop` launched without video acceleration flags. Added clean user override `~/.local/share/applications/ardia.desktop` passing `--use-angle=gles-egl --enable-features=AcceleratedVideoDecodeLinuxGL,AcceleratedVideoDecodeLinuxZeroCopyGL,AcceleratedVideoDecoder,AcceleratedVideoEncoder` (takes effect next Ardia launch).
- **Files changed:**
  - `~/.config/chromium-flags.conf`: appended `,WaylandExternalBeginFrameSource` to `--enable-features=...` (Chromium 159 only)
  - `~/.local/bin/omarchy-app-space`: added `--use-angle=gles-egl --force-prefers-reduced-motion` for Slack (no `WaylandExternalBeginFrameSource`)
  - `~/.local/share/applications/ardia.desktop`: Adreno GLES-EGL + Qualcomm Iris V4L2 hardware video decode/encode flags
- **Rollback:** Remove `,WaylandExternalBeginFrameSource` from `~/.config/chromium-flags.conf` and `rm ~/.local/share/applications/ardia.desktop`.

---

## Upcoming Upstream Contributions & Experiments

1. **USB Runtime PM & `-22` Suspend Fix (`xhci-plat.c` + `phy-qcom-qmp-usb.c`) — TWO PRs FILED!**
   - **[omacom/omarchy-pkgs#6387](https://github.com/omacom/omarchy-pkgs/pull/6387)** (`linux-omarchy-aarch64 (7.3.8-27): skip dead platform xHCI hosts during suspend and resume`): Fixes the `platform_pm_suspend returns -22` sleep blocker (`omacom/omarchy#18970`, `omacom/omarchy-pkgs#5562`) by checking `HCD_DEAD(hcd)` across system & runtime PM while preserving paired `XHCI_SUSPEND_RESUME_CLKS` gating. **Key review catch (Opus 5.6):** Caught that placing `HCD_DEAD(hcd)` *before* `if (pm_runtime_suspended(dev)) pm_runtime_resume(dev)` would leave parent DWC3 clock-gated during `dwc3_suspend_common()` on devices with USB runtime PM = `auto` (SL8, SP12, `qualcomm-glymur-power`), risking a bus stall or SoC reset; moved `HCD_DEAD` below `pm_runtime_resume()` and above `is_mtk_v2`. Compile-tested with `KCFLAGS=-Werror` + 11/11 repo checks; hardware boot/suspend test pending.
   - **[omacom/omarchy-pkgs#6388](https://github.com/omacom/omarchy-pkgs/pull/6388)** (`linux-omarchy-aarch64 (7.3.8-27): keep Qualcomm QMP USB PHY clocks on until phy_power_on()`): Split into an independent PR; ports Omarchy patch `2354` to `phy-qcom-qmp-usb.c` (closing the `2356` pipe-clock reordering race during DWC3 core reset, to be dropped together with `2356`). Compile-tested with `KCFLAGS=-Werror` + 11/11 repo checks; hardware boot/suspend test pending.
   - *(All three kernel PRs `#6380`, `#6387`, `#6388` are independent branches atop `master` and cross-linked for rebase/renumbering as each merges. Both `#6379` and `#6380` passed Greptile 5/5 with zero defects.)*
2. **`panel-edp.c`: Add `LGD 0x0780` (`LP138WTA_MP17`) to `edp_panels[]` — PR FILED!** **[omacom/omarchy-pkgs#6380](https://github.com/omacom/omarchy-pkgs/pull/6380)** (patch `3116`, Astra implemented + Opus 5.6 approved, Greptile 5/5, includes full 256-byte EDID and eliminates the `WARNING: drivers/gpu/drm/panel/panel-edp.c:829` boot splat on SL7 13.8", matching `2793`, `2160`, and `3062`).
3. **Unlock `CXSD`/`AOSD` deep sleep (`0.383 W` pooled → `< 0.23 W`, `omarchy#22503`):**
   - Overnight session `#17` (8.56 h) confirmed `APSS 99.99% / DDR 99.88% / ADSP 99.89% / CDSP 100%` with `CXSD 0% / AOSD 0%`.
   - **Ruled out (2026-12-22, Session `#19`, 140.2 s `deep` sleep):** Unbinding I²C8 touchscreen `8-0034` (`i2c_hid_of`, Astra's #1 DTB 97 suspect `omarchy-pkgs#4464`) still yielded `APSS = 100%`, `DDR = 100%`, `ADSP ~100%`, `CDSP = 100%`, **`CXSD = 0`, `AOSD = 0`**. (`8-0034` cleanly auto-rebound in `< 1 s` on wake.)
   - **Three concrete live suspend/resume anomalies captured on `7.3.8-26` (both boot sleep & Session `#19`):**
     1. **NEW `7.3.8-26` (PR `#6255`) kernel `WARNING` on every resume:** `drivers/base/regmap/regcache.c:530` (`regcache_sync_region`) via `swrm_runtime_resume` (`3113`) → `wsa_macro_runtime_resume` (`3114`) → `pm_clk_resume` → `fsgen_gate_enable [snd_soc_lpass_va_macro]` — `va_macro` regmap is still `cache_only` when `wsa_macro` prepares `fsgen` during `pm_runtime_force_resume`.
     2. **`qcom-pcie 1c08000.pcie: Timeout waiting for L2 entry! LTSSM: 0x11`** (Wi-Fi PCIe RC failing L2 entry on every suspend, followed on resume by `hwmon69: PM: parent phy0 should not be sleeping` + `debugfs: 'simulate_fw_crash' already exists`).
     3. **`spi_hid_of spi1.0: no reset response after power up` / `Resume failed: -110`** on every wake (unused SPI touchscreen node still bound with `VREG_TOUCH` enabled on an I²C8-touch unit).
   - **Next suspects to test:** `1c08000.pcie` Wi-Fi L2 failure + Bluetooth (`rfkill block bluetooth`), `spi1.0` (`VREG_TOUCH`), and DTB suspects `#4203` (DTB 90, CL5) / `#3468` (DTB 65, GIC LPI).
4. **SL7 panel self-refresh:** Hold enablement pending a driver fix (`LGD 0x0780` `enc40 timeout pending` + `DPCD 0x107/0x170/0x2006/0x2008` capture on a one-shot test boot) and successful repeated short + overnight lid-close tests on `romulus13`.
5. **Watch `ae98000.displayport-controller` (`usage=0` on fresh boot):** Re-check after suspend and USB-C plug/unplug to capture an exact reproducer if the DPCD `-110` refcount leak returns on `7.3.8-26`.
6. **Optional work-safe battery checks:** Compare Firefox vs Ardia/Chromium same-page & video watt draw once Ardia restarts with the new Qualcomm Iris V4L2 hardware decode flags (`~/.local/share/applications/ardia.desktop`); check upstream Hyprland `Renderer.cpp:2999-3012` empty-damage `wl_surface.frame` commit behavior.

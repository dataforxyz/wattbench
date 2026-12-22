# Experiments, Regressions & Technical Findings

Deep-dive diagnostics, ruled-out hypotheses, and safety warnings from our Surface Laptop 7 (`microsoft,romulus13`, `X1P-64-100`) tuning work — documented so others don't repeat dead ends or hit the same regressions.

Back to [README](../README.md) · [Applied Tuning Log](SL7-TUNING-LOG.md) · [Upstream Tracker](UPSTREAM-TRACKER.md)

---

## 1. WARNING: eDP PSR1 (`msm.psr_enabled=1`) Overnight Wake Black Screen (2026-12-22)

> **Status: ROLLED BACK & ON HOLD.** Keep `msm.psr_enabled` removed on the default UKI on `7.3.8-26-omarchy` until a driver fix is proven across repeated short and overnight suspends.

### What happened
- Enabling `msm.psr_enabled=1` unlocked `ae01000.display-controller` runtime suspend up to **`98.4%`** and produced our historical low of **`2.383 W` (`23.4 h` implied)** at 15% brightness / 60 Hz with zero flicker or stutter while awake.
- However, after its first overnight `deep` sleep (`boot 6ebd0184`, 8.56 h on AC `56% → 80%`), the laptop woke with a **lit black eDP panel**.
- Cycling DPMS, switching `60 → 120 → 60 Hz`, and disabling/re-enabling `eDP-1` in Hyprland did **not** restore the picture.
- `grim` captured a nonuniform compositor framebuffer (proving Hyprland was alive and rendering normally while the panel stayed dark).

### Boot comparison

| Boot | PSR override | Deep sleep exits | DPU `enc40 timeout pending` |
|---|---|---:|---:|
| `c2c7b8e9` | absent | 3 | 0 |
| `6ebd0184` | enabled | 1 (black screen) | **7 before sleep** |
| `e9f7e86a` | removed | 3 (normal wake) | 0 |

### Driver findings & open hypotheses
- `panel-edp` reported `Unknown panel LGD 0x0780, using conservative timings` (EDID `LP138WTA_MP17`; upstream fix filed in [omarchy-pkgs#6380](https://github.com/omacom/omarchy-pkgs/pull/6380)).
- Both `edp_msa_ignore` (`DPCD 0x107 = 0x90`, bit 7 set) and `edp_seamless_vtotal` are active, so refresh-rate changes leave the link up.
- Two open Omarchy patch suspects:
  1. **Patch `3060`** (`DP_MSA_TIMING_PAR_IGNORE_EN`) changes panel timing handling alongside PSR1.
  2. **Patch `3088`** only resets `PSR1_SUPPORTED` when `REG_PSR_CMD & (PSR_ENTER | PSR_EXIT)` is pending, never clearing `DPCD 0x170` on disable.
- **Next test protocol (deferred to a one-shot test boot):** Capture `/dev/drm_dp_aux2` DPCD registers `0x107`, `0x170`, `0x2006`, `0x2008` and `/sys/kernel/debug/dri/1/state` before resetting the output, and test `msm.psr_enabled=1 msm.edp_msa_ignore=0`.

---

## 2. Deep Sleep `CXSD = 0` / `AOSD = 0` — SOLVED! (`0% → 100.00% CXSD & AOSD`, 2026-12-22)

> **BREAKTHROUGH (Session `#22`, 2026-12-22):** Fixing `wattbench`'s pre-sleep `hwmon` probe immediately jumped this exact Surface Laptop 7 (`7.3.8-26-omarchy`, PipeWire + WirePlumber + Superwhisper ALL running normally) from **21 consecutive sleeps at `0.00% CXSD / 0.00% AOSD`** to:
> - **`APSS`: `100.00%`** (`46.739 s`)
> - **`DDR`: `100.00%`** (`46.739 s`)
> - **`CXSD`: `99.998%`** (`46.738 s`, `0 → 1`!)
> - **`AOSD`: `99.997%`** (`46.738 s`, `0 → 1`!)
> - **`WARNING: drivers/base/regmap/regcache.c:530`: `0` (completely gone!)**

### Exact root cause (two halves: userspace trigger + two kernel bugs)
1. **The trigger (`hwmon67`/`hwmon68` `wsa884x`):** `wattbench/collectors.py` (`collect_thermals_and_fan()`) read `temp1_input` on *every* `hwmon` before filtering by name — including `wsa884x` speaker amps (`hwmon67`/`hwmon68`). Reading `hwmon67/temp1_input` wakes the entire audio chain (`wsa884x` → `6b10000.soundwire` → `6b00000.codec` → `6d44000.codec` → `6e80000.pinctrl`) for **> 3 seconds**. Because the pre-sleep hook ran `< 0.5 s` before `PM: suspend entry`, `dpm_prepare()` then blocked runtime suspend while the whole LPASS chain was still active!
2. **Kernel Bug A (`pinctrl-sm8550-lpass-lpi.c` missing `SYSTEM_SLEEP_PM_OPS`):** Omarchy patch `3115` (PR `#6255`) added `pm_runtime_force_suspend/resume` only to `pinctrl-sm8650-lpass-lpi.c` (Glymur), omitting `pinctrl-sm8550-lpass-lpi.c` (`6e80000.pinctrl` on all Snapdragon X1E80100 / X1P-64-100 laptops). So whenever *any* `hwmon` reader (`lm-sensors`, `btop`, bar temp widgets, `wattbench`) or audio stream stopped within 3 s of lid-close, `6e80000.pinctrl` stayed active across the entire sleep, holding `LPASS_HW_MACRO` + `LPASS_HW_DCODEC` on the ADSP and forcing `CXSD = 0` / `AOSD = 0` all night!
3. **Kernel Bug B (missing clock PM device links → `regcache.c:530` `WARN_ON`, `omarchy-pkgs#6383`):** On boots hitting the 10 s deferred-probe timeout before modular SoundWire/LPASS drivers probe, `fw_devlink` drops the `VA → WSA/RX/TX → SoundWire` clock device links. When audio is active at suspend entry, `VA` gets force-suspended (`cache_only=true`) while its `runtime_status` stays `RPM_ACTIVE`; on resume, `SoundWire` resumes *before* `VA`, causing `fsgen_gate_enable()` to hit `WARN_ON(map->cache_only)` at `regcache.c:530`.

**Fixes:**
- **Immediate userspace fix (`wattbench` commit `87d2804`):** `collect_thermals_and_fan()` now skips any `hwmon` whose parent device has `runtime_status == "suspended"` and filters sensor names before opening `temp*_input`, and `sleep-hook` now uses a minimal `collect_sleep_snapshot()` (`timestamp`, `system`, `battery`, `qcom_stats` only).
- **Permanent kernel fixes (PRs opened on `omacom/omarchy-pkgs`):**
  1. **[omarchy-pkgs#6399](https://github.com/omacom/omarchy-pkgs/pull/6399):** Backports mainline `d4a6257af491` + `55d571be69fa` moving `pm_runtime_force_suspend/resume` into the common `pinctrl-lpass-lpi.c` driver (covering SM8550/X1E/X1P and all LPASS LPI SoCs).
  2. **[omarchy-pkgs#6400](https://github.com/omacom/omarchy-pkgs/pull/6400):** Adds explicit `device_link_add(..., DL_FLAG_AUTOREMOVE_CONSUMER)` for `fsgen`/`iface` clock suppliers in `lpass-{rx,tx,wsa}-macro.c` and `drivers/soundwire/qcom.c` (fixes `omarchy-pkgs#6383`).

### Hypotheses tested & ruled out along the way

| Suspect | Test Performed | Result |
|---|---|---|
| Dropping `clk_ignore_unused pd_ignore_unused` | Tested on `romulus13` (`omarchy#22503`) | `CXSD = 0`, `AOSD = 0` (`0.385 W`) |
| **I²C8 touchscreen `8-0034` (`omarchy-pkgs#4464`, DTB 97)** | Session `#19` (`140.2 s` `deep` sleep with `8-0034` unbound from `i2c_hid_of`) | `APSS/DDR 100%`, **`CXSD = 0`, `AOSD = 0`** (cleanly auto-rebound in `< 1 s`) |
| **SPI touchscreen `spi1.0` (`VREG_TOUCH`)** | Session `#20` (`86.2 s` `deep` sleep with `spi1.0` unbound, `VREG_TOUCH = disabled`, `users = 0`) | Cleared `-110` wake error, but **`CXSD = 0`, `AOSD = 0`** |
| **Bluetooth (`hci0` / `a98000.serial`)** | Session `#20` (`rfkill block bluetooth`) | **`CXSD = 0`, `AOSD = 0`** |
| **Local Wi-Fi PCIe `power/control=auto` rule** | Session `#20` (`0004:01:00.0/power/control = on`) | `1c08000.pcie` **still** failed L2 entry; **`CXSD = 0`, `AOSD = 0`** |
| **Idle LPASS Q6PRM clocks (`LPASS_HW_MACRO`/`DCODEC`)** | Direct sysfs read of `/sys/kernel/debug/clk/*/clk_enable_count` without reading `clk_summary` *(note: reading `clk_summary` itself transiently wakes clock controllers via `pm_runtime_get_sync`!)* | All LPASS clocks `enable=0 prepare=0` when audio is idle |
| **Stopping entire userspace audio stack (`superwhisper` + `pipewire` + `wireplumber`)** | Session `#21` (`~50 s` `deep` sleep with all 7 LPASS devices verified `suspended usage=0` *before* `systemctl suspend -i`) | **Breakthrough:** Even with zero audio daemons running, kernel `dpm_suspend()` *itself* woke `6b10000.soundwire` → `6b00000.codec` → `6d44000.codec` → **`6e80000.pinctrl` (`active usage=4` on wake!)**, fired the `regcache.c:530` `WARNING` a 4th time, and kept **`CXSD = 0`, `AOSD = 0`**. Proves `pinctrl-sm8550-lpass-lpi` (`6e80000.pinctrl`) missing `SYSTEM_SLEEP_PM_OPS` cannot be worked around from userspace alone! |

### Active Live Suspend/Resume Bugs Caught (3/3 Sleeps on `7.3.8-26`)
1. **PR `#6255` (`3113`/`3114`) kernel `WARNING` on every resume (`t=152.4s`, `6003.9s`, `6760.4s`):**
   ```text
   WARNING: drivers/base/regmap/regcache.c:530 at regcache_sync_region+0x364/0x3d8
   swrm_runtime_resume [soundwire_qcom] (3113)
     → wsa_macro_runtime_resume [snd_soc_lpass_wsa_macro] (3114)
       → pm_clk_resume → fsgen_gate_enable [snd_soc_lpass_va_macro]
         → regcache_sync_region()
   ```
   Under active root-cause analysis for an upstream fix.
2. **Wi-Fi PCIe L2 entry timeout on every suspend (`t=150.78s`, `6002.18s`, `6758.70s`):**
   `qcom-pcie 1c08000.pcie: Timeout waiting for L2 entry! LTSSM: 0x11` (followed on resume by `hwmon hwmon69: PM: parent phy0 should not be sleeping` and `debugfs: 'simulate_fw_crash' already exists`). Under active root-cause analysis.
3. **Unused SPI touchscreen wake timeout:**
   `spi_hid_of spi1.0: no reset response after power up` / `Resume failed: -110` on every wake when bound on an I²C8-touch unit.

---

## 3. WARNING: `WaylandExternalBeginFrameSource` Freezes Electron Apps (2026-12-22)

- Hyprland `0.57.2` properly sends `XDG_TOPLEVEL_STATE_SUSPENDED` on hidden `special:*` workspaces.
- Adding `--enable-features=WaylandExternalBeginFrameSource` dropped hidden `VizCompositorTh` context switches from **`62–64.5 sw/s → 0.0 sw/s`** on both Chromium 159 (`web.whatsapp.com`) and Electron (`grok-bot`).
- **Regression:** On Electron (`grok-bot`), the flag caused visible UI freezing/stalling.
- **Action taken:** Immediately reverted from all Electron apps (`grok-bot`, `slack`, `t3code`); kept **only** on Chromium 159 (`~/.config/chromium-flags.conf`).
- **Note:** `ardia` (GPUI + Chromium 159) already runs at **`0.0 sw/s`** hidden natively without this flag.
- **Flag pitfall:** `/usr/bin/grok-bot` passes `--enable-features=UseOzonePlatform,WaylandWindowDecorations` before reading `grok-bot-flags.conf`; passing a second `--enable-features=` overrides the first, so always merge features into one flag.

---

## 4. Front Camera (`v4l2-relayd`) Pipeline Quality vs CPU Study (2026-12-21 – 2026-12-22)

- Passive `wattbench.db` telemetry of a 77-minute Zoom call showed **`10.48 W` avg** (`+5.1 W` over `5.34 W` desk draw), with `v4l2-relayd` alone adding **`+2.46 to +3.15 W`** (`113.5%` CPU on battery).
- Root cause: shipped `v4l2-relayd` scaled 4-channel 1080p `RGBA` (`4 B/px`) with `videoscale method=lanczos` *before* converting to planar `I420` (`1.5 B/px`).
- **Live OV02C10 benchmark** (6 forward+reverse runs, 12 s each, 1920×1080 → 1280×720 @ `18.78 fps`, GStreamer `1.28.10`, `libcamera 0.7.2-4`):
  - Shipped (`RGBA → Lanczos → I420`): **`67.07%` CPU** (`35.71 ms/frame`)
  - Reordered (`RGBA → I420 → Lanczos`): **`60.60%` CPU** (`32.26 ms/frame`, **`-9.6%` total / ~35% GStreamer reduction**)
  - Reordered + bilinear (`RGBA → I420 → bilinear`): **`56.24%` CPU** (`29.93 ms/frame`)
- **Synthetic noise & picture-quality check (Opus 5.6 review):**
  - `RGBA → Lanczos`: `20.90` Y std dev after 5-px median
  - `I420 → Lanczos`: **`20.89`** Y std dev (`0.24 / 255` mean luma diff — **identical quality**)
  - `I420 → bilinear`: **`24.75` (`+18%` more white noise)**
- **Decision:** Upstream PR [omarchy-pkgs#6379](https://github.com/omacom/omarchy-pkgs/pull/6379) uses **`I420 → Lanczos`** (zero quality regression, Greptile **5/5**).
- *(Also verified: `LIBCAMERA_SOFTISP_MODE=gpu` only reaches `3.1 fps` at 1080p in `libcamera 0.7.2`, and requesting 720p directly from `libcamerasrc` center-crops FOV ~1.5×.)*

---

## 5. Other Useful Negative Results

- **`pcie_aspm = powersave` / `powersupersave`:** Tested and rejected (`#14` `4.52 W` default vs `#13` `4.68 W` powersupersave) — both NVMe and Wi-Fi already negotiate `L1`, `L1.1`, and `L1.2` under `default`.
- **Firefox 60 Hz empty-damage commits (`WaylandProxy`):** Kernel `ftrace` traced `136–255/s` `firefox-bin (WaylandProxy)` + `143.5/s` `Hyprland` wakeups (`GPU_susp = 100%`, zero buffer damage) to Hyprland `0.57.2` `Renderer.cpp:2999-3012` (`// hack: schedule frame events` firing `AQ_SCHEDULE_NEEDS_FRAME` before checking empty damage) combined with Dark Reader `4.9.137`'s perpetual `rAF` loop. Disabling Dark Reader dropped Firefox `WaylandProxy` from `136–255/s` to `< 20/s`.
- **USB-A Runtime PM (`a400000.usb` + `88e3000.phy`/`88e5000.phy`):** Hardware-verified clean awake (`off-0` bookkeeping, 12 ICC votes `0/0`, clocks `0`, 0 `dmesg` errors), but `gcc_usb30_mp_gdsc` is `PWRSTS_RET_ON` and `xhci-plat` / `phy-qcom-qmp-usb` fixes ([PR #6387](https://github.com/omacom/omarchy-pkgs/pull/6387), [PR #6388](https://github.com/omacom/omarchy-pkgs/pull/6388)) should land first before permanently enabling USB-A `auto`.

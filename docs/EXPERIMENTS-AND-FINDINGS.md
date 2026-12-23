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

### 2b. WARNING: `CXSD` Deep-Sleep Hard-Reset on Surface Laptop 7 (`X1P-64-100`) — Mitigated by `qcom_aoss.prevent_cx_collapse=1` (2026-12-23)

> **Status: MITIGATED (`qcom_aoss.prevent_cx_collapse=1`).** Unlocking `CXSD`/`AOSD` collapse (`wattbench 87d2804`) worked as intended, but immediately exposed a **hardware/firmware CX-collapse hard-reset bug** on this Surface Laptop 7 (`microsoft,romulus13`, `X1P-64-100`, BIOS `175.361.235`) — identical to `omacom/omarchy#21444` (ASUS Zenbook 14 `UX3480QA`) and `#22864` (`UX3407QA`).

#### Smoking-gun timeline (21/21 clean sleeps before `CXSD` → 2 hard-resets in 24 h after `CXSD`)

| Time (MST) | Boot / Session | `CXSD` / `AOSD` | Outcome |
|---|---|---|---|
| Dec 19 – Dec 22 11:50 (`Sessions #1–#21`) | Various | Blocked (`0%` via `hwmon` → `6e80000.pinctrl`) | **21/21 sleeps survived** (incl. 8.56 h overnight), **0 hard-resets** |
| Dec 22 `11:57` (`Session #22`, 51 s) | After `87d2804` | **Unblocked (`100%`)** | Survived (short 51 s test) |
| Dec 22 `13:29:51` (**Incident #1**, `Boot -4`, `80%` / `44.552 Wh`) | Pre-update (`7.3.8-26`, `dtbs 7.3-189`) | **Unblocked** | **Silent SoC hard-reset 58 min in (`14:28:04`)** → booted lid-closed and sat at LUKS prompt for **1h 41m** (`t0 = 6081 s`, unlocked `16:09:24`, `80% → 75%`) |
| Dec 22 `17:42:42` (`Session #23`, 41.7 min) | Post-Incident #1 | **Unblocked** | Survived, but `qcom_stats` showed **`apss.count = 1` vs `cxsd.count = 9`, `aosd.count = 9`, `ddr.count = 9`** (~1 hardware CX/AOSD wake-collapse cycle every **4.6 min** while APSS stayed asleep) |
| Dec 23 `00:29:13` (**Incident #2**, `Boot -1`, `77%` / `43.438 Wh`) | Overnight (`7.3.8-26`, `dtbs 7.3-192`) | **Unblocked** | **Silent SoC hard-reset 37 min in (`01:06:16`)** → booted lid-closed and sat awake at LUKS password prompt for **9h 10m** (`01:06:16 → 10:16:31`, burning `~4.43 W` / `40.65 Wh`, waking at **`5%` / `2.785 Wh`**) |

#### Forensic verification
- **`/sys/fs/pstore/`:** Completely empty (`0` files), ruling out a Linux kernel panic / oops and matching the PMIC/CX brownout hard-reset signature in [omacom/omarchy#21444](https://github.com/omacom/omarchy/issues/21444).
- **Reset timestamps independently confirmed:** `journalctl -b -1` ended cleanly at `00:29:13 kernel: PM: suspend entry (deep)` with an orphaned `sleep_state` pre-sleep row in `wattbench.db`; `Boot 0` `rtc-pm8xxx` read `16:06:16 UTC` (minus SL7's `+8 h` RTC offset = **`01:06:16 AM MST`**) and `systemd-analyze` showed `9h 10min 15.720s (kernel)` (`10:16:31 − 9h 10m 16s = 01:06:15 AM MST`).
- **Overnight `00:03 AM` pacman update ruled out:** Incident #1 (`Boot -4`, `13:29 → 14:28 PM`) happened **10 hours before** the `linux-omarchy-dtbs 7.3-189 → 7.3-192` / `omarchy-boot-systemd` update (and `dtbs 7.3-190..192` only touched Lenovo Yoga Slim 7 X2).
- **Why battery drained to 5%:** The hard-reset itself occurred 37 min into sleep, rebooting into initramfs with the lid closed. At the LUKS password prompt, no `systemd-logind` lid-close suspend or power management exists, so the machine stayed awake burning **`~4.43 W`** for 9h 10m.

#### Mitigation & fallback
- **Applied:** `qcom_aoss.prevent_cx_collapse=1` (already compiled into `linux-omarchy 7.3.8-26` via patch `3070` from [omacom/omarchy-pkgs#5233](https://github.com/omacom/omarchy-pkgs/pull/5233)), persisted via `/etc/cmdline.d/surface-laptop-7-cx.conf` (`omarchy-boot-cmdline` + `omarchy-boot-rebuild`) and activated immediately on the running boot via `/sys/kernel/debug/qcom_aoss/prevent_cx_collapse` (`echo Y`).
- **Expected behavior:** Holds CX at Minimum Operating Level (`{class: cx_mol, res: cx, val: mol}`) while preserving **`~99.96%` DDR collapse** (`~0.26–0.40 W` overnight draw).
- **Escalation path if resets ever recur:** Switch to `qcom_aoss.prevent_aoss_sleep=1` (patch `2870`/`2871`) as the next fallback, and once a clean overnight sleep is verified on `prevent_cx_collapse=1`, report `microsoft,romulus13` upstream to `omacom/omarchy` (mirroring the `UX3480QA` hardware fix).

### Active Live Suspend/Resume Bugs Caught (3/3 Sleeps on `7.3.8-26`)
1. **PR `#6255` (`3113`/`3114`) kernel `WARNING` on every resume (`t=152.4s`, `6003.9s`, `6760.4s`):**
   ```text
   WARNING: drivers/base/regmap/regcache.c:530 at regcache_sync_region+0x364/0x3d8
   swrm_runtime_resume [soundwire_qcom] (3113)
     → wsa_macro_runtime_resume [snd_soc_lpass_wsa_macro] (3114)
       → pm_clk_resume → fsgen_gate_enable [snd_soc_lpass_va_macro]
         → regcache_sync_region()
   ```
   **Root-caused & PR filed:** [omarchy-pkgs#6400](https://github.com/omacom/omarchy-pkgs/pull/6400) (plus `pinctrl-lpass-lpi` common sleep PM backport in [#6399](https://github.com/omacom/omarchy-pkgs/pull/6399)); userspace `hwmon` trigger fixed in `wattbench` `87d2804`.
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

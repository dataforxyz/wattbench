# Upstream PR & Issue Tracker

Tracking every upstream issue, pull request, and evaluated candidate coming out of our Surface Laptop 7 (`x1e80100`) Omarchy Linux power-optimization work.

*Last refreshed: 2026-12-23* — Back to [README](../README.md) · [Applied Tuning Log](SL7-TUNING-LOG.md) · [Experiments & Findings](EXPERIMENTS-AND-FINDINGS.md)

---

## Merged / Shipped

| Item | Type | Repo | Summary | Filed | Merged / Closed | Notes |
|---|---|---|---|---|---|---|
| [#6149](https://github.com/omacom/omarchy-pkgs/issues/6149) → [#6163](https://github.com/omacom/omarchy-pkgs/pull/6163) | Issue → PR | `omacom/omarchy-pkgs` | `pcie-qcom`: restore `PARF_INT_ALL_MASK` after power loss / resume (`~300/s` unhandled PCIe IRQs → `0/s`) | 2026-12-19 | 2026-12-20 | Shipped in `linux-omarchy-aarch64 7.3.8-25`/`-26` (patch `3112`). Live-verified `0/s` IRQs after resume; temporary local sleep hook retired. Still worth carrying upstream to `linux-pci` (`Fixes: 4d88cb82a6d9`). |
| [#62557](https://github.com/pingdotgg/t3code/pull/62557) | PR | `pingdotgg/t3code` | `fix(desktop)`: detect Linux OS `lowPowerMode` for host telemetry (zero-subprocess `dbus-next` + ACPI fallback + `dbus-next` rejected-`Hello` patch) | 2026-12-21 | 2026-12-22 | Merged to `main`. Lets T3 Code `balanced` background activity automatically follow Linux `power-saver` mode once shipped in a new T3 build. |

---

## Open PRs & Issues

| Item | Type | Repo | Summary | Filed | Status | Review / Verification Notes |
|---|---|---|---|---|---|---|
| [#6379](https://github.com/omacom/omarchy-pkgs/pull/6379) | PR | `omacom/omarchy-pkgs` | `microsoft-surface-laptop-7-support (1-8)`: convert to `I420` before `Lanczos` scaling on front camera (`-10%` live CPU, identical noise floor) | 2026-12-22 | **OPEN** | Greptile **5/5**; kept `method=lanczos` after synthetic noise study proved `bilinear` left `+18%` white noise while `I420 → Lanczos` matched shipped quality (`20.89` vs `20.90` Y std dev). Awaiting workflow approval & maintainer review. |
| [#6380](https://github.com/omacom/omarchy-pkgs/pull/6380) | PR | `omacom/omarchy-pkgs` | `linux-omarchy-aarch64`: add LG `LP138WTA_MP17` (`LGD 0x0780`) `panel-edp` entry + full 256-byte EDID (SL7 13.8") | 2026-12-22 | **OPEN** | Greptile **5/5**; removes `Unknown panel LGD 0x0780` boot warning (`panel-edp.c:829`). Independent branch atop `master`, cross-linked with `#6387`/`#6388`. Hardware boot test pending CI build. |
| [#6387](https://github.com/omacom/omarchy-pkgs/pull/6387) | PR | `omacom/omarchy-pkgs` | `linux-omarchy-aarch64`: skip dead platform xHCI hosts in suspend/resume (`-22` sleep blocker fix, `omarchy#18970` / `omarchy-pkgs#5562`) | 2026-12-22 | **OPEN** | Adversarial review caught a DWC3 clock-gating ordering bug before push (moved `HCD_DEAD` below `pm_runtime_resume()` so parent DWC3 is powered before `dwc3_suspend_common()`). Compiled with `-Werror`; 11/11 repo checks; hardware test pending. |
| [#6388](https://github.com/omacom/omarchy-pkgs/pull/6388) | PR | `omacom/omarchy-pkgs` | `linux-omarchy-aarch64`: port `2354` QMP PHY clock guard to `phy-qcom-qmp-usb.c` (closes `2356` DWC3 reset race) | 2026-12-22 | **OPEN** | Split from `#6387` as an independent preventive fix in `drivers/phy/qualcomm` (to be dropped together with `2356`). Compiled with `-Werror`; 11/11 repo checks; hardware test pending. |
| [#6399](https://github.com/omacom/omarchy-pkgs/pull/6399) | PR | `omacom/omarchy-pkgs` | `linux-omarchy-aarch64`: backport common `pinctrl-lpass-lpi` system-sleep PM (`d4a6257af491` + `55d571be69fa`, covers SM8550/X1E + SM8650) | 2026-12-22 | **OPEN** | Replaces `3115` (`sm8650`-only) so `6e80000.pinctrl` drops `LPASS_HW_MACRO`/`DCODEC` during sleep on all X1E/X1P laptops even if `hwmon`/audio woke it <3 s pre-sleep. Opus 5.6 impl + fresh Opus 5.6 APPROVE; 13/13 drivers compiled with `-Werror` + `W=1`; 11/11 repo checks; hardware boot test pending. |
| [#6400](https://github.com/omacom/omarchy-pkgs/pull/6400) | PR | `omacom/omarchy-pkgs` | `linux-omarchy-aarch64`: explicit LPASS clock supplier device links for sleep PM ordering (fixes `#6383` `regcache.c:530` resume `WARNING`) | 2026-12-22 | **OPEN** | Adds managed `DL_FLAG_AUTOREMOVE_CONSUMER` links for `fsgen`/`iface` clocks (`SoundWire → WSA/RX/TX → VA`) + `swrm_runtime_resume()` clock check so `fw_devlink` deferred-probe relaxation can't invert resume order. Opus 5.6 impl + fresh Opus 5.6 APPROVE (dropped VA error-return hunk that could mute speakers on fallback); 4/4 objects `-Werror`; 11/11 checks; hardware boot test pending. |
| [#24044](https://github.com/omacom/omarchy/issues/24044) | Issue | `omacom/omarchy` | `superwhisper-bin 1:1.4.1-1 (aarch64)`: `vad-worker` `SIGABRT` loading bundled ONNX Runtime 1.24.2 on laptops with offline CPUs (fixed in upstream 1.5.0) | 2026-12-21 | **OPEN** | Verified fixed on SL7 (`online: 0-6,8-10`, `possible: 0-11`) with `superwhisper-bin 1:1.5.0-1` aarch64 CI artifact (`libonnxruntime.so.1.28.0`) from [omarchy-pkgs#6076](https://github.com/omacom/omarchy-pkgs/pull/6076): `vad-worker` trimmed `10.85 s → 4.96 s` (`45.6 ms`), `0` `SIGABRT`s; results posted on `#24044`. |
| [#24334](https://github.com/omacom/omarchy/discussions/24334) | Discussion | `omacom/omarchy` | Global Wi-Fi power save setting (`auto` / `on battery` or `power-saver` / `off`) in Wi-Fi or Power settings | 2026-12-23 | **OPEN** | Filed in `Suggestions` so users on un-allowlisted radios (e.g. WCN7850 `-0.21 W` / `+0.10 ms`) can opt in globally without per-SSID `nmcli` footguns while preserving `#21495`'s safe allowlist default. |

---

## Investigated — Held or Dropped (Do Not Duplicate)

| Candidate | Target | Decision | Why |
|---|---|---|---|
| **WCN7850 global Wi-Fi power save allowlist** | `omacom/omarchy` | **Dropped → Discussion [#24334](https://github.com/omacom/omarchy/discussions/24334)** | Explicitly omitted from the allowlist in `omacom/omarchy#21495` (~0.07 W upstream estimate vs `-0.21 W` / `+0.10 ms` on SL7). Replaced per-SSID hack locally with global battery-only `sl7-wifi-powersave`, and suggested a global UI/CLI override in `#24334`. |
| **Global NVMe APST latency `15 ms → 25 ms`** | `omacom/omarchy` | **Held (local only)** | `/etc/udev/rules.d/60-omarchy-nvme-tuning.rules` intentionally caps at `15 ms` (matching Linux's `apst_primary_latency_tol_us`) to prevent 50–100 ms PS4 stalls on generic SSDs. Only Samsung PM9B1 (`19 ms` PS4) benefits cleanly via a model-scoped local udev rule (`61-sl7-nvme-ps4.rules`). |
| **PCIe NVMe peak DDR bandwidth vote (`7.87 GB/s`)** | Upstream `linux-pci` / `linux-arm-msm` | **Held** | Vote is real, but no measured DDR clock/power cost and no safe general fix yet. |
| **SL7 `v4l2-relayd` switch to `method=bilinear`** | `omacom/omarchy-pkgs` | **Dropped upstream** | Synthetic noise testing showed `+18%` white noise vs shipped `Lanczos`; upstream PR `#6379` uses `I420 → Lanczos` instead. |

---

## Next Up in Queue

1. **Overnight deep-sleep verification with `qcom_aoss.prevent_cx_collapse=1`** — confirm zero mid-sleep SoC hard-resets and measure overnight `~99.96%` DDR-collapse watt draw on `microsoft,romulus13` (`X1P-64-100`); if clean, file an upstream `omacom/omarchy` hardware fix mirroring `UX3480QA` (`omarchy#21444`).
2. **Safe eDP PSR1 wake fix for `LGD 0x0780`** — capture `DPCD 0x107/0x170/0x2006/0x2008` and isolate `enc40 timeout pending` on a one-shot test boot.
3. **Browser & Qualcomm Iris V4L2 decode comparison** — matched battery A/B across Firefox, Chromium, and Ardia.

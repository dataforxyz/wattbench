"""Estimate screen time from consecutive passive logger readings."""

from collections.abc import Callable, Iterable
from itertools import pairwise
from sqlite3 import Row

# Allow jitter on the 60-second timer, but never bridge a missed tick.
MAX_GAP_SEC = 90


def estimate_screen_time(
    samples: Iterable[Row],
    start: float,
    end: float,
    sessions: Iterable[Row],
    boot_time: float | None,
    pending_sleep: float | None,
    *,
    observe: Callable[[Row, Row, float, float], None] | None = None,
) -> dict[str, float]:
    """Estimate the full window independently of filters on power readings.

    Split transitions at the midpoint. Never extend a solitary reading,
    interpolate across a suspend or count a missing screen reading as off.
    """
    sleep = sorted(
        (s["pre_ts"], s["post_ts"], "(hard-reset)" in (s["mem_sleep"] or ""))
        for s in sessions
    )
    # Clamp the union of completed sleeps to the window. An orphaned
    # sleep-to-boot interval is a gap of uncertain duration.
    suspended = 0.0
    through = start
    for pre, post, reset in sleep:
        if not reset:
            suspended += max(0.0, min(post, end) - max(pre, through))
            through = max(through, post)
    if pending_sleep is not None:
        until = boot_time if boot_time is not None and pending_sleep < boot_time else end
        sleep.append((pending_sleep, until, True))
        sleep.sort()

    on = off = battery_on = battery_off = closed_off = unknown_power = 0.0
    session = 0
    for left, right in pairwise(samples):
        a, b = left["ts"], right["ts"]
        if b <= start or a >= end or not 0 < b - a <= MAX_GAP_SEC:
            continue
        # Clock corrections can interleave rows from separate boots.
        if right["id"] != left["id"] + 1 or left["kernel"] != right["kernel"]:
            continue
        if boot_time is not None and a < boot_time <= b:
            continue
        m0, m1 = left["monotonic_sec"], right["monotonic_sec"]
        if m0 is not None and m1 is not None:
            if m1 <= m0 or abs((m1 - m0) - (b - a)) > 1.0:
                continue
        while session < len(sleep) and sleep[session][1] <= a:
            session += 1
        if session < len(sleep) and sleep[session][0] < b:
            continue
        # Process counters can still be valid without a working display sensor.
        if observe:
            observe(left, right, max(a, start), min(b, end))
        if any(r["screen_state"] not in ("on", "off") for r in (left, right)):
            continue

        middle = (a + b) / 2
        for row, lo, hi in ((left, a, middle), (right, middle, b)):
            seconds = max(0.0, min(hi, end) - max(lo, start))
            lit = row["screen_state"] == "on"
            if lit:
                on += seconds
            else:
                off += seconds
            if row["status"] == "Discharging":
                if lit:
                    battery_on += seconds
                else:
                    battery_off += seconds
                    if row["lid_state"] == "closed":
                        closed_off += seconds
            elif row["status"] not in ("Charging", "Full", "Not charging"):
                unknown_power += seconds

    return {
        "window_sec": end - start,
        "on_sec": on,
        "off_sec": off,
        "on_while_discharging_sec": battery_on,
        "off_while_discharging_sec": battery_off,
        "off_lid_closed_while_discharging_sec": closed_off,
        "unknown_power_sec": unknown_power,
        "known_sec": on + off,
        "suspended_sec": suspended,
        "unknown_sec": max(0.0, end - start - on - off - suspended),
    }

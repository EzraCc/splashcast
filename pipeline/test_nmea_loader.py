"""Checks for analyze_real_flight.load_nmea() -- run with `python test_nmea_loader.py`
from inside pipeline/ (plain asserts; pytest also picks it up).

Builds a synthetic NMEA log (pad wait, boost with a GPS blackout and frozen
altitude, a descent drifting east, a landing) and checks the loader's
checksum handling, UTC -> local time, date from RMC, liftoff/apogee/landing
detection, and the boost-blackout drop.
"""

import math
import os
import tempfile
from datetime import datetime, timedelta, timezone

import analyze_real_flight as arf
import splash_zones as sz

LAT0, LON0 = 36.67, -96.40
PAD_M = 300.0


def _ck(body: str) -> str:
    x = 0
    for ch in body:
        x ^= ord(ch)
    return f"${body}*{x:02X}"


def _dm(deg: float, lat: bool) -> tuple[str, str]:
    hemi = ("N" if deg >= 0 else "S") if lat else ("E" if deg >= 0 else "W")
    deg = abs(deg)
    d = int(deg)
    m = (deg - d) * 60
    return (f"{d:02d}{m:09.6f}" if lat else f"{d:03d}{m:09.6f}"), hemi


def _lines(t: datetime, lat: float, lon: float, alt_m: float, sats: int, hdop: float) -> list[str]:
    hhmmss = t.strftime("%H%M%S") + f".{t.microsecond // 1000:03d}"
    la, lh = _dm(lat, True)
    lo, oh = _dm(lon, False)
    return [
        _ck(f"GNRMC,{hhmmss},A,{la},{lh},{lo},{oh},0.5,90.0,{t.strftime('%d%m%y')},,,A,V"),
        _ck(f"GNGGA,{hhmmss},{la},{lh},{lo},{oh},1,{sats},{hdop:.2f},{alt_m:.3f},M,-27.0,M,,"),
    ]


def build_log(path: str) -> datetime:
    """Returns the liftoff time (UTC). Timeline, 1 Hz: 400 s on the pad, a
    15 s boost blackout with frozen altitude and 4 sats, a highest good fix
    at 10,000 ft already falling, then a 20 fps descent drifting 30 ft/s
    east, then 30 s sitting still on the ground."""
    t0 = datetime(2026, 9, 27, 15, 35, 0, tzinfo=timezone.utc)
    out = ["$GPTXT,01,01,02,ANTSTATUS=OPEN*2B", "$GNGGA,garbage,with,bad,checksum*00"]
    t = t0
    for _ in range(400):
        out += _lines(t, LAT0, LON0, PAD_M, 20, 0.5)
        t += timedelta(seconds=1)
    liftoff = t
    out += _lines(t, LAT0, LON0, PAD_M + 6, 19, 0.6)  # first fix off the pad
    for _ in range(15):
        t += timedelta(seconds=1)
        out += _lines(t, LAT0 + 0.001, LON0, PAD_M + 8, 4, 2.5)  # frozen altitude, few sats
    t += timedelta(seconds=10)
    alt_ft = 10000.0
    x_ft = 0.0
    while alt_ft > 0:
        lon = LON0 + x_ft * 0.3048 / (111320 * math.cos(math.radians(LAT0)))
        out += _lines(t, LAT0, lon, PAD_M + alt_ft / 3.28084, 20, 0.5)
        t += timedelta(seconds=1)
        alt_ft -= 80.0 if alt_ft > 9000 else 20.0
        x_ft += 30.0
    for _ in range(30):
        out += _lines(t, LAT0, lon, PAD_M + 2 / 3.28084, 20, 0.5)
        t += timedelta(seconds=1)
    with open(path, "w") as fh:
        fh.write("\n".join(out) + "\n")
    return liftoff


def _load():
    fd, path = tempfile.mkstemp(suffix=".TXT")
    os.close(fd)
    try:
        liftoff_utc = build_log(path)
        return liftoff_utc, arf.load_nmea(path)
    finally:
        os.unlink(path)


def test_times_are_site_local_with_rmc_date():
    liftoff_utc, (samples, base, info) = _load()
    want = liftoff_utc.astimezone(sz._SITE_TZ).replace(tzinfo=None)
    assert info["liftoff_local"] == want.strftime("%H:%M:%S"), (info["liftoff_local"], want)
    assert samples[0].t.date() == want.date() and samples[0].t.tzinfo is None


def test_bad_checksum_lines_are_counted_not_used():
    _, (samples, base, info) = _load()
    assert info["bad_checksum_or_parse"] == 1, info


def test_agl_is_relative_to_pad_and_baseline_zero():
    _, (samples, base, info) = _load()
    assert base == 0.0
    assert abs(info["pad_gps_alt_msl_ft"] - PAD_M * 3.28084) < 0.5
    assert abs(samples[0].agl_ft) < 0.5


def test_boost_blackout_dropped_and_flagged():
    _, (samples, base, info) = _load()
    assert info["boost_min_sats"] == 4
    assert info["ascent_fixes_dropped_boost_blackout"] == 15, info
    assert info["highest_fix_may_be_after_real_apogee"] is True  # first good fix is already at 80 fps
    ap = arf.find_apogee_index(samples)
    lift = arf.find_liftoff_index(samples, base, ap)
    assert samples[lift].t.strftime("%H:%M:%S") == info["liftoff_local"]  # not a frozen mid-boost fix
    assert abs(samples[ap].agl_ft - 10000) < 1


def test_landing_window_ends_when_still():
    _, (samples, base, info) = _load()
    assert abs(samples[-1].agl_ft) < 25, samples[-1].agl_ft
    assert info["landed_local"] == samples[-1].t.strftime("%H:%M:%S")


def test_descent_drift_and_rates_survive():
    _, (samples, base, info) = _load()
    ap = arf.find_apogee_index(samples)
    x, _ = arf.latlon_to_ft(samples[-1].lat, samples[-1].lon, samples[ap].lat, samples[ap].lon)
    n = len(samples) - 1 - ap
    assert abs(x - 30.0 * n) < 40, (x, 30.0 * n)  # 30 ft/s east every fix
    md = arf.find_main_deploy_index(samples, ap) or arf.find_main_deploy_index_peak(samples, ap)
    assert md is not None and 8800 < samples[md].agl_ft < 9200, samples[md].agl_ft if md else None


def test_apogee_velocity_needs_fixes_on_both_sides():
    """GPS that only comes back after apogee gives no apogee velocity."""
    from datetime import datetime as dtm
    t0 = dtm(2026, 9, 27, 10, 42, 0)
    after = [arf.FlightSample(t=t0 + timedelta(seconds=k), agl_ft=1000 - 20 * k, lat=LAT0, lon=LON0 + k * 1e-4) for k in range(5)]
    assert arf.gps_horizontal_velocity(after, 0, require_both_sides=True)[:2] == (0.0, 0.0)
    vx, vy, n = arf.gps_horizontal_velocity(after, 0)  # one-sided is still allowed when asked
    assert vx > 0 and n >= 2
    both = [arf.FlightSample(t=t0 + timedelta(seconds=k), agl_ft=1000, lat=LAT0, lon=LON0 + k * 1e-4) for k in range(-2, 3)]
    vx, vy, n = arf.gps_horizontal_velocity(both, 2, require_both_sides=True)
    assert abs(vx - 1e-4 * 111320 * math.cos(math.radians(LAT0)) / 0.3048) < 0.5 and abs(vy) < 0.5


def test_eggtimer_xlsx_mixed_rate_decimates_by_time():
    """20 Hz to nose-over then 2 Hz (as the real board logs): ~1 sample/s
    throughout, apogee from the full-rate data, anchored to the launch time."""
    import openpyxl
    from datetime import datetime as dtm
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Proton Data"
    ws.append([None, "=MAX(B3:B9)"])
    ws.append(["T", "Alt", "Veloc"])
    T = -1.0
    while T < 26.0:
        ws.append([round(T, 2), max(0.0, 11000 - 16 * (T - 24.85) ** 2) if T >= 0 else 0.0, 0])
        T += 0.05
    while T <= 600.0:
        ws.append([round(T, 2), max(0.0, 11000 - 18 * (T - 26)), 0])
        T += 0.5
    fd, path = tempfile.mkstemp(suffix=".xlsx")
    os.close(fd)
    try:
        wb.save(path)
        launch = dtm(2026, 9, 27, 10, 41, 40)
        samples, info = arf.load_eggtimer_xlsx(path, launch)
    finally:
        os.unlink(path)
    assert 590 <= len(samples) <= 602, len(samples)
    assert samples[0].t == launch
    assert abs(info["apogee_T_s"] - 24.85) < 0.06 and info["apogee_ft"] > 10999
    assert max(x.agl_ft for x in samples) == info["apogee_ft"]  # true peak kept through thinning
    assert abs(info["alt_at"](launch + timedelta(seconds=100)) - (11000 - 18 * 74)) < 1


if __name__ == "__main__":
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for t in tests:
        t()
        print(f"ok  {t.__name__}")
    print(f"{len(tests)} passed")

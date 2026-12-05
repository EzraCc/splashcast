"""Checks for flight_analysis.py -- run with `python test_flight_analysis.py`
from inside pipeline/ (plain asserts; pytest also picks it up).

A synthetic descent that drifts exactly with a uniform wind should show
~zero miss in every band; band sums must add back up to the track; a long
fix interval flags its bands as a GPS gap; fixes at or just below the pad
level don't open a band below the ground.
"""

import math
from datetime import date, datetime, timedelta

import analyze_real_flight as arf
import config
import flight_analysis as fa
import splash_zones as sz

SITE = "hearne"
WIND_MPH, WIND_FROM = 15.0, 270.0  # from the west: drift east at 22 ft/s
DRIFT_FTPS = WIND_MPH * 5280 / 3600


def _profile():
    return [(0.0, WIND_MPH, WIND_FROM), (60000.0, WIND_MPH, WIND_FROM)]


def _track(gap_at_ft=None, below_ground_tail=False, circle_ft=0.0, circle_s=30.0, top_ft=3000.0, rate=20.0):
    """1 Hz, top_ft -> 0 at `rate` fps, drifting east with the wind. Optional
    6 s gap starting at gap_at_ft; optional fixes reading -20 ft at the end;
    optional circle of radius circle_ft and period circle_s on top (the GPS
    antenna swinging around the centre path)."""
    site = config.SITES[SITE]
    t0 = datetime(2026, 7, 11, 12, 0, 0)
    out, alt, k = [], top_ft, 0
    while alt >= 0:
        dt = 6 if (gap_at_ft is not None and abs(alt - gap_at_ft) < 1e-6) else 1
        ph = 2 * math.pi * k / circle_s
        x = DRIFT_FTPS * k + circle_ft * math.cos(ph)
        yy = circle_ft * math.sin(ph)
        dlat, dlon = sz.ft_to_dlatlon(x, yy, site["lat"])
        out.append(arf.FlightSample(t=t0 + timedelta(seconds=k), agl_ft=alt, lat=site["lat"] + dlat, lon=site["lon"] + dlon))
        k += dt
        alt -= rate * dt
    if below_ground_tail:
        last = out[-1]
        for j in range(1, 4):
            out.append(arf.FlightSample(t=last.t + timedelta(seconds=j), agl_ft=-20.0, lat=last.lat, lon=last.lon))
    return out


def _build(track, summary=None):
    # build_analysis() reads the wind through hrrr_actual_profiles() (the
    # committed points_history.json first), so the synthetic wind goes there;
    # faking compute_actual_points would leave the real Hearne HRRR in use.
    orig = arf.hrrr_actual_profiles
    arf.hrrr_actual_profiles = lambda site_id, d: ({12: _profile(), 13: _profile()}, "test")
    try:
        return fa.build_analysis(SITE, date(2026, 7, 11), "T", track, lambda s: s.agl_ft, summary or {}, "test")
    finally:
        arf.hrrr_actual_profiles = orig


def test_band_pieces_split_at_boundaries():
    assert fa._band_pieces(1010.0, 740.0) == [(1010.0, 1000.0), (1000.0, 750.0), (750.0, 740.0)]
    assert fa._band_pieces(1000.0, 990.0) == [(1000.0, 990.0)]  # starting on a boundary
    assert fa._band_pieces(260.0, 240.0) == [(260.0, 250.0), (250.0, 240.0)]


def test_drift_with_the_wind_shows_no_miss():
    a = _build(_track())
    assert len(a["variants"]["raw"]["bands"]) == 12, [(b["top"], b["bottom"]) for b in a["variants"]["raw"]["bands"]]
    worst = max(b["models"]["actual"]["err_mph"] for b in a["variants"]["raw"]["bands"])
    assert worst < 0.3, worst
    assert not any(b["gap"] for b in a["variants"]["raw"]["bands"])


def test_band_sums_add_back_to_the_track():
    a = _build(_track())
    tr = a["track"]
    real = [sum(b["real"][0] for b in a["variants"]["raw"]["bands"]), sum(b["real"][1] for b in a["variants"]["raw"]["bands"])]
    assert abs(real[0] - (tr[-1][2] - tr[0][2])) < 1.0 and abs(real[1] - (tr[-1][3] - tr[0][3])) < 1.0
    assert abs(sum(b["seconds"] for b in a["variants"]["raw"]["bands"]) - (tr[-1][0] - tr[0][0])) < 0.1
    assert len(a["variants"]["raw"]["spans"]) == len(a["variants"]["raw"]["fixes_sim"]["actual"]) == len(tr) - 1


def test_long_fix_interval_flags_its_bands_as_gap():
    a = _build(_track(gap_at_ft=1600.0))  # 1600 -> 1480 ft in one 6 s interval, crossing 1500
    gaps = [(b["top"], b["bottom"]) for b in a["variants"]["raw"]["bands"] if b["gap"]]
    assert gaps == [(1750.0, 1500.0), (1500.0, 1250.0)], gaps
    assert sum(1 for sp in a["variants"]["raw"]["spans"] if sp[6]) == 1
    # a gap span drifting with the wind still shows no miss: the rate is its average
    assert max(b["models"]["actual"]["err_mph"] for b in a["variants"]["raw"]["bands"]) < 0.3


def test_fixes_below_pad_level_stay_in_the_bottom_band():
    a = _build(_track(below_ground_tail=True))
    assert min(b["bottom"] for b in a["variants"]["raw"]["bands"]) == 0.0
    assert min(p[1] for p in a["track"]) == 0.0


def test_swing_is_alternating_noise_and_smoothing_removes_it():
    """A 25 ft circle at 30 s on top of a pure wind drift: the wind model is
    exact, so every band miss is the circle. Raw misses alternate band to
    band; every smoothed variant detects the period and cuts the misses."""
    a = _build(_track(circle_ft=25.0, circle_s=30.0, top_ft=4000.0, rate=12.0))
    det = a["smoothing"]["phases"][0]["detection"]
    assert det["significant"] and abs(det["period_s"] - 30) < 6 and det["motion"] == "circle CCW", det
    raw = a["variants"]["raw"]
    assert raw["stats"]["band_delta_lag1_corr"] < 0, raw["stats"]
    for key in ("ma", "ma2", "lowpass"):
        v = a["variants"][key]
        assert v["phases"][0]["applied"]
        assert v["stats"]["sum_band_delta_ft"] < 0.35 * raw["stats"]["sum_band_delta_ft"], (key, v["stats"], raw["stats"])
        assert v["stats"]["drift_change_ft"] < 0.01, v["stats"]  # end points kept


def test_no_oscillation_means_no_smoothing():
    a = _build(_track(top_ft=4000.0, rate=12.0))
    assert not a["smoothing"]["phases"][0]["detection"]["significant"]
    for key in ("ma", "ma2", "lowpass"):
        assert not any(p["applied"] for p in a["variants"][key]["phases"])
        assert a["variants"][key]["bands"] == a["variants"]["raw"]["bands"]


if __name__ == "__main__":
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for t in tests:
        t()
        print(f"ok  {t.__name__}")
    print(f"{len(tests)} passed")

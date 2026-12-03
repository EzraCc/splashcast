"""Physics checks for splash_zones.simulate() -- run with `python test_descent_physics.py`
from inside pipeline/ (plain asserts, no test framework needed; pytest also picks it up).

Covers the descent-physics-upgrade changes (.claude/plans/descent-physics-upgrade.md):
wind direction convention, component (u/v) interpolation through a reversal,
horizontal relaxation toward the wind (stopping distance), apogee velocity
bleed-off, and Coriolis. app.js's port is checked against this one by
scripts/check_sim_parity.py.
"""

import math

import splash_zones as sz

ELEV_FT = 500.0
LAT = 31.0
FT_PER_M = 3.28084


def uniform(speed_mph, dir_from_deg, top_ft=60000.0):
    return [(0.0, speed_mph, dir_from_deg), (top_ft, speed_mph, dir_from_deg)]


def legacy_simulate(profile, apogee_ft, phases, site_elev_ft, step_ft=50.0):
    """The pre-2026-12 integrator (instant wind lock, polar interpolation) --
    kept here only as the baseline the new physics must converge to when the
    vehicle is wind-locked."""
    x = y = 0.0
    alt = apogee_ft
    for rate, seg_top, seg_bottom in phases:
        top = min(alt, seg_top)
        if top <= seg_bottom:
            continue
        n = max(1, int((top - seg_bottom) / step_ft))
        dz = (top - seg_bottom) / n
        for i in range(n):
            mid = top - (i + 0.5) * dz
            spd, drc = profile[0][1], profile[0][2]  # uniform profiles only
            u, v = sz.wind_uv(spd, drc)
            dt = dz / sz.descent_rate_at(mid, rate, site_elev_ft)
            x += u * dt
            y += v * dt
        alt = seg_bottom
    return x, y


def test_from_convention():
    # A wind FROM 270 blows toward the east: drift must be +x, ~0 y.
    x, y = sz.simulate(uniform(20, 270), 2000.0, [(20.0, 2000.0, 0)], ELEV_FT, lat_deg=None)
    assert x > 1000 and abs(y) < 1, (x, y)
    # FROM 0 (north wind) drifts south.
    x, y = sz.simulate(uniform(20, 0), 2000.0, [(20.0, 2000.0, 0)], ELEV_FT, lat_deg=None)
    assert y < -1000 and abs(x) < 1, (x, y)


def test_reversal_interpolates_through_calm():
    # 10 mph from 090 at 0 ft, 10 mph from 270 at 1000 ft: halfway is calm, not
    # 10 mph from 000/180 (what polar interpolation used to give).
    profile = [(0.0, 10.0, 90.0), (1000.0, 10.0, 270.0)]
    speed, _ = sz.interp(profile, 500.0)
    assert speed < 1e-9, speed
    speed, direction = sz.interp(profile, 750.0)
    assert abs(speed - 5.0) < 1e-9 and abs(direction - 270.0) < 1e-6, (speed, direction)


def test_wind_locked_limit_matches_legacy():
    # A 20 fps main has S = vt^2/g ~ 12 ft: effectively wind-locked, so the new
    # integrator must land within a vehicle-lag of the old one.
    profile = uniform(15, 225)
    new = sz.simulate(profile, 3000.0, [(20.0, 3000.0, 0)], ELEV_FT, lat_deg=None)
    old = legacy_simulate(profile, 3000.0, [(20.0, 3000.0, 0)], ELEV_FT)
    dist = math.hypot(*old)
    lag = math.hypot(new[0] - old[0], new[1] - old[1])
    # Starting at rest, the vehicle lags by ~wind*tau = 22 ft/s * 0.62 s.
    assert lag < 25 and lag / dist < 0.01, (new, old, lag)


def test_apogee_velocity_bleeds_off_in_calm_air():
    # 100 ft/s east at apogee, no wind, 100 fps drogue then 20 fps main: the
    # vehicle coasts east a finite distance (order of the stopping distance S),
    # not forever and not zero.
    calm = uniform(0, 0)
    phases = [(100.0, 10000.0, 1000.0), (20.0, 1000.0, 0)]
    x, y = sz.simulate(calm, 10000.0, phases, ELEV_FT, apogee_vel_ftps=(100.0, 0.0), lat_deg=None)
    s_top = sz.descent_rate_at(10000.0, 100.0, ELEV_FT) ** 2 / sz.G_FTPS2
    assert 0.3 * s_top < x < 2.0 * s_top, (x, s_top)
    assert abs(y) < 1e-9


def test_coriolis_pushes_east_and_is_small_low_down():
    calm = uniform(0, 0)
    phases = [(75.0, 10000.0, 1000.0), (20.0, 1000.0, 0)]
    x, y = sz.simulate(calm, 10000.0, phases, ELEV_FT, lat_deg=LAT)
    # Eastward deflection of a falling body, about a metre from 10,000 ft.
    assert x > 0, x
    assert x / FT_PER_M < 5, x
    assert abs(y) < abs(x), (x, y)
    # Stronger toward the equator (Omega*cos(lat) term dominates).
    x_eq, _ = sz.simulate(calm, 10000.0, phases, ELEV_FT, lat_deg=0.0)
    x_hi, _ = sz.simulate(calm, 10000.0, phases, ELEV_FT, lat_deg=65.0)
    assert x_eq > x > x_hi, (x_eq, x, x_hi)


def test_shear_easing_magnitude():
    # A fast drogue through a sharp 180deg shear: relaxation and instant lock
    # must differ by tens of metres -- the effect this change exists for --
    # and the gap must shrink for a slow canopy.
    profile = [(0.0, 10.0, 90.0), (4900.0, 10.0, 90.0), (5100.0, 30.0, 270.0), (12000.0, 30.0, 270.0)]

    def easing_gap(drogue):
        phases = [(drogue, 10000.0, 1500.0), (20.0, 1500.0, 0)]
        new = sz.simulate(profile, 10000.0, phases, ELEV_FT, lat_deg=None)
        # instant lock = the same integrator with a vanishing stopping distance
        locked = _locked(profile, 10000.0, phases)
        return math.hypot(new[0] - locked[0], new[1] - locked[1]) / FT_PER_M

    fast, slow = easing_gap(100.0), easing_gap(30.0)
    assert 10 < fast < 300, fast
    assert slow < fast, (slow, fast)


def _locked(profile, apogee_ft, phases, step_ft=50.0):
    x = y = 0.0
    alt = apogee_ft
    for rate, seg_top, seg_bottom in phases:
        top = min(alt, seg_top)
        n = max(1, int((top - seg_bottom) / step_ft))
        dz = (top - seg_bottom) / n
        for i in range(n):
            mid = top - (i + 0.5) * dz
            u, v = sz.interp_uv(profile, mid)
            dt = dz / sz.descent_rate_at(mid, rate, ELEV_FT)
            x += u * dt
            y += v * dt
        alt = seg_bottom
    return x, y


if __name__ == "__main__":
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for t in tests:
        t()
        print(f"ok  {t.__name__}")
    print(f"{len(tests)} passed")

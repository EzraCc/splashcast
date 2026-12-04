"""Checks for descent_smoothing.py -- run with `python test_descent_smoothing.py`
from inside pipeline/ (plain asserts; pytest also picks it up)."""

import math

import numpy as np

import descent_smoothing as ds

CALM = [(0.0, 0.0, 0.0), (60000.0, 0.0, 0.0)]  # no wind: the residual is the motion itself


def _circle(n=400, period=30.0, r=20.0, cw=False, drift=15.0, noise=0.0, seed=1):
    t = np.arange(n, dtype=float)
    ph = 2 * math.pi * t / period * (-1 if cw else 1)
    rng = np.random.default_rng(seed)
    x = drift * t + r * np.cos(ph) + rng.normal(0, noise, n)
    y = r * np.sin(ph) + rng.normal(0, noise, n)
    z = 5000 - 12 * t
    return t, x, y, z


def test_detects_period_and_direction():
    for cw in (False, True):
        t, x, y, z = _circle(cw=cw, noise=1.0)
        d = ds.detect_oscillation(t, x, y, z, CALM)
        assert d["significant"] and abs(d["period_s"] - 30) < 6, d
        assert d["motion"] == ("circle CW" if cw else "circle CCW"), d


def test_back_and_forth_swing_is_both_directions():
    t = np.arange(400, dtype=float)
    x, y, z = 15 * t + 20 * np.sin(2 * math.pi * t / 40), np.zeros_like(t), 5000 - 12 * t
    d = ds.detect_oscillation(t, x, y, z, CALM)
    assert d["significant"] and d["motion"].startswith("swing"), d


def test_white_noise_is_not_significant():
    hits = 0
    for seed in range(20):
        t, x, y, z = _circle(r=0.0, noise=3.0, seed=seed)
        hits += ds.detect_oscillation(t, x, y, z, CALM)["significant"]
    assert hits <= 1, hits  # p < 0.01 per test; allow one false positive in 20


def test_short_phase_not_tested():
    t, x, y, z = _circle(n=40)
    d = ds.detect_oscillation(t, x, y, z, CALM)
    assert not d["significant"] and "too short" in d["reason"]


def test_moving_average_nulls_the_period_and_keeps_end_points():
    t, x, y, z = _circle(n=300, period=30.0, r=20.0)
    for method, tol in (("ma", 1.0), ("ma2", 1.0), ("lowpass", 1.5)):
        xs, ys, cov = ds.smooth_xy(t, x, y, 30.0, method, gap_s=2.5)
        assert xs[0] == x[0] and xs[-1] == x[-1] and ys[0] == y[0] and ys[-1] == y[-1], method
        mid = slice(70, 230)  # full-window region
        err = np.hypot(xs[mid] - 15 * t[mid], ys[mid])
        assert err.max() < tol, (method, err.max())
        assert cov[0] == 0 and cov[150] == 1.0


def test_segments_split_at_gaps():
    t = np.array([0, 1, 2, 3, 10, 11, 12, 13], float)
    assert ds._segments(t, 2.5) == [(0, 4), (4, 8)]


def test_jitter_estimate_recovers_white_noise():
    t, x, y, z = _circle(n=2000, r=0.0, noise=2.0, drift=10.0)
    assert abs(ds.gps_jitter_ft(t, x, y) - 2.0) < 0.15


if __name__ == "__main__":
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for t in tests:
        t()
        print(f"ok  {t.__name__}")
    print(f"{len(tests)} passed")

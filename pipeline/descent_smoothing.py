"""Smoothing a real descent's 1 Hz GPS track before band deltas are taken.

Why: under a canopy the GPS unit doesn't follow the rocket's centre path.
The whole system swings or circles (Pawhuska under main: a back-and-forth
swing centred on ~43 s; Hearne under drogue: a clockwise circle at ~7 s), and
a spinning airframe moves the antenna around the centre of gravity. None of
that is wind. Fixed altitude bands sample it at the wrong phase from band to
band, so the per-band misses alternate direction. That's noise, not shear.

Order of operations (user, 2026-12-04): raw 1 Hz fixes -> smoothed 1 Hz
track -> 250 ft bands with deltas. Smoothing never touches the bands.

Method, per descent phase (drogue, main), each phase on its own so the
canopy-opening change isn't blurred:

1. Detect. Velocity at each fix minus the HRRR-analysis wind at that
   altitude: the wind trend is removed physically, not by a statistical
   detrend, so slow real wind structure the model already knows about can't
   pass for an oscillation. Welch spectrum of that residual as a complex
   signal (east + i*north): a circle puts its power on one side (positive
   frequency = counter-clockwise), a back-and-forth swing on both. The peak
   in the 6-100 s range is tested against the median power within one
   octave of it (a local background, since the spectrum isn't flat) with a
   chi-square distribution (Welch estimate, 2 dof per non-overlapping
   segment) and a Bonferroni correction for the number of frequencies
   tested. Smoothed only if p < 0.01 AND the oscillation moves the track by
   more than twice the GPS position noise (RMS, measured with a one-period
   moving average); otherwise the phase stays raw.
2. Smooth with the detected period T (the 1 Hz track; altitude untouched --
   the motion is horizontal and the bands need the real altitude):
   - "ma": centred moving average exactly T wide. Its frequency response is
     zero at period T, so a steady oscillation at T is removed completely;
     an oscillation 20% off T keeps ~19% of its amplitude.
   - "ma2": the same moving average applied twice (a triangular window 2T
     wide). Response sinc^2: <= 4% left for periods within +/-20% of T, so
     it tolerates a period that drifts, at the cost of a wider window.
   - "lowpass": 4th-order Butterworth, zero phase (forward + backward),
     cutoff at period 2T. Flat for anything slower than ~3T, < 0.5% of the
     amplitude left at T. The most aggressive: removes everything shorter
     than ~2T, real or not.
   Windows shrink symmetrically near each segment end (phase boundary or GPS
   gap > GAP_S) so the smoothed track never lags; the end points stay the raw
   fixes, so the total drift across every segment is unchanged. Each fix
   carries a coverage fraction (how much of the full window it had); bands
   near an edge report it.
"""

import math

import numpy as np
from scipy import signal, stats

import splash_zones as sz

P_MAX = 0.01            # significance threshold for "there is an oscillation to remove"
PERIOD_RANGE_S = (6.0, 100.0)
MIN_PHASE_FIXES = 64    # shorter phases aren't tested (too few cycles to call a period)

METHODS = {
    "raw": {"label": "Raw", "short": "raw 1 Hz fixes",
            "description": "Every GPS fix as recorded. Swing and spin of the airframe under the canopy are included."},
    "ma": {"label": "Moving avg", "short": "moving average, 1 period",
           "description": "Centred moving average exactly one detected period wide: removes a steady oscillation at that period completely, ~19% left if the period is 20% off."},
    "ma2": {"label": "2-pass avg", "short": "moving average x2 (triangular), 1 period",
            "description": "The one-period moving average applied twice: <= 4% left for periods within +/-20% of the detected one, so it tolerates a drifting period. Window effectively two periods wide."},
    "lowpass": {"label": "Low-pass", "short": "Butterworth low-pass, cutoff 2 periods",
                "description": "4th-order Butterworth, zero phase, cutoff at twice the detected period: flat for slower motion, < 0.5% left at the period. Also removes any real motion shorter than ~2 periods."},
}


def wind_xy_ftps(profile, z_ft: float) -> tuple[float, float]:
    spd_mph, dir_from = sz.interp(profile, z_ft)
    spd = spd_mph * 5280 / 3600
    to = math.radians(dir_from + 180.0)
    return spd * math.sin(to), spd * math.cos(to)


def _welch_complex(w: np.ndarray, fs: float):
    n = len(w)
    nper = 128 if n >= 256 else max(16, n // 2)
    f, P = signal.welch(w, fs=fs, nperseg=nper, return_onesided=False, detrend="linear")
    order = np.argsort(f)
    return f[order], P[order], nper


def detect_oscillation(t: np.ndarray, x: np.ndarray, y: np.ndarray, z: np.ndarray, profile) -> dict:
    """Periodic horizontal motion in one phase, relative to the wind model.
    Returns a dict with significant, period_s, p_value, peak_ratio, motion
    ('circle CW' / 'circle CCW' / 'swing') and the residual velocity RMS."""
    n = len(t)
    out = {"n_fixes": int(n), "significant": False}
    if n < MIN_PHASE_FIXES:
        out["reason"] = f"too short to test ({n} fixes, need {MIN_PHASE_FIXES})"
        return out
    dt = float(np.median(np.diff(t)))
    tu = np.arange(t[0], t[-1] + 1e-9, dt)
    xu, yu, zu = np.interp(tu, t, x), np.interp(tu, t, y), np.interp(tu, t, z)
    vx, vy = np.gradient(xu, tu), np.gradient(yu, tu)
    wind = np.array([wind_xy_ftps(profile, zz) for zz in zu])
    w = (vx - wind[:, 0]) + 1j * (vy - wind[:, 1])
    f, P, nper = _welch_complex(w, 1.0 / dt)
    sel = (np.abs(f) >= 1.0 / PERIOD_RANGE_S[1]) & (np.abs(f) <= 1.0 / PERIOD_RANGE_S[0])
    if sel.sum() < 4:
        out["reason"] = "too few frequencies in the 6-100 s range"
        return out
    Ps, fs_ = P[sel], f[sel]
    dof = 2 * max(1, len(tu) // nper)
    chi_med = stats.chi2.median(dof) / dof
    # Local background: median power of the bins within one octave of each
    # frequency (same rotation side, excluding the bin and its neighbours).
    # A single median across 6-100 s would be wrong because the spectrum
    # isn't flat: differentiating white GPS position noise gives velocity
    # power rising with frequency, which a global median called a "peak"
    # (7 false detections in 20 white-noise runs in test_descent_smoothing).
    df = abs(f[1] - f[0]) if len(f) > 1 else 1.0
    ratios = np.zeros(len(Ps))
    for j, fj in enumerate(fs_):
        near = (np.sign(f) == np.sign(fj)) & (np.abs(f) >= abs(fj) / 2) & (np.abs(f) <= abs(fj) * 2) & (np.abs(f - fj) > 1.5 * df)
        if near.sum() >= 3:
            ratios[j] = Ps[j] / (np.median(P[near]) / chi_med)
    k = int(np.argmax(ratios))
    ratio = float(ratios[k])
    p_single = float(stats.chi2.sf(ratio * dof, dof))
    p = min(1.0, p_single * int(sel.sum()))
    f_pk = float(fs_[k])
    mirror = Ps[np.argmin(np.abs(fs_ + f_pk))]
    side = float(Ps[k] / max(mirror, 1e-12))
    motion = ("circle CCW" if f_pk > 0 else "circle CW") if side >= 3.0 else "swing (both directions)"
    out.update({
        "significant": p < P_MAX, "period_s": round(1.0 / abs(f_pk), 1), "p_value": float(f"{p:.2g}"),
        "peak_ratio": round(ratio, 1), "motion": motion, "one_side_power_ratio": round(side, 1),
        "residual_velocity_rms_ftps": round(float(np.sqrt(np.mean(np.abs(w - w.mean()) ** 2))), 1),
        # The neighbouring frequency bins: the period is known only to within these.
        "welch_segment_s": round(nper * dt),
        "period_bin_s": [round(1.0 / (abs(f_pk) + 1.0 / (nper * dt)), 1),
                         round(1.0 / (abs(f_pk) - 1.0 / (nper * dt)), 1) if abs(f_pk) > 1.0 / (nper * dt) else None],
    })
    # Size test as well as shape test: the oscillation has to move the track
    # by more than twice the GPS position noise, or there's nothing
    # measurable to remove (a perfect synthetic drift has a "spectrum" of
    # round-off that the ratio test alone would call significant).
    per = 1.0 / abs(f_pk)
    xm, _ = _moving_average(t, x, per)
    ym, _ = _moving_average(t, y, per)
    full = (t - t[0] >= per / 2) & (t[-1] - t >= per / 2)
    amp = float(np.sqrt(np.mean((x[full] - xm[full]) ** 2 + (y[full] - ym[full]) ** 2))) if full.any() else 0.0
    jit = gps_jitter_ft(t, x, y)
    jit = 0.0 if jit != jit else jit
    out.update({"oscillation_rms_ft": round(amp, 1), "gps_jitter_ft": round(jit, 1)})
    if out["significant"] and amp <= 2 * jit + 1e-6:
        out["significant"] = False
        out["reason"] = f"period found but its size ({amp:.1f} ft RMS) is not above twice the GPS noise ({jit:.1f} ft)"
    elif not out["significant"]:
        out["reason"] = f"no significant period (p = {out['p_value']}, needs < {P_MAX})"
    return out


def _segments(t: np.ndarray, gap_s: float) -> list[tuple[int, int]]:
    """[start, end) index runs with no fix interval longer than gap_s."""
    cuts = [0] + [i + 1 for i in range(len(t) - 1) if t[i + 1] - t[i] > gap_s] + [len(t)]
    return [(a, b) for a, b in zip(cuts, cuts[1:]) if b > a]


def _moving_average(t: np.ndarray, v: np.ndarray, width_s: float) -> tuple[np.ndarray, np.ndarray]:
    """Centred, time-based, exactly width_s wide (trapezoid weights: a fix
    on the window edge counts half), shrinking symmetrically at the ends.
    Returns (smoothed, coverage)."""
    n = len(t)
    out = np.empty(n)
    cov = np.empty(n)
    full = width_s / 2.0
    for i in range(n):
        h = min(full, t[i] - t[0], t[-1] - t[i])
        cov[i] = h / full if full > 0 else 1.0
        if h <= 0:
            out[i] = v[i]
            continue
        d = np.abs(t - t[i])
        wts = np.where(d < h - 1e-9, 1.0, np.where(d <= h + 1e-9, 0.5, 0.0))
        out[i] = float(np.sum(wts * v) / np.sum(wts))
    return out, cov


def _lowpass(t: np.ndarray, v: np.ndarray, period_s: float) -> tuple[np.ndarray, np.ndarray]:
    n = len(t)
    if n < 20:
        return v.copy(), np.zeros(n)
    dt = float(np.median(np.diff(t)))
    tu = np.arange(t[0], t[-1] + 1e-9, dt)
    vu = np.interp(tu, t, v)
    line = vu[0] + (vu[-1] - vu[0]) * (tu - tu[0]) / max(tu[-1] - tu[0], 1e-9)
    fc = 1.0 / (2.0 * period_s)
    if fc >= 0.5 / dt:
        return v.copy(), np.ones(n)
    b, a = signal.butter(4, fc, fs=1.0 / dt)
    # Padding long enough for the filter's response to die out (~6 periods),
    # not scipy's default 3*order samples: with a 60 s time constant the
    # default let start-up transients run deep into the track (caught by
    # test_moving_average_nulls_the_period_and_keeps_end_points: 14 ft).
    padlen = min(len(vu) - 1, int(6 * period_s / dt))
    sm = signal.filtfilt(b, a, vu - line, padtype="odd", padlen=padlen) + line
    # pin both ends to the raw fixes (linear correction) so segment drift is unchanged
    corr0, corr1 = vu[0] - sm[0], vu[-1] - sm[-1]
    sm = sm + corr0 + (corr1 - corr0) * (tu - tu[0]) / max(tu[-1] - tu[0], 1e-9)
    out = np.interp(t, tu, sm)
    edge = np.minimum(t - t[0], t[-1] - t)
    return out, np.clip(edge / (2.0 * period_s), 0.0, 1.0)


def smooth_xy(t, x, y, period_s: float, method: str, gap_s: float):
    """Smooth one phase's x, y with the detected period. Returns (xs, ys, coverage)."""
    t, x, y = np.asarray(t, float), np.asarray(x, float), np.asarray(y, float)
    xs, ys, cov = x.copy(), y.copy(), np.ones(len(t))
    for a, b in _segments(t, gap_s):
        ts = t[a:b]
        if b - a < 3:
            cov[a:b] = 0.0
            continue
        if method == "ma":
            xs[a:b], cov[a:b] = _moving_average(ts, x[a:b], period_s)
            ys[a:b], _ = _moving_average(ts, y[a:b], period_s)
        elif method == "ma2":
            x1, c1 = _moving_average(ts, x[a:b], period_s)
            y1, _ = _moving_average(ts, y[a:b], period_s)
            xs[a:b], c2 = _moving_average(ts, x1, period_s)
            ys[a:b], _ = _moving_average(ts, y1, period_s)
            cov[a:b] = np.minimum(c1, c2)
        elif method == "lowpass":
            xs[a:b], cov[a:b] = _lowpass(ts, x[a:b], period_s)
            ys[a:b], _ = _lowpass(ts, y[a:b], period_s)
        else:
            raise ValueError(method)
    return xs, ys, cov


def oscillation_power(t, x, y, z, profile, period_s: float, lo_s: float | None = None, hi_s: float | None = None) -> float:
    """Power of the wind-relative velocity within periods [0.75T, 1.5T]
    (or [lo_s, hi_s] when given) -- compared raw vs smoothed to say how much
    of the oscillation is left."""
    t, x, y, z = (np.asarray(v, float) for v in (t, x, y, z))
    if len(t) < 16:
        return float("nan")
    dt = float(np.median(np.diff(t)))
    tu = np.arange(t[0], t[-1] + 1e-9, dt)
    xu, yu, zu = np.interp(tu, t, x), np.interp(tu, t, y), np.interp(tu, t, z)
    vx, vy = np.gradient(xu, tu), np.gradient(yu, tu)
    wind = np.array([wind_xy_ftps(profile, zz) for zz in zu])
    w = (vx - wind[:, 0]) + 1j * (vy - wind[:, 1])
    f, P, _ = _welch_complex(w, 1.0 / dt)
    lo = lo_s if lo_s is not None else 0.75 * period_s
    hi = hi_s if hi_s is not None else 1.5 * period_s
    sel = (np.abs(f) >= 1.0 / hi) & (np.abs(f) <= 1.0 / lo)
    return float(P[sel].sum()) if sel.any() else float("nan")


def gps_jitter_ft(t, x, y) -> float:
    """Upper bound on GPS position noise: RMS of second differences / sqrt(6)
    (white position noise of sigma gives second differences of sigma*sqrt(6);
    real acceleration only adds to it, hence an upper bound)."""
    t, x, y = (np.asarray(v, float) for v in (t, x, y))
    ok = np.where((np.diff(t)[:-1] <= 1.5) & (np.diff(t)[1:] <= 1.5))[0]
    if len(ok) < 5:
        return float("nan")
    d2 = np.hypot(x[ok + 2] - 2 * x[ok + 1] + x[ok], y[ok + 2] - 2 * y[ok + 1] + y[ok])
    return float(np.sqrt(np.mean(d2 ** 2) / 2.0) / math.sqrt(6.0))  # /2: hypot sums two axes

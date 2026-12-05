"""Fix-by-fix descent analysis for one real GPS-tracked flight: where along
the descent did the modelled drift go wrong, and for which wind model?

For every pair of consecutive GPS fixes, the sim is restarted from the REAL
position and horizontal velocity at the upper fix and run for the MEASURED
time between the two fixes (splash_zones.simulate() with a phase duration).
The delta is real displacement minus simulated displacement for that span
alone, so error that enters at an altitude isn't confused with error carried
down from above. Compared against the HRRR-analysis "actual" profile only (real flights are
analysed after the fact, when it exists), blended to the real descent time.

Spans are then split at fixed altitude bands (250 ft) for display. A span
that crosses a band boundary is shared between bands in proportion to its
altitude. A long span across a GPS gap is shared the same way and its bands
are flagged `gap`: their error rate is the gap's average (delta / gap time),
not a measurement inside each band.

Published to site/data/<site>/real_flights/analysis/ (the GPS data in it has
been sterilized: trimmed to rail -> landing, no names or serials), loaded on
demand by the viewer's analysis button. Compared against T+1 here; the viewer
re-runs the same per-fix restart against any forecast in the browser
(site/assets/js/model-compare.js), so the two must stay in step. Built from
analyze_real_flight.py's CLI with --analysis; see build_analysis().
"""

import json
import math
from datetime import date, datetime, timedelta
from pathlib import Path

import config
import splash_zones as sz

BAND_FT = 250.0
GAP_S = 2.5  # a fix interval longer than this is a GPS gap
MPH_PER_FTPS = 3600 / 5280


def _blend_by_time(profiles_by_hour: dict, t: datetime) -> tuple[list, dict]:
    """Blend hourly profiles to time t in u/v (analyze_real_flight's
    blend_wind_profiles()), bracketing hours chosen from t itself. Clamped
    to the first/last hour available."""
    from analyze_real_flight import blend_wind_profiles

    hours = sorted(int(h) for h in profiles_by_hour)
    frac_h = t.hour + t.minute / 60 + t.second / 3600
    lo = max([h for h in hours if h <= frac_h], default=hours[0])
    hi = min([h for h in hours if h >= frac_h], default=hours[-1])
    if lo == hi:
        return [tuple(r) for r in profiles_by_hour[str(lo)]], {"hours": [lo], "weight_b": 0.0}
    w = (frac_h - lo) / (hi - lo)
    pa = [tuple(r) for r in profiles_by_hour[str(lo)]]
    pb = [tuple(r) for r in profiles_by_hour[str(hi)]]
    return blend_wind_profiles(pa, pb, w), {"hours": [lo, hi], "weight_b": round(w, 3)}


def _velocity(track: list[dict], i: int, window_s: float = 2.0) -> tuple[float, float]:
    """Least-squares slope of position over +/- window_s around fix i."""
    t0 = track[i]["t"]
    pts = [(p["t"] - t0, p["x"], p["y"]) for p in track if abs(p["t"] - t0) <= window_s + 1e-9]
    if len(pts) < 2:
        return 0.0, 0.0
    mt = sum(p[0] for p in pts) / len(pts)
    var = sum((p[0] - mt) ** 2 for p in pts)
    if var <= 0:
        return 0.0, 0.0
    return (sum((p[0] - mt) * p[1] for p in pts) / var, sum((p[0] - mt) * p[2] for p in pts) / var)


def _span_sim(profile, z_top: float, z_bot: float, dt: float, vel, elev_ft: float, lat: float, pieces: list[tuple[float, float]]):
    """Simulate one fix interval from z_top to z_bot in dt seconds, starting
    at vel. Returns the simulated (dx, dy) of each altitude piece (a list of
    (piece_top, piece_bottom) covering the span top-down), chaining velocity
    through them. Spans where the altitude didn't drop (a bounce at canopy
    opening, or noise) are treated as a hover at z_top: one 0.5 ft slice."""
    hi, lo = z_top, z_bot
    if hi - lo < 0.5:
        lo = hi - 0.5
        pieces = [(hi, lo)]
    total = hi - lo
    out = []
    v = vel
    for p_top, p_bot in pieces:
        frac = (p_top - p_bot) / total
        dx, dy, vx, vy = sz.simulate(profile, p_top, [(None, p_top, p_bot, max(dt * frac, 1e-6))], elev_ft,
                                     start_vel_ftps=v, lat_deg=lat, return_velocity=True)
        out.append((dx, dy))
        v = (vx, vy)
    return out


def _band_pieces(z_top: float, z_bot: float) -> list[tuple[float, float]]:
    """Split [z_bot, z_top] at BAND_FT boundaries, top-down."""
    hi, lo = max(z_top, z_bot), min(z_top, z_bot)
    cuts = [hi]
    b = math.floor(hi / BAND_FT) * BAND_FT
    if b == hi:
        b -= BAND_FT
    while b > lo:
        cuts.append(b)
        b -= BAND_FT
    cuts.append(lo)
    return [(cuts[k], cuts[k + 1]) for k in range(len(cuts) - 1) if cuts[k] - cuts[k + 1] > 1e-9]


def build_analysis(site_id: str, target_date: date, label: str | None, gps, alt_of, summary: dict,
                   altitude_source: str) -> dict:
    """gps: descent FlightSamples with real lat/lon, from the first good fix
    after apogee to landing. alt_of(sample) -> AGL ft (baro when available,
    else GPS). summary: the flight's summary dict (for launch/apogee context)."""
    site = config.SITES[site_id]
    elev_ft = config.elev_ft_for_site(site_id)
    lat = site["lat"]
    pad_lat, pad_lon = site["lat"], site["lon"]
    from analyze_real_flight import latlon_to_ft

    t_ref = gps[0].t
    track = []
    for s in gps:
        x, y = latlon_to_ft(s.lat, s.lon, pad_lat, pad_lon)
        # Floored at 0: GPS AGL near the ground reads a few ft below the pad
        # level (J270 went to -30 ft), which would open a "0 to -250 ft" band.
        track.append({"t": (s.t - t_ref).total_seconds(), "alt": max(0.0, alt_of(s)), "x": x, "y": y, "sats": s.sats})

    # Wind: the HRRR analysis "actual" only (user, 2026-12-04). Real flights are
    # analysed after the fact, when the analysis exists, so that's the
    # comparison; forecasts aren't compared here, for now. Blended to the time
    # at the top of the descent. Kept as a one-entry `members` dict so a
    # forecast comparison could be added back without reshaping the file.
    # From the committed points_history.json first (hrrr_actual_profiles()),
    # so the analysis rebuilds from the repo alone.
    from analyze_real_flight import hrrr_actual_profiles
    by_hour, _ = hrrr_actual_profiles(site_id, target_date)
    actual_by_hour = {str(h): p for h, p in by_hour.items()}
    actual_profile, blend_meta = _blend_by_time(actual_by_hour, gps[0].t)
    members = {"actual": actual_profile}

    # Smoothing variants (descent_smoothing.py): raw 1 Hz fixes -> smoothed
    # 1 Hz track -> bands. Detection and smoothing run per descent phase
    # (drogue above main deploy, main below), each on its own.
    import numpy as np
    import descent_smoothing as ds

    main_ft = (summary.get("main_deploy") or {}).get("altitude_agl_ft")
    split = next((k for k, p in enumerate(track) if main_ft is not None and p["alt"] <= main_ft), len(track))
    phases = [(n, a0, b0) for n, a0, b0 in (("drogue", 0, split), ("main", split, len(track))) if b0 - a0 >= 2]
    if main_ft is None:
        phases = [("descent", 0, len(track))]
    T = np.array([p["t"] for p in track])
    X = np.array([p["x"] for p in track])
    Y = np.array([p["y"] for p in track])
    Z = np.array([p["alt"] for p in track])
    jitter = ds.gps_jitter_ft(T, X, Y)
    phase_info = []
    for name, a0, b0 in phases:
        det = ds.detect_oscillation(T[a0:b0], X[a0:b0], Y[a0:b0], Z[a0:b0], actual_profile)
        rate = (Z[a0] - Z[b0 - 1]) / max(T[b0 - 1] - T[a0], 1e-9)
        phase_info.append({"name": name, "top_ft": round(float(Z[a0])), "bottom_ft": round(float(Z[b0 - 1])),
                           "i0": a0, "i1": b0, "descent_rate_ftps": round(float(rate), 1), "detection": det})

    variants = {}
    for key in ("raw", "ma", "ma2", "lowpass"):
        xs, ys, cov = X.copy(), Y.copy(), np.ones(len(track))
        vphases = []
        for ph in phase_info:
            a0, b0, det = ph["i0"], ph["i1"], ph["detection"]
            applied = key != "raw" and det["significant"]
            entry = {"name": ph["name"], "top_ft": ph["top_ft"], "bottom_ft": ph["bottom_ft"], "applied": applied}
            if applied:
                per = det["period_s"]
                xs[a0:b0], ys[a0:b0], cov[a0:b0] = ds.smooth_xy(T[a0:b0], X[a0:b0], Y[a0:b0], per, key, GAP_S)
                width = {"ma": per, "ma2": 2 * per, "lowpass": 2 * per}[key]
                p_raw = ds.oscillation_power(T[a0:b0], X[a0:b0], Y[a0:b0], Z[a0:b0], actual_profile, per)
                p_sm = ds.oscillation_power(T[a0:b0], xs[a0:b0], ys[a0:b0], Z[a0:b0], actual_profile, per)
                lo, hi = ds.PERIOD_RANGE_S
                w_raw = ds.oscillation_power(T[a0:b0], X[a0:b0], Y[a0:b0], Z[a0:b0], actual_profile, per, lo, hi)
                w_sm = ds.oscillation_power(T[a0:b0], xs[a0:b0], ys[a0:b0], Z[a0:b0], actual_profile, per, lo, hi)
                entry.update({"period_s": per, "window_s": width, "window_ft": round(width * ph["descent_rate_ftps"]),
                              "oscillation_power_left_pct": round(100 * p_sm / p_raw, 1) if p_raw > 0 else None,
                              # whole 6-100 s range: a broad swing (Pawhuska ~25-64 s) isn't
                              # all near the detected period
                              "power_left_6_100_pct": round(100 * w_sm / w_raw, 1) if w_raw > 0 else None,
                              "removed_rms_ft": round(float(np.sqrt(np.mean((xs[a0:b0] - X[a0:b0]) ** 2 + (ys[a0:b0] - Y[a0:b0]) ** 2))), 1)})
            vphases.append(entry)
        vtrack = [dict(p, x=float(xs[k]), y=float(ys[k]), cov=float(cov[k])) for k, p in enumerate(track)]
        spans, per_fix, rows, acc = _bands_from(vtrack, members, elev_ft, lat)
        misses = [r["models"]["actual"]["delta"] for r in rows]
        num = sum(m1[0] * m2[0] + m1[1] * m2[1] for m1, m2 in zip(misses, misses[1:]))
        den = sum(m[0] ** 2 + m[1] ** 2 for m in misses) or 1e-9
        v = {**ds.METHODS[key], "key": key, "phases": vphases,
             "stats": {
                 # Lag-1 correlation of consecutive band delta vectors: alternating
                 # (noise from a swing sampled at changing phase) is negative;
                 # real layered wind error is positive.
                 "band_delta_lag1_corr": round(num / den, 2),
                 "sum_band_delta_ft": round(sum(math.hypot(*m) for m in misses), 1),
                 "worst_band_mph": max((r["models"]["actual"]["err_mph"] for r in rows), default=0),
                 "drift_change_ft": round(math.hypot(xs[-1] - X[-1] - (xs[0] - X[0]), ys[-1] - Y[-1] - (ys[0] - Y[0])), 2),
             },
             # [i, dt, top, bot, rx, ry, gap, vx, vy]: vx/vy are the restart
             # velocity, published so the browser's comparison calculator
             # (model-compare.js) restarts from the same one: refitting it from
             # the stored track flips fixes in/out of the +/- 2 s window when
             # times rounded to 0.01 s land on its edge (Hearne: 4 ft on a fix).
             # dt to 0.1 ms: at 0.01 s a steady 1.016 s logger stores 1.02 on every
             # fix, a 0.4% same-sign bias in the browser's re-sim (J270).
             "spans": [[sp["i"], round(sp["dt"], 4), round(sp["top"], 1), round(sp["bot"], 1), round(sp["rx"], 1), round(sp["ry"], 1), sp["gap"],
                        round(sp["vel"][0], 3), round(sp["vel"][1], 3)]
                       for sp in spans],
             "fixes_sim": per_fix,
             "bands": rows,
             "totals": {m: {"delta": acc[m], "ft": round(math.hypot(*acc[m]), 1)} for m in members}}
        if key != "raw":
            v["xy"] = [[round(float(xs[k]), 1), round(float(ys[k]), 1)] for k in range(len(track))]
        variants[key] = v

    return {
        "site_id": site_id, "target_date": str(target_date), "label": label,
        "privacy": "Published GPS data has been sterilized",
        "band_ft": BAND_FT, "gap_s": GAP_S, "altitude_source": altitude_source,
        "descent_start_local": gps[0].t.strftime("%H:%M:%S"), "landed_local": gps[-1].t.strftime("%H:%M:%S"),
        "wind": {"source": "HRRR analysis (actual)", **blend_meta},
        "members": list(members),
        "model_levels_ft": {m: [round(r[0]) for r in p] for m, p in members.items()},
        "track": [[round(p["t"], 2), round(p["alt"], 1), round(p["x"], 1), round(p["y"], 1), p["sats"]] for p in track],
        "smoothing": {
            "order": "raw 1 Hz fixes -> smoothed 1 Hz track -> 250 ft bands",
            "p_max": ds.P_MAX, "period_range_s": list(ds.PERIOD_RANGE_S),
            "gps_jitter_ft": round(jitter, 1) if jitter == jitter else None,
            "phases": phase_info,
        },
        "default_variant": "raw",
        "variants": variants,
    }


def _bands_from(track: list[dict], members: dict, elev_ft: float, lat: float):
    """Per-fix re-anchored sims over one version of the track (raw or
    smoothed x/y, real altitude), split into BAND_FT bands. Returns
    (spans, per_fix sims, band rows top-down, accumulated delta per member)."""
    spans = []
    for i in range(len(track) - 1):
        a, b = track[i], track[i + 1]
        dt = b["t"] - a["t"]
        if dt <= 0:
            continue
        spans.append({"i": i, "dt": dt, "top": a["alt"], "bot": b["alt"], "rx": b["x"] - a["x"], "ry": b["y"] - a["y"],
                      "vel": _velocity(track, i), "gap": dt > GAP_S, "cov": min(a.get("cov", 1.0), b.get("cov", 1.0)),
                      "sats": min(x for x in (a["sats"], b["sats"]) if x is not None) if (a["sats"] or b["sats"]) else None,
                      "pieces": _band_pieces(a["alt"], b["alt"])})

    def band_key(z):
        # Clamped at the ground: a non-descending span at 0 ft becomes a 0.5 ft
        # "hover" piece just below it, which belongs to the 0-250 band.
        return math.floor(max(0.0, z) / BAND_FT) * BAND_FT

    bands = {}

    def band(k):
        if k not in bands:
            bands[k] = {"bottom": k, "top": k + BAND_FT, "seconds": 0.0, "fixes": 0, "gap": False, "min_sats": None,
                        "cov": 1.0, "real": [0.0, 0.0], "sim": {m: [0.0, 0.0] for m in members}}
        return bands[k]

    per_fix = {m: [] for m in members}
    for sp in spans:
        hi, lo = max(sp["top"], sp["bot"]), min(sp["top"], sp["bot"])
        total = hi - lo
        pieces = sp["pieces"] if total >= 0.5 else [(hi, hi - 0.5)]
        fracs = [((p[0] - p[1]) / total) if total >= 0.5 else 1.0 for p in pieces]
        for m, prof in members.items():
            sims = _span_sim(prof, sp["top"], sp["bot"], sp["dt"], sp["vel"], elev_ft, lat, pieces)
            per_fix[m].append([round(sum(s[0] for s in sims), 2), round(sum(s[1] for s in sims), 2)])
            for (p_top, p_bot), (dx, dy) in zip(pieces, sims):
                bd = band(band_key((p_top + p_bot) / 2))
                bd["sim"][m][0] += dx
                bd["sim"][m][1] += dy
        for (p_top, p_bot), f in zip(pieces, fracs):
            bd = band(band_key((p_top + p_bot) / 2))
            bd["seconds"] += sp["dt"] * f
            bd["real"][0] += sp["rx"] * f
            bd["real"][1] += sp["ry"] * f
            bd["gap"] = bd["gap"] or sp["gap"]
            bd["cov"] = min(bd["cov"], sp["cov"])
            if sp["sats"] is not None:
                bd["min_sats"] = sp["sats"] if bd["min_sats"] is None else min(bd["min_sats"], sp["sats"])
    for p in track[1:]:
        if band_key(p["alt"]) in bands:
            bands[band_key(p["alt"])]["fixes"] += 1

    # Band rows, top-down, with accumulated deltas and the (variant's)
    # position at the band's bottom edge (the anchor for the 3D arrow).
    rows = []
    acc = {m: [0.0, 0.0] for m in members}
    zmin = min(p["alt"] for p in track)
    for k in sorted(bands, reverse=True):
        bd = bands[k]
        anchor = _position_at_alt(track, max(bd["bottom"], zmin))
        row = {"top": bd["top"], "bottom": bd["bottom"], "seconds": round(bd["seconds"], 2), "fixes": bd["fixes"],
               "gap": bd["gap"], "min_sats": bd["min_sats"], "coverage": round(bd["cov"], 2),
               "anchor": [round(anchor[0], 1), round(anchor[1], 1)],
               "real": [round(bd["real"][0], 1), round(bd["real"][1], 1)], "models": {}}
        for m in members:
            sx, sy = bd["sim"][m]
            dx, dy = bd["real"][0] - sx, bd["real"][1] - sy
            acc[m][0] += dx
            acc[m][1] += dy
            secs = bd["seconds"] or 1e-9
            row["models"][m] = {
                "sim": [round(sx, 1), round(sy, 1)],
                "delta": [round(dx, 1), round(dy, 1)],
                "err_mph": round(math.hypot(dx, dy) / secs * MPH_PER_FTPS, 2),
                "acc": [round(acc[m][0], 1), round(acc[m][1], 1)],
            }
        rows.append(row)
    return spans, per_fix, rows, acc


def _position_at_alt(track: list[dict], z: float) -> tuple[float, float]:
    """Real (x, y) where the track first descends through altitude z
    (linear between the two fixes that bracket it)."""
    for a, b in zip(track, track[1:]):
        if (a["alt"] - z) * (b["alt"] - z) <= 0 and a["alt"] != b["alt"]:
            f = (a["alt"] - z) / (a["alt"] - b["alt"])
            return a["x"] + f * (b["x"] - a["x"]), a["y"] + f * (b["y"] - a["y"])
    last = min(track, key=lambda p: abs(p["alt"] - z))
    return last["x"], last["y"]


def analysis_path(summary_out_path: str) -> Path:
    """site/data/<site>/real_flights/<stem>_summary.json -> .../analysis/<stem>_analysis.json"""
    p = Path(summary_out_path)
    return p.parent / "analysis" / (p.name.replace("_summary.json", "_analysis.json"))


def write_analysis(summary_out_path: str, analysis: dict) -> Path:
    out = analysis_path(summary_out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(analysis, separators=(",", ":")))
    return out

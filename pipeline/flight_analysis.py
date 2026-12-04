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

Output is LOCAL ONLY (user, 2026-12-03/04): it carries the GPS track. Written
to site/data/<site>/real_flights/analysis/ (gitignored) so the local viewer's
"Flight analysis" button can load it on demand. Built from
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
    _, actual_by_hour = sz.compute_actual_points(site_id, target_date)
    if not actual_by_hour:
        raise ValueError(f"no HRRR-analysis pull for {site_id} {target_date} (pull_historical.py) -- nothing to compare against")
    actual_profile, blend_meta = _blend_by_time(actual_by_hour, gps[0].t)
    members = {"actual": actual_profile}

    # Spans between consecutive fixes, split into band pieces.
    spans = []
    for i in range(len(track) - 1):
        a, b = track[i], track[i + 1]
        dt = b["t"] - a["t"]
        if dt <= 0:
            continue
        spans.append({"i": i, "dt": dt, "top": a["alt"], "bot": b["alt"], "rx": b["x"] - a["x"], "ry": b["y"] - a["y"],
                      "vel": _velocity(track, i), "gap": dt > GAP_S,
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
                        "real": [0.0, 0.0], "sim": {m: [0.0, 0.0] for m in members}}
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
            if sp["sats"] is not None:
                bd["min_sats"] = sp["sats"] if bd["min_sats"] is None else min(bd["min_sats"], sp["sats"])
    for p in track[1:]:
        if band_key(p["alt"]) in bands:
            bands[band_key(p["alt"])]["fixes"] += 1

    # Band rows, top-down, with accumulated deltas and the real position at the
    # band's bottom edge (the anchor for the 3D arrow).
    rows = []
    acc = {m: [0.0, 0.0] for m in members}
    for k in sorted(bands, reverse=True):
        bd = bands[k]
        z = bd["bottom"] if bd["bottom"] >= min(p["alt"] for p in track) else min(p["alt"] for p in track)
        anchor = _position_at_alt(track, z)
        row = {"top": bd["top"], "bottom": bd["bottom"], "seconds": round(bd["seconds"], 2), "fixes": bd["fixes"],
               "gap": bd["gap"], "min_sats": bd["min_sats"], "anchor": [round(anchor[0], 1), round(anchor[1], 1)],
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

    return {
        "site_id": site_id, "target_date": str(target_date), "label": label,
        "local_only": "Contains the GPS track: never publish (see flight_analysis.py).",
        "band_ft": BAND_FT, "gap_s": GAP_S, "altitude_source": altitude_source,
        "descent_start_local": gps[0].t.strftime("%H:%M:%S"), "landed_local": gps[-1].t.strftime("%H:%M:%S"),
        "wind": {"source": "HRRR analysis (actual)", **blend_meta},
        "members": list(members),
        "model_levels_ft": {m: [round(r[0]) for r in p] for m, p in members.items()},
        "track": [[round(p["t"], 2), round(p["alt"], 1), round(p["x"], 1), round(p["y"], 1), p["sats"]] for p in track],
        # One row per fix interval: [track index of the upper fix, seconds,
        # top ft, bottom ft, real dx, real dy, gap?]; fixes_sim[m][k] is the
        # simulated (dx, dy) for the same row.
        "spans": [[sp["i"], round(sp["dt"], 2), round(sp["top"], 1), round(sp["bot"], 1), round(sp["rx"], 1), round(sp["ry"], 1), sp["gap"]]
                  for sp in spans],
        "fixes_sim": per_fix,
        "bands": rows,
        "totals": {m: {"delta": acc[m], "ft": round(math.hypot(*acc[m]), 1)} for m in members},
    }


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

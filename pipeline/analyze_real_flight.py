"""Compare a real GPS-tracked flight against this pipeline's own forecasts/actuals.

Two halves, deliberately kept separate:
  1. The reusable core below: flight segmentation (apogee/main-deploy),
     ground-referenced descent-rate derivation, wind-time interpolation,
     re-simulation via splash_zones.simulate(), and comparison against
     published forecasts/hulls -- independent of what tracker format the
     raw samples came from.
  2. Tracker-specific loaders (see load_deluxe_tracker_csv() at the bottom):
     turn one specific raw export format into the plain FlightSample list
     the core consumes. Each tracker/export format needs its own small
     loader like this until there's a standard format to write one general
     parser against -- expect these to multiply/get replaced, unlike the
     core above.

Raw tracker logs (per-second GPS/telemetry, potentially identifying of a
specific flier) are never published -- see pipeline/data/actuals/ in
.gitignore. Only this script's derived summary JSON is.
"""

import json
import math
import os
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pandas as pd

import config
import splash_zones as sz


@dataclass
class FlightSample:
    t: datetime
    agl_ft: float
    lat: float
    lon: float
    horzv_fps: float = 0.0
    heading_deg: float = 0.0
    vertv_fps: float | None = None  # if the tracker reports it directly; derived from agl_ft deltas otherwise
    sats: int | None = None  # satellites in the fix, where the source reports it (data-quality flags)
    hdop: float | None = None  # horizontal dilution of precision, where reported (lower is better)


# --- Reusable core -----------------------------------------------------------

def _vertv(samples: list[FlightSample], i: int) -> float:
    if samples[i].vertv_fps is not None:
        return samples[i].vertv_fps
    if i == 0:
        return 0.0
    dt = (samples[i].t - samples[i - 1].t).total_seconds()
    return (samples[i - 1].agl_ft - samples[i].agl_ft) / dt if dt > 0 else 0.0


def find_apogee_index(samples: list[FlightSample]) -> int:
    return max(range(len(samples)), key=lambda i: samples[i].agl_ft)


def find_liftoff_index(samples: list[FlightSample], ground_agl_baseline: float, apogee_idx: int, threshold_ft: float = 150.0) -> int:
    """Last sample before apogee that's still within threshold_ft of the
    ground-level baseline -- an approximation of "moment of launch," since
    trackers often lose or degrade their fix right at liftoff (vibration,
    rapid acceleration) so the true first instant of motion is rarely a
    clean fix to point to directly."""
    idx = 0
    for i in range(apogee_idx):
        if samples[i].agl_ft - ground_agl_baseline < threshold_ft:
            idx = i
    return idx


def boost_angle_from_vertical(apogee_offset_dist_ft: float, apogee_agl_ft: float) -> float:
    """Angle (deg) between vertical and the line from the pad to apogee --
    the real-flight equivalent of config.BOOST_ANGLE_OFF_VERTICAL_DEG,
    measured directly from GPS rather than assumed. A sanity check on that
    config value, not something to recalibrate it from off a single flight."""
    return math.degrees(math.atan2(apogee_offset_dist_ft, apogee_agl_ft))


def find_main_deploy_index(samples: list[FlightSample], apogee_idx: int) -> int | None:
    """First index after apogee where the descent rate settles onto a
    slower regime. Looks for a sustained (3-sample) drop below 65% of the
    trailing 6-sample baseline rate -- the real transition eases over a
    sample or two rather than a single sharp cliff, so a bare threshold
    crossing false-triggers on noise."""
    for i in range(apogee_idx + 7, len(samples) - 3):
        baseline = sum(abs(_vertv(samples, j)) for j in range(i - 6, i)) / 6
        if baseline <= 40:
            continue
        if all(abs(_vertv(samples, j)) < baseline * 0.65 for j in range(i, i + 3)):
            return i
    return None


def find_main_deploy_index_peak(samples: list[FlightSample], apogee_idx: int) -> int | None:
    """Fallback for find_main_deploy_index(), used only when that returns
    None. Compares against the PEAK trailing 6-sample rate seen so far
    instead of the trailing rate itself. A main that opens gradually over
    3-4 s, followed by a snap bounce (Pawhuska 2026-09-27: 72 -> 56 -> 45 ->
    22 fps, then GPS altitude briefly rising), drags the trailing baseline
    down with it, so the primary detector never fires. Not the primary detector:
    on a high flight the peak is the fast thin-air drogue rate, so it fires
    early (Hearne 2026-07-11: 3 s before the real step at 12:15:11)."""
    peak = 0.0
    for i in range(apogee_idx + 7, len(samples) - 3):
        peak = max(peak, sum(abs(_vertv(samples, j)) for j in range(i - 6, i)) / 6)
        if peak <= 40:
            continue
        if all(abs(_vertv(samples, j)) < peak * 0.65 for j in range(i, i + 3)):
            return i
    return None


def implied_ground_rate(samples: list[FlightSample], site_elev_ft: float) -> tuple[float, float, float]:
    """(mean, min, max) ground-level-equivalent descent rate (fps) for a
    segment, inverting splash_zones.air_density_ratio() point-by-point
    (avg altitude between consecutive samples) rather than assuming one
    flat rate for the whole segment -- matches how the sim itself scales
    rate continuously with altitude, not in one jump."""
    rates = []
    ground_rho = sz.air_density_ratio(site_elev_ft / 3.28084)
    for a, b in zip(samples, samples[1:]):
        dt = (b.t - a.t).total_seconds()
        if dt <= 0:
            continue
        observed_rate = (a.agl_ft - b.agl_ft) / dt
        if observed_rate <= 0:
            continue
        mid_alt_agl = (a.agl_ft + b.agl_ft) / 2
        rho_here = sz.air_density_ratio((mid_alt_agl + site_elev_ft) / 3.28084)
        rates.append(observed_rate * math.sqrt(rho_here / ground_rho))
    return sum(rates) / len(rates), min(rates), max(rates)


def segment_between_altitudes(samples: list[FlightSample], lo_agl: float, hi_agl: float) -> list[FlightSample]:
    return [s for s in samples if lo_agl <= s.agl_ft <= hi_agl]


def check_density_scaling(drogue_segment: list[FlightSample], main_deploy_agl: float, site_elev_ft: float,
                           early_skip_ft: float = 300.0, early_window_ft: float = 2000.0,
                           late_skip_ft: float = 250.0, late_window_ft: float = 2000.0) -> dict | None:
    """Compares the drogue phase's implied ground-equivalent rate measured
    early (soon after the chute's fully inflated and stable, skipping the
    initial apogee transient where the rocket is still transitioning out of
    flight) against late (just before main, skipping a buffer for main's
    own inflation blending into the reading) -- if the air-density scaling
    this pipeline uses (splash_zones.air_density_ratio()/descent_rate_at(),
    a pure v ~ 1/sqrt(density) model) is right, these two should come out
    close to each other despite being measured at very different altitudes
    (and so very different air densities), since normalizing that
    difference out is the entire point of the scaling. A real, systematic
    gap between them would suggest the model doesn't fully hold, not just
    measurement noise -- None if there isn't enough of the drogue phase to
    split into two clean, non-overlapping windows.
    """
    apogee_agl = drogue_segment[0].agl_ft
    early = segment_between_altitudes(drogue_segment, apogee_agl - early_skip_ft - early_window_ft, apogee_agl - early_skip_ft)
    late = segment_between_altitudes(drogue_segment, main_deploy_agl + late_skip_ft, main_deploy_agl + late_skip_ft + late_window_ft)
    if len(early) < 3 or len(late) < 3:
        return None
    early_rate, early_lo, early_hi = implied_ground_rate(early, site_elev_ft)
    late_rate, late_lo, late_hi = implied_ground_rate(late, site_elev_ft)
    return {
        "early_drogue": {
            "mean_ground_equivalent_fps": round(early_rate, 1), "range": [round(early_lo, 1), round(early_hi, 1)],
            "altitude_range_agl_ft": [round(min(s.agl_ft for s in early)), round(max(s.agl_ft for s in early))],
            "n_samples": len(early),
        },
        "late_drogue": {
            "mean_ground_equivalent_fps": round(late_rate, 1), "range": [round(late_lo, 1), round(late_hi, 1)],
            "altitude_range_agl_ft": [round(min(s.agl_ft for s in late)), round(max(s.agl_ft for s in late))],
            "n_samples": len(late),
        },
        "pct_difference": round(abs(early_rate - late_rate) / ((early_rate + late_rate) / 2) * 100, 1),
    }


def latlon_to_ft(lat: float, lon: float, pad_lat: float, pad_lon: float) -> tuple[float, float]:
    """(x_ft east, y_ft north) offset from (pad_lat, pad_lon) -- same
    equirectangular-ish local-scale convention build_zone_data() uses."""
    m_per_deg_lat = 111320
    m_per_deg_lon = 111320 * math.cos(math.radians(pad_lat))
    x_ft = (lon - pad_lon) * m_per_deg_lon / 0.3048
    y_ft = (lat - pad_lat) * m_per_deg_lat / 0.3048
    return x_ft, y_ft


def gps_horizontal_velocity(samples: list[FlightSample], i: int, window_s: float = 2.0,
                            require_both_sides: bool = False) -> tuple[float, float, int]:
    """(vx east, vy north) ft/s at samples[i], as the least-squares slope of
    GPS position against time over the fixes within +/- window_s. Taken from
    positions, never a board's own velocity fields (see the retired
    BlueRaven's saturated gyro), and a slope over several fixes rather than
    a single difference, so one noisy fix can't dominate. Returns (0, 0, n)
    if fewer than 2 fixes fall in the window. Fixes far from i in time (e.g.
    across a boost blackout) are outside the window and ignored.
    require_both_sides: also (0, 0) unless there are fixes both before and
    after i. Used at apogee: GPS often loses lock under boost and only comes
    back on the way down, and the first fix after a blackout isn't apogee, so
    its velocity isn't apogee velocity."""
    t0 = samples[i].t
    pts = []
    for s in samples:
        dt = (s.t - t0).total_seconds()
        if abs(dt) <= window_s + 1e-9:
            x, y = latlon_to_ft(s.lat, s.lon, samples[i].lat, samples[i].lon)
            pts.append((dt, x, y))
    if len(pts) < 2 or (require_both_sides and not (any(p[0] < 0 for p in pts) and any(p[0] > 0 for p in pts))):
        return 0.0, 0.0, len(pts)
    mt = sum(p[0] for p in pts) / len(pts)
    var = sum((p[0] - mt) ** 2 for p in pts)
    if var <= 0:
        return 0.0, 0.0, len(pts)
    vx = sum((p[0] - mt) * p[1] for p in pts) / var
    vy = sum((p[0] - mt) * p[2] for p in pts) / var
    return vx, vy, len(pts)


def gps_velocity_after_blackout(samples: list[FlightSample], i: int, span_s: float = 4.0, gap_s: float = 2.0,
                                max_vz_fps: float = 20.0) -> tuple[float, float, int] | None:
    """(vx, vy, n) at samples[i] from fixes after it only, for an apogee fix
    that ends a boost blackout (no fix in the gap_s before it), so
    gps_horizontal_velocity()'s both-sides rule can't apply. Least-squares
    position slope over samples[i] and the fixes up to span_s after it.

    Only if that fix is at apogee, not already falling: the vertical speed
    at the fix, from the drop to the next fix less free fall over the
    interval, must be under max_vz_fps (drag only makes that estimate
    lower). Hutto 2026-11-07: GPS back at 09:09:02, 1 s before baro apogee,
    139 ft drop in the next 4 s: ~0 fps, used. Pawhuska: first fix ~12 s
    after apogee at ~87 fps: rejected. None when it doesn't apply."""
    t0 = samples[i].t
    if any(0 < (t0 - s.t).total_seconds() <= gap_s for s in samples):
        return None
    after = [s for s in samples if 0 < (s.t - t0).total_seconds() <= span_s]
    if not after:
        return None
    dt = (after[0].t - t0).total_seconds()
    if (samples[i].agl_ft - after[0].agl_ft) / dt - 0.5 * 32.174 * dt > max_vz_fps:
        return None
    pts = [(0.0, 0.0, 0.0)] + [((s.t - t0).total_seconds(), *latlon_to_ft(s.lat, s.lon, samples[i].lat, samples[i].lon)) for s in after]
    mt = sum(p[0] for p in pts) / len(pts)
    var = sum((p[0] - mt) ** 2 for p in pts)
    vx = sum((p[0] - mt) * p[1] for p in pts) / var
    vy = sum((p[0] - mt) * p[2] for p in pts) / var
    return vx, vy, len(pts)


def find_sim_start(samples: list[FlightSample], apogee_idx: int, main_idx: int, profile, pad_lat: float, pad_lon: float,
                   rail_xy: tuple[float, float], apogee_xy: tuple[float, float], excess_fps: float = 15.0,
                   min_boost_ft: float = 100.0, max_s: float = 60.0) -> tuple[int, dict | None]:
    """Where the descent sim can start: apogee, unless the rocket is still
    coasting on its boost velocity there. The sim's stopping distance
    assumes the drogue is out at full descent rate from the start; a rocket
    still in one piece (drogue on a delay, slow to inflate) carries its
    apogee velocity much farther. Hutto 2026-11-07: ~50 fps NNW held for 7 s
    after apogee (~320 ft), then ~10 fps; the sim bled it in ~1 s (~50 ft).

    Coasting: in the fix interval leaving apogee, the GPS ground velocity
    minus the HRRR wind has over excess_fps along the rail-to-apogee
    direction (the boost's own horizontal velocity), and apogee is at least
    min_boost_ft from the rail. The sim then starts at the first fix after
    which two intervals in a row are under excess_fps, from that real
    position and altitude. Returns (index, coast info) or (apogee_idx, None).
    If the coast never settles within max_s (or before main), apogee is used
    and the info says so."""
    bx, by = apogee_xy[0] - rail_xy[0], apogee_xy[1] - rail_xy[1]
    bd = math.hypot(bx, by)
    if bd < min_boost_ft:
        return apogee_idx, None
    ux, uy = bx / bd, by / bd
    xy = [latlon_to_ft(x.lat, x.lon, pad_lat, pad_lon) for x in samples]

    def excess(j):
        if j + 1 >= len(samples):
            return None
        dt = (samples[j + 1].t - samples[j].t).total_seconds()
        if not 0 < dt <= 5:
            return None
        vx, vy = (xy[j + 1][0] - xy[j][0]) / dt, (xy[j + 1][1] - xy[j][1]) / dt
        wx, wy = sz.interp_uv(profile, (samples[j].agl_ft + samples[j + 1].agl_ft) / 2)
        return (vx - wx) * ux + (vy - wy) * uy

    e0 = excess(apogee_idx)
    if e0 is None or e0 < excess_fps:
        return apogee_idx, None
    t_ap = samples[apogee_idx].t
    info = {"excess_at_apogee_fps": round(e0, 1), "threshold_fps": excess_fps,
            "boost_bearing_deg": round(math.degrees(math.atan2(ux, uy)) % 360, 1)}
    for j in range(apogee_idx + 1, main_idx - 1):
        if (samples[j].t - t_ap).total_seconds() > max_s:
            break
        e1, e2 = excess(j), excess(j + 1)
        if e1 is not None and e2 is not None and e1 < excess_fps and e2 < excess_fps:
            info.update(seconds_after_apogee=round((samples[j].t - t_ap).total_seconds(), 1),
                        altitude_drop_ft=round(samples[apogee_idx].agl_ft - samples[j].agl_ft, 1),
                        horizontal_ft=round(math.hypot(xy[j][0] - apogee_xy[0], xy[j][1] - apogee_xy[1]), 1))
            return j, info
    info["note"] = f"coast didn't settle within {max_s:.0f} s or before main: sim starts at apogee"
    return apogee_idx, info


def extrapolate_touchdown(last: FlightSample, ground_agl_baseline: float, main_ground_rate: float) -> tuple[float, float, float]:
    """(lat, lon, seconds_extrapolated) for the point where the tracker's
    own AGL scale would read `ground_agl_baseline` -- most trackers don't
    have a real fix right at touchdown, so this projects forward from the
    last real one using its own heading/horizontal speed. Pass the
    tracker's real measured ground-level AGL reading as the baseline, not
    0 -- its own "AGL" zero-point is whatever it was calibrated/reset to,
    which is often offset from true ground level by tens of feet."""
    remaining_agl = last.agl_ft - ground_agl_baseline
    remaining_time_s = remaining_agl / main_ground_rate
    heading_rad = math.radians(last.heading_deg)
    dx_ft = last.horzv_fps * remaining_time_s * math.sin(heading_rad)
    dy_ft = last.horzv_fps * remaining_time_s * math.cos(heading_rad)
    m_per_deg_lat = 111320
    m_per_deg_lon = 111320 * math.cos(math.radians(last.lat))
    lat = last.lat + (dy_ft * 0.3048) / m_per_deg_lat
    lon = last.lon + (dx_ft * 0.3048) / m_per_deg_lon
    return lat, lon, remaining_time_s


def hrrr_actual_profiles(site_id: str, target_date: date) -> tuple[dict[int, list[tuple[float, float, float]]], str]:
    """({local hour: (agl_ft, speed_mph, dir_deg) profile}, source) of the
    HRRR analysis for a site/date.

    Read from the committed points_history.json (actual_wind_profile, which
    the NOAA actuals cron publishes the day after a launch), so a flight can
    be analysed from the repo alone: the raw GRIB-derived parquet the cron
    pulls stays on its runner (pipeline/data/*/raw/ is gitignored). Falls back
    to a local raw parquet (pull_historical.py --actual-only) when the date
    has no published profile. The published profile is the same
    build_actual_profile() output, rounded to 2 decimals."""
    hist = config.SITE_DIR / "data" / site_id / "live" / str(target_date) / "points_history.json"
    if hist.exists():
        awp = json.loads(hist.read_text()).get("actual_wind_profile") or {}
        profiles = {int(h): [tuple(float(v) for v in pt) for pt in prof] for h, prof in awp.items() if len(prof) >= 2}
        if profiles:
            return profiles, f"site/data/{site_id}/live/{target_date}/points_history.json"
    raw_path = Path(config.DATA_DIR) / site_id / "raw" / f"{target_date}_actual.parquet"
    if raw_path.exists():
        raw = pd.read_parquet(raw_path)
        site_elev_ft = config.elev_ft_for_site(site_id)
        profiles = {}
        for h in config.WIND_PROFILE_HOURS_LOCAL:
            hdt = sz.datetime.combine(target_date, sz.dtime(h, 0), tzinfo=sz._SITE_TZ).astimezone(sz.timezone.utc).replace(tzinfo=None)
            prof = sz.build_actual_profile(raw[raw["valid_time"] == hdt], site_elev_ft)
            if len(prof) >= 2:
                profiles[h] = prof
        if profiles:
            return profiles, f"raw {raw_path.name} (local)"
    raise SystemExit(f"no HRRR analysis for {site_id} {target_date}: not in points_history.json "
                     f"(the NOAA actuals cron publishes it the day after a launch), and no local raw parquet "
                     f"(python pull_historical.py --site {site_id} --actual-only {target_date})")


def hrrr_bracket(profiles: dict, t: datetime) -> tuple[int, int, float]:
    """(hour_a, hour_b, weight_b): the published hours either side of local
    time `t` and how far `t` sits between them. Clamped to the first/last
    hour outside the published range. Older dates publish 9/11/13/15 only,
    newer ones every hour 8-17. Replaces fixed 11:00/13:00 hours (before
    2026-12-04), which clamped a 13:50 launch to 13:00 and a 10:41 one to
    11:00."""
    hours = sorted(profiles)
    m = t.hour * 60 + t.minute + t.second / 60
    a = max((h for h in hours if h * 60 <= m), default=hours[0])
    b = min((h for h in hours if h * 60 > m), default=hours[-1])
    if a == b or b < a:
        return a, a, 0.0
    return a, b, max(0.0, min(1.0, (m - a * 60) / ((b - a) * 60)))


def circular_blend(d0: float, d1: float, w: float) -> float:
    diff = ((d1 - d0 + 180) % 360) - 180
    return (d0 + w * diff) % 360


def blend_wind_profiles(profile_a: list[tuple[float, float, float]], profile_b: list[tuple[float, float, float]], weight_b: float) -> list[tuple[float, float, float]]:
    """Blend two (agl_ft, speed_mph, dir_deg) profiles (e.g. the bracketing
    SPLASH_HOURS_LOCAL actual/analysis samples either side of a real launch
    time) by altitude level, weighted `weight_b` toward profile_b. Only
    levels present in both are kept -- both sides come from the same
    HRRR-analysis pull, so in practice the level sets always match."""
    a_by_alt = {round(alt, 1): (s, d) for alt, s, d in profile_a}
    b_by_alt = {round(alt, 1): (s, d) for alt, s, d in profile_b}
    blended = []
    for alt in sorted(set(a_by_alt) & set(b_by_alt)):
        # Blended as a wind VECTOR (u/v components), same as app.js's
        # blendProfilesForTime() and splash_zones.interp_uv(): a wind backing
        # through 180deg between the two hours passes through calm rather
        # than swinging round the compass at full speed.
        u0, v0 = sz.wind_uv(*a_by_alt[alt])
        u1, v1 = sz.wind_uv(*b_by_alt[alt])
        speed, direction = sz.uv_wind(u0 + weight_b * (u1 - u0), v0 + weight_b * (v1 - v0))
        blended.append((alt, speed, direction))
    return blended


def pct_of_actual_drift(delta_ft: float, actual_dist_ft: float) -> float | None:
    """Delta as a percentage of how far the wind actually carried the rocket
    that day -- the same framing the History accuracy table uses (500ft
    reads very differently against a 3,500ft actual drift than against a
    500ft one). None if the actual drift itself was ~0 (percentage isn't
    meaningful against a near-zero denominator)."""
    return round(delta_ft / actual_dist_ft * 100, 1) if actual_dist_ft > 1 else None


def point_in_polygon(x: float, y: float, poly: list[list[float]]) -> bool:
    inside = False
    n = len(poly)
    for i in range(n):
        x0, y0 = poly[i]
        x1, y1 = poly[(i + 1) % n]
        if ((y0 > y) != (y1 > y)) and (x < (x1 - x0) * (y - y0) / (y1 - y0) + x0):
            inside = not inside
    return inside


def _delta(x_ft: float, y_ft: float, real_x_ft: float, real_y_ft: float, real_dist_ft: float, pct_key: str = "pct_of_actual_drift") -> dict:
    d = math.hypot(x_ft - real_x_ft, y_ft - real_y_ft)
    return {"ft": round(d, 1), pct_key: pct_of_actual_drift(d, real_dist_ft)}


def nearest_altitude_bucket(site_id: str, target_date: date, apogee_agl_ft: float) -> int:
    """Snap to the altitude ladder the *published* zone JSON for this date
    actually used, not today's config.altitudes_for_site() -- the two
    diverge whenever config.ALTITUDES_MASTER_FT changes (as it did 2026-08),
    and compare_to_pipeline() degrades silently (empty model_forecasts/
    within_published_core_hull, no error) against a bucket the published
    file has never heard of. Falls back to today's config if nothing's
    published yet for this site/date."""
    live_dir = config.SITE_DIR / "data" / site_id / "live" / str(target_date)
    zone_paths = sorted(live_dir.glob("splash_zones_captured_*.json"))
    if zone_paths:
        capture_date = max(date.fromisoformat(p.stem.removeprefix("splash_zones_captured_")) for p in zone_paths)
        zone_path = live_dir / f"splash_zones_captured_{capture_date}.json"
        altitudes = json.loads(zone_path.read_text())["altitudes"]
    else:
        altitudes = config.altitudes_for_site(site_id)
    return min(altitudes, key=lambda a: abs(a - apogee_agl_ft))


def compare_to_pipeline(site_id: str, target_date: date, real_x_ft: float, real_y_ft: float, real_dist_ft: float, altitude_bucket: int, hour_buckets: tuple[int, ...] = (11, 13)) -> dict:
    """Distances (both absolute ft and as a % of the real drift distance --
    500ft reads very differently at a 3,500ft actual drift than at a 500ft
    one) from the real GPS landing point to: each model's own latest-available
    forecast (what would have actually been available before/during the
    flight -- normally a real T-0 capture, but see forecast_capture_date_used
    below), the HRRR-analysis "actual" proxy (retrospective-only -- it needs a
    day for HRRR's own archive to finish publishing, so it was never a
    real-time predictor), and whether the real point falls inside the
    published core hull (all models/both rates, the default combined view) at
    the closest altitude bucket.

    forecast_capture_date_used is normally target_date itself (the cron pulls
    a fresh T-0 capture every launch morning) -- but the automated daily pull
    can silently stop running days before a launch (confirmed happening for
    tripoli_houston_south's 2026-07-25 flights: the last capture on record is
    T-4/2026-07-21, four days short), so this falls back to the latest
    capture actually on disk rather than hard-failing. Check this field
    before treating model_forecasts as a true T-0 comparison.

    within_published_core_hull's hull is built here from points_history.json's
    own un-hulled points (sz.hull_of()), not read off a pre-baked
    core_hull_px -- the published zone JSON stopped carrying precomputed
    hulls/points entirely as of 2026-08 (see splash_zones.py's
    build_viewer_data(), which publishes wind profiles instead; the viewer
    now runs the drift sim itself, client-side). Same point set, same hull
    function, so this gives an identical result to the old approach for the
    normal case where points_history's capture matches the zone JSON's own
    capture -- true by construction, both come from the same run()."""
    live_dir = config.SITE_DIR / "data" / site_id / "live" / str(target_date)
    hist_path = live_dir / "points_history.json"
    zone_paths = sorted(live_dir.glob("splash_zones_captured_*.json"))
    capture_date = max(date.fromisoformat(p.stem.removeprefix("splash_zones_captured_")) for p in zone_paths)
    hist = json.loads(hist_path.read_text())

    result = {"forecast_capture_date_used": str(capture_date), "model_forecasts": {}, "hrrr_analysis_actual_proxy": {}, "within_published_core_hull": {}}
    for hb in hour_buckets:
        hull_pts = []
        for rate in config.DUAL_DEPLOY_RATES_FPS:  # both rates -- "the default combined view"
            key = f"{hb}_dual_{rate}_{altitude_bucket}"
            per_model = {
                pt["model"]: _delta(pt["x_ft"], pt["y_ft"], real_x_ft, real_y_ft, real_dist_ft)
                for pt in hist["points_by_key"].get(key, [])
                if pt["capture_date"] == str(capture_date)
            }
            if per_model:
                result["model_forecasts"][key] = per_model
            for pt in hist["points_by_key"].get(key, []):
                if pt["capture_date"] == str(capture_date):
                    hull_pts.append((pt["x_ft"], pt["y_ft"]))
            actual_pt = hist["actuals"].get(key)
            if actual_pt:
                result["hrrr_analysis_actual_proxy"][key] = _delta(actual_pt["x_ft"], actual_pt["y_ft"], real_x_ft, real_y_ft, real_dist_ft)
        if hull_pts:
            result["within_published_core_hull"][str(hb)] = point_in_polygon(real_x_ft, real_y_ft, sz.hull_of(hull_pts))
    return result


def write_summary(out_path: str, summary: dict) -> None:
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    with open(out_path, "w") as f:
        json.dump(summary, f, indent=2)


def analyze(site_id: str, target_date: date, samples: list[FlightSample], ground_agl_baseline: float, wind_hour_a: int | None = None, wind_hour_b: int | None = None, altitude_bucket: int | None = None, extras: dict | None = None) -> dict:
    """Full pipeline: segment the flight, derive real rates, blend the real
    wind profile to the real launch time, re-simulate, and compare against
    everything already published for this site/date. `samples` must already
    be filtered to the actual flight window (see the tracker-specific loader
    for how -- this function doesn't know how to find "launch" in a longer
    log on its own)."""
    site = config.SITES[site_id]
    site_elev_ft = config.elev_ft_for_site(site_id)
    pad_lat, pad_lon = site["lat"], site["lon"]

    apogee_idx = find_apogee_index(samples)
    apogee = samples[apogee_idx]
    liftoff = samples[find_liftoff_index(samples, ground_agl_baseline, apogee_idx)]
    main_deploy_idx = find_main_deploy_index(samples, apogee_idx)
    main_deploy_method = "trailing_rate_drop"
    if main_deploy_idx is None:
        main_deploy_idx = find_main_deploy_index_peak(samples, apogee_idx)
        main_deploy_method = "peak_rate_drop_fallback"
    if main_deploy_idx is None:
        raise ValueError("couldn't find a main-deploy changepoint -- inspect the flight data manually")
    main_deploy = samples[main_deploy_idx]
    last = samples[-1]

    # Real launch-rail GPS position -- separate from the pad's *configured*
    # lat/lon in config.SITES, which is a surveyed/estimated point, not
    # necessarily exactly where this specific rail sat. Every model point
    # and the splash zone itself are still anchored to the configured pad,
    # not this -- shown only so a real offset between the two is visible,
    # not auto-corrected anywhere.
    liftoff_x_ft, liftoff_y_ft = latlon_to_ft(liftoff.lat, liftoff.lon, pad_lat, pad_lon)
    liftoff_dist_ft = math.hypot(liftoff_x_ft, liftoff_y_ft)

    apogee_x_ft, apogee_y_ft = latlon_to_ft(apogee.lat, apogee.lon, pad_lat, pad_lon)
    apogee_dist_ft = math.hypot(apogee_x_ft, apogee_y_ft)
    boost_angle_deg = boost_angle_from_vertical(apogee_dist_ft, apogee.agl_ft)

    # Real wind profile, blended between the two bracketing HRRR-analysis
    # hours to the real launch time.
    profiles, wind_source = hrrr_actual_profiles(site_id, target_date)
    if wind_hour_a is None or wind_hour_b is None:
        wind_hour_a, wind_hour_b, weight_b = hrrr_bracket(profiles, apogee.t)
    else:
        span = (wind_hour_b - wind_hour_a) * 3600 or 1
        weight_b = max(0.0, min(1.0, (apogee.t - datetime.combine(apogee.t.date(), sz.dtime(wind_hour_a, 0))).total_seconds() / span))
    blended_profile = blend_wind_profiles(profiles[wind_hour_a], profiles[wind_hour_b], weight_b)

    # Past any post-apogee coast (find_sim_start()): the sim starts there,
    # and the drogue rate is measured from there (the coast is still
    # speeding up from 0 fps vertical and would read the drogue slow).
    start_idx, coast = find_sim_start(samples, apogee_idx, main_deploy_idx, blended_profile, pad_lat, pad_lon,
                                      (liftoff_x_ft, liftoff_y_ft), (apogee_x_ft, apogee_y_ft))
    start = samples[start_idx]
    start_x_ft, start_y_ft = latlon_to_ft(start.lat, start.lon, pad_lat, pad_lon)
    after_coast = start_idx != apogee_idx

    drogue_segment = samples[start_idx:main_deploy_idx + 1]
    drogue_rate, dg_lo, dg_hi = implied_ground_rate(drogue_segment, site_elev_ft)
    main_rate, mg_lo, mg_hi = implied_ground_rate(samples[main_deploy_idx:], site_elev_ft)
    density_scaling_check = check_density_scaling(drogue_segment, main_deploy.agl_ft, site_elev_ft)

    land_lat, land_lon, extrap_s = extrapolate_touchdown(last, ground_agl_baseline, main_rate)
    real_x_ft, real_y_ft = latlon_to_ft(land_lat, land_lon, pad_lat, pad_lon)
    real_dist_ft = math.hypot(real_x_ft, real_y_ft)

    # How far the wind actually carried the rocket during descent alone
    # (real apogee -> real landing) -- the thing boost_adjusted_delta below
    # is actually scored against. Not real_dist_ft (pad -> real landing):
    # that's inflated by real boost-phase/weathercocking drift, which this
    # sim never touches -- apogee's horizontal position here is measured
    # GPS, not predicted, so pad-to-landing would size a pure descent-model
    # error against a distance the model was never trying to explain.
    # From the sim's start (apogee, or the end of a post-apogee coast).
    descent_drift_dist_ft = math.hypot(real_x_ft - start_x_ft, real_y_ft - start_y_ft)

    phases = [(drogue_rate, start.agl_ft, main_deploy.agl_ft), (main_rate, main_deploy.agl_ft, 0)]
    # The descent starts with the real horizontal velocity GPS measured at
    # apogee (a vector, east/north), which drag bleeds off toward the wind
    # over the stopping distance -- not from rest.
    apogee_vx, apogee_vy, apogee_vel_n = gps_horizontal_velocity(samples, apogee_idx, require_both_sides=True)
    apogee_vel_src = f"GPS position slope over +/-2 s ({apogee_vel_n} fixes); the re-simulation starts with it"
    if not (apogee_vx or apogee_vy):
        fwd = gps_velocity_after_blackout(samples, apogee_idx)
        if fwd:
            apogee_vx, apogee_vy, apogee_vel_n = fwd
            apogee_vel_src = (f"GPS position slope over the {apogee_vel_n} fixes from apogee to +4 s (GPS came back from a boost "
                              f"blackout at apogee, so none before it); the re-simulation starts with it")
    apogee_vel_ok = bool(apogee_vx or apogee_vy)
    # After a coast the rocket has shed its boost velocity: start moving with the wind.
    sim_vel = sz.interp_uv(blended_profile, start.agl_ft) if after_coast else (apogee_vx, apogee_vy)
    sim_x, sim_y = sz.simulate(blended_profile, start.agl_ft, phases, site_elev_ft,
                               start_vel_ftps=sim_vel, lat_deg=config.SITES[site_id]["lat"])
    descent_only_delta = _delta(sim_x, sim_y, real_x_ft, real_y_ft, real_dist_ft)

    total_x, total_y = start_x_ft + sim_x, start_y_ft + sim_y
    if extras is not None:  # the same sim as a path, for the standard flight KML
        extras.update(sim_path=descent_sim_path(blended_profile, start.agl_ft, phases, site_elev_ft, config.SITES[site_id]["lat"],
                                                (start_x_ft, start_y_ft), start_vel=sim_vel),
                      sim_apogee_t=start.t,
                      sim_start=(f"end of the post-apogee coast, {start.agl_ft:,.0f} ft, {coast['seconds_after_apogee']:.0f} s after apogee (GPS)"
                                 if after_coast else "measured apogee (GPS)"),
                      sim_wind=f"HRRR analysis {wind_hour_a:02d}:00/{wind_hour_b:02d}:00 at {apogee.t.strftime('%H:%M')}")
    # total_x/total_y - real_x_ft/real_y_ft reduces to sim_x/sim_y -
    # (real_x_ft - apogee_x_ft)/(real_y_ft - apogee_y_ft) -- i.e. purely
    # predicted-vs-actual descent drift, apogee cancels out of it exactly --
    # so descent_drift_dist_ft (not real_dist_ft) is the right denominator:
    # this error has nothing to do with boost-phase drift to begin with.
    boost_adjusted_delta = _delta(total_x, total_y, real_x_ft, real_y_ft, descent_drift_dist_ft, pct_key="pct_of_descent_drift")

    if altitude_bucket is None:
        altitude_bucket = nearest_altitude_bucket(site_id, target_date, apogee.agl_ft)
    comparison = compare_to_pipeline(site_id, target_date, real_x_ft, real_y_ft, real_dist_ft, altitude_bucket, (wind_hour_a, wind_hour_b))
    # Whichever bracketing hour the real launch was closer to -- lets a
    # client pick one "delta from actual" figure to show by default (deploy
    # is always "dual" here; this module only handles two-rate flights so far)
    # instead of needing to know both hour_a/hour_b exist.
    closest_hour = wind_hour_a if weight_b < 0.5 else wind_hour_b

    return {
        "site_id": site_id,
        "target_date": str(target_date),
        "deploy": "dual",
        "closest_hour": closest_hour,
        "launch": {
            "time_local": liftoff.t.strftime("%H:%M:%S.%f")[:-3],
            "offset_from_pad_ft": {"x": round(liftoff_x_ft, 1), "y": round(liftoff_y_ft, 1), "dist": round(liftoff_dist_ft, 1)},
        },
        "apogee": {
            "time_local": apogee.t.strftime("%H:%M:%S.%f")[:-3],
            "altitude_agl_ft": round(apogee.agl_ft, 1),
            "horizontal_velocity_ftps": {
                "east": round(apogee_vx, 1), "north": round(apogee_vy, 1), "speed": round(math.hypot(apogee_vx, apogee_vy), 1),
                "heading_deg": round(math.degrees(math.atan2(apogee_vx, apogee_vy)) % 360, 1) if apogee_vel_ok else None,
                "source": (apogee_vel_src if apogee_vel_ok
                           else "no GPS fixes on both sides of apogee (likely lost lock under boost): unknown, re-simulation starts from rest"),
            },
            "offset_from_pad_ft": {"x": round(apogee_x_ft, 1), "y": round(apogee_y_ft, 1), "dist": round(apogee_dist_ft, 1)},
            "boost_angle_from_vertical_deg": round(boost_angle_deg, 2),
            "configured_boost_angle_deg": config.BOOST_ANGLE_OFF_VERTICAL_DEG,
            # Distinguishes this from analyze_no_gps()'s apogee position,
            # which is *inferred* (from the real landing point + an assumed-
            # accurate wind sim), not measured -- see that function's own
            # docstring. Real per-sample GPS here, same as the rest of this
            # flight's track.
            "position_source": "gps_measured",
        },
        "main_deploy": {"time_local": main_deploy.t.strftime("%H:%M:%S.%f")[:-3], "altitude_agl_ft": round(main_deploy.agl_ft, 1),
                        **({"detection": main_deploy_method} if main_deploy_method != "trailing_rate_drop" else {})},
        "descent_rates_ground_equivalent_fps": {
            "drogue": {"mean": round(drogue_rate, 1), "range": [round(dg_lo, 1), round(dg_hi, 1)]},
            "main": {"mean": round(main_rate, 1), "range": [round(mg_lo, 1), round(mg_hi, 1)]},
            "configured_dual_deploy_fps": config.DUAL_DEPLOY_RATES_FPS,
        },
        # Sanity check on air_density_ratio()/descent_rate_at()'s scaling
        # itself (see check_density_scaling()'s own docstring) -- None if
        # the drogue phase was too short to split into two clean windows.
        "density_scaling_check": density_scaling_check,
        "landing": {
            "lat": round(land_lat, 6), "lon": round(land_lon, 6),
            "offset_from_pad_ft": {"x": round(real_x_ft, 1), "y": round(real_y_ft, 1), "dist": round(real_dist_ft, 1)},
            "note": f"extrapolated {extrap_s:.1f}s past the last real GPS fix ({last.agl_ft:.0f}ft on the tracker's own AGL scale, "
                    f"vs a measured ~{ground_agl_baseline:.0f}ft ground-level baseline on that same scale) using its own heading/horizontal speed",
        },
        # This flight's own predicted landing: real measured boost-phase
        # drift (apogee's own GPS offset from the pad) plus simulated
        # wind-only descent drift (real apogee + real derived rates + the
        # blended real wind profile above) -- i.e. what this specific
        # flight's own numbers predict, not a generic fast/slow preset. In
        # the same pad-relative ft coordinates as `landing` above, so a
        # client can plot both on the same map.
        "predicted_landing_offset_from_pad_ft": {"x": round(float(total_x), 1), "y": round(float(total_y), 1)},
        # Where the sim starts (the app measures the sim landing from there): every
        # path so far starts it at apogee, measured or estimated; the ascent is not simulated.
        "sim": {"start": "after_coast" if after_coast else "apogee", "ascent_simulated": False,
                **({"start_point": {"time_local": start.t.strftime("%H:%M:%S"), "altitude_agl_ft": round(start.agl_ft, 1),
                                    "offset_from_pad_ft": {"x": round(start_x_ft, 1), "y": round(start_y_ft, 1)}}} if after_coast else {}),
                **({"coast": coast} if coast else {})},
        "delta_from_predictions": {
            # self_simulated_boost_adjusted scores pct_of_descent_drift, not
            # pct_of_actual_drift like everything else here -- its error is
            # purely descent-model (real measured apogee + sim vs. real
            # landing; apogee's real GPS offset from the pad cancels out of
            # that error exactly, see boost_adjusted_delta's own comment
            # above), so it's sized against how far the wind actually
            # carried the rocket from apogee to landing, not pad to landing
            # (which real boost-phase/weathercocking drift dominates, and
            # this sim never touches -- apogee here is measured, not
            # predicted). self_simulated_descent_only keeps the pad-relative
            # framing: its own error already conflates an assumed-zero boost
            # drift with descent-model error, so total actual drift remains
            # the fair comparison for it.
            "self_simulated_descent_only": descent_only_delta,
            "self_simulated_boost_adjusted": boost_adjusted_delta,
            "altitude_bucket_used_ft": altitude_bucket,
            **comparison,
        },
    }


def analyze_no_gps(site_id: str, target_date: date, samples: list[FlightSample],
                    rail_lat: float, rail_lon: float, landing_lat: float, landing_lon: float,
                    wind_hour_a: int | None = None, wind_hour_b: int | None = None, altitude_bucket: int | None = None,
                    landing_note: str = "Hand-recorded GPS pin at the recovery site (this altimeter has no onboard GPS) -- not extrapolated from a track.",
                   extras: dict | None = None) -> dict:
    """Same reusable core as analyze() -- segmentation, ground-referenced
    descent-rate derivation, wind-time blending, re-simulation, scoring --
    for altimeters with no GPS at all (e.g. a BlueRaven; see
    load_blueraven_lr_csv()). `samples` carry real barometric altitude/time
    only -- lat/lon are unused placeholders, since find_apogee_index()/
    find_liftoff_index()/find_main_deploy_index()/implied_ground_rate()/
    check_density_scaling() only ever touch .t/.agl_ft. Real launch-rail and
    landing positions are usually hand-recorded GPS pins passed in directly
    (a phone/handheld reading at the pad and at the recovery site), since
    there's normally no track to derive them from -- but not always: see
    load_fluctus_fbb(), where rail_lat/rail_lon/landing_lat/landing_lon are
    instead the tracker's own real fixes from confirmed-clean moments (that
    altimeter has GPS, just not a trustworthy one at apogee specifically).
    `landing_note` defaults to the hand-pin phrasing but should be overridden
    for a case like that one, where it'd otherwise misdescribe real device
    GPS as a hand-recorded pin.

    Without a real apogee GPS fix, boost-phase drift can't be *measured* --
    it's *estimated* here, by assuming the wind-only descent simulation
    (real apogee altitude + real derived rates + the real wind profile for
    the actual flight time) is accurate, and backing the difference out of
    the real recorded landing point. This holds regardless of where apogee
    actually was, because the wind model varies only with altitude, not
    horizontal position -- descent drift is ~translation-invariant. That
    estimate is clearly flagged (apogee.position_source) and drives both the
    map's apogee marker AND predicted_landing_offset_from_pad_ft (estimated
    apogee + the same descent sim) -- which means, by construction,
    predicted_landing_offset_from_pad_ft always lands exactly on the real
    recorded landing point. That's intentional: it's a self-consistency
    check on the reconstructed picture (rail -> estimated apogee -> real
    wind descent -> landing), not an independent prediction, so there's no
    self_simulated_* accuracy figure in delta_from_predictions for this kind
    of flight -- publishing one here would just be circular, not a real
    accuracy check. The T-0 model-forecast comparisons (compare_to_pipeline())
    remain fully independent and are the only real scoring available."""
    site = config.SITES[site_id]
    site_elev_ft = config.elev_ft_for_site(site_id)
    pad_lat, pad_lon = site["lat"], site["lon"]

    apogee_idx = find_apogee_index(samples)
    apogee = samples[apogee_idx]
    liftoff = samples[find_liftoff_index(samples, 0.0, apogee_idx)]
    main_deploy_idx = find_main_deploy_index(samples, apogee_idx)
    if main_deploy_idx is None:
        raise ValueError("couldn't find a main-deploy changepoint -- inspect the flight data manually")
    main_deploy = samples[main_deploy_idx]

    # Real hand-recorded GPS, both relative to the *configured* site pad --
    # same convention analyze() uses for launch/landing, so this stays
    # comparable against every published model point/hull (all anchored to
    # that same configured pad, not wherever this specific rail really was).
    rail_x_ft, rail_y_ft = latlon_to_ft(rail_lat, rail_lon, pad_lat, pad_lon)
    rail_dist_ft = math.hypot(rail_x_ft, rail_y_ft)
    real_x_ft, real_y_ft = latlon_to_ft(landing_lat, landing_lon, pad_lat, pad_lon)
    real_dist_ft = math.hypot(real_x_ft, real_y_ft)

    drogue_segment = samples[apogee_idx:main_deploy_idx + 1]
    drogue_rate, dg_lo, dg_hi = implied_ground_rate(drogue_segment, site_elev_ft)
    main_rate, mg_lo, mg_hi = implied_ground_rate(samples[main_deploy_idx:], site_elev_ft)
    density_scaling_check = check_density_scaling(drogue_segment, main_deploy.agl_ft, site_elev_ft)

    # Real wind profile, blended between the two bracketing HRRR-analysis
    # hours to the real apogee time -- same as analyze().
    profiles, wind_source = hrrr_actual_profiles(site_id, target_date)
    if wind_hour_a is None or wind_hour_b is None:
        wind_hour_a, wind_hour_b, weight_b = hrrr_bracket(profiles, apogee.t)
    else:
        span = (wind_hour_b - wind_hour_a) * 3600 or 1
        weight_b = max(0.0, min(1.0, (apogee.t - datetime.combine(apogee.t.date(), sz.dtime(wind_hour_a, 0))).total_seconds() / span))
    blended_profile = blend_wind_profiles(profiles[wind_hour_a], profiles[wind_hour_b], weight_b)

    phases = [(drogue_rate, apogee.agl_ft, main_deploy.agl_ft), (main_rate, main_deploy.agl_ft, 0)]
    sim_x, sim_y = sz.simulate(blended_profile, apogee.agl_ft, phases, site_elev_ft, lat_deg=config.SITES[site_id]["lat"])

    # Estimated apogee position, relative to the configured pad -- built from
    # the real rail GPS, the real BlueRaven data through apogee (real apogee
    # altitude + real derived descent rates, which is everything sim_x/sim_y
    # depends on), and the real recorded landing point. Solving
    # rail_offset + boost_drift + sim = real_landing for boost_drift and
    # adding it back to rail_offset is algebraically identical to just
    # real_landing - sim (rail_offset cancels out of that sum) -- so this
    # already incorporates the rail GPS correctly without needing to
    # reference it explicitly here.
    est_x, est_y = float(real_x_ft - sim_x), float(real_y_ft - sim_y)
    est_dist_ft = math.hypot(est_x, est_y)
    estimated_boost_angle_deg = math.degrees(math.atan2(est_dist_ft, apogee.agl_ft))

    # Predicted landing = estimated apogee + the same wind-only descent sim
    # used to derive that estimate -- by construction this lands exactly on
    # the real landing point (est_x/est_y was solved specifically to make it
    # do so), so it's a self-consistency check on the reconstructed picture
    # (rail -> estimated apogee -> real wind descent -> landing), not an
    # independent accuracy score. See delta_from_predictions below -- there's
    # deliberately no self_simulated_* accuracy figure for this reason; the
    # T-0 model-forecast comparisons remain the only real scoring here.
    pred_x, pred_y = float(est_x + sim_x), float(est_y + sim_y)
    if extras is not None:  # the same sim as a path, for the standard flight KML
        extras.update(sim_path=descent_sim_path(blended_profile, apogee.agl_ft, phases, site_elev_ft, config.SITES[site_id]["lat"], (est_x, est_y)),
                      sim_apogee_t=apogee.t, sim_start="estimated apogee, solved so the sim lands on the landing pin",
                      sim_wind=f"HRRR analysis {wind_hour_a:02d}:00/{wind_hour_b:02d}:00 at {apogee.t.strftime('%H:%M')}")

    if altitude_bucket is None:
        altitude_bucket = nearest_altitude_bucket(site_id, target_date, apogee.agl_ft)
    comparison = compare_to_pipeline(site_id, target_date, real_x_ft, real_y_ft, real_dist_ft, altitude_bucket, (wind_hour_a, wind_hour_b))
    closest_hour = wind_hour_a if weight_b < 0.5 else wind_hour_b

    return {
        "site_id": site_id,
        "target_date": str(target_date),
        "deploy": "dual",
        "closest_hour": closest_hour,
        "launch": {
            "time_local": liftoff.t.strftime("%H:%M:%S.%f")[:-3],
            "offset_from_pad_ft": {"x": round(rail_x_ft, 1), "y": round(rail_y_ft, 1), "dist": round(rail_dist_ft, 1)},
        },
        "apogee": {
            "time_local": apogee.t.strftime("%H:%M:%S.%f")[:-3],
            "altitude_agl_ft": round(apogee.agl_ft, 1),
            "offset_from_pad_ft": {"x": round(est_x, 1), "y": round(est_y, 1), "dist": round(est_dist_ft, 1)},
            "boost_angle_from_vertical_deg": round(estimated_boost_angle_deg, 2),
            "configured_boost_angle_deg": config.BOOST_ANGLE_OFF_VERTICAL_DEG,
            "position_source": "estimated_from_landing_and_wind_model",
            "position_estimation_note": (
                "No GPS on this altimeter -- this position is *inferred*, not measured: it "
                "assumes the descent-only wind simulation (real apogee altitude + real derived "
                "descent rates + the real wind profile for this flight's actual time of day) is "
                "accurate, then backs the boost-phase offset out of the difference between that "
                "simulation and the real recorded landing point. predicted_landing_offset_from_pad_ft "
                "is this same estimated apogee plus that same descent sim, so it lands exactly on the "
                "real landing point by construction -- a self-consistency check on the reconstructed "
                "flight, not an independent prediction (see delta_from_predictions, which has no "
                "self-simulated accuracy figure for this flight for the same reason)."
            ),
        },
        "main_deploy": {"time_local": main_deploy.t.strftime("%H:%M:%S.%f")[:-3], "altitude_agl_ft": round(main_deploy.agl_ft, 1)},
        "descent_rates_ground_equivalent_fps": {
            "drogue": {"mean": round(drogue_rate, 1), "range": [round(dg_lo, 1), round(dg_hi, 1)]},
            "main": {"mean": round(main_rate, 1), "range": [round(mg_lo, 1), round(mg_hi, 1)]},
            "configured_dual_deploy_fps": config.DUAL_DEPLOY_RATES_FPS,
        },
        "density_scaling_check": density_scaling_check,
        "landing": {
            "lat": round(landing_lat, 6), "lon": round(landing_lon, 6),
            "offset_from_pad_ft": {"x": round(real_x_ft, 1), "y": round(real_y_ft, 1), "dist": round(real_dist_ft, 1)},
            "note": landing_note,
        },
        # Estimated apogee + descent sim -- lands exactly on the real
        # landing point by construction. See the docstring above.
        "predicted_landing_offset_from_pad_ft": {"x": round(pred_x, 1), "y": round(pred_y, 1)},
        # Where the sim starts (the app measures the sim landing from there): every
        # path so far starts it at apogee, measured or estimated; the ascent is not simulated.
        "sim": {"start": "apogee", "ascent_simulated": False},
        "delta_from_predictions": {
            "altitude_bucket_used_ft": altitude_bucket,
            **comparison,
        },
    }


def analyze_manual(site_id: str, target_date: date, apogee_agl_ft: float, launch_time_local: str,
                    landing_lat: float, landing_lon: float,
                    rail_lat: float | None = None, rail_lon: float | None = None,
                    deploy: str | None = None, rate_fps=None, main_deploy_altitude_ft: float | None = None,
                    reused_from: str | None = None, altitude_bucket: int | None = None) -> dict:
    """Minimal real-flight record for when only headline facts are known by
    hand -- apogee altitude, launch time, landing GPS, optionally a rail GPS
    pin -- with no barometric/GPS track at all (unlike analyze()/
    analyze_no_gps(), both of which need a real altitude-vs-time series even
    when there's no onboard GPS). Requested directly for exactly this case:
    known headline numbers today, a fuller tracker log ("GPS data...later")
    possibly to follow -- re-running against a real tracker format later
    overwrites this same file with a complete record.

    `deploy`/`rate_fps`/`main_deploy_altitude_ft` are OPTIONAL, hand-supplied
    descent info (`rate_fps` a single float for deploy="single", an
    (drogue, main) tuple for "dual") -- when given, AND a real HRRR-analysis
    actual pull exists for this site/date (pull_historical.py
    --actual-only), this unlocks the same estimated-apogee-position/
    self-consistent-predicted-landing construction analyze_no_gps() uses:
    real apogee altitude + the given rate(s) + the real wind profile blended
    to launch_time_local, backed out against the real landing point. Without
    them (or without real wind data yet), apogee position stays unknown and
    predicted_landing_offset_from_pad_ft is omitted entirely -- see
    app.js's realFlightBoxHTML(), which renders whichever fields this
    produces, not a fixed shape.

    `reused_from` (e.g. "apache_pass 2026-07-04") labels rate_fps/
    main_deploy_altitude_ft as coming from a PREVIOUS flight of the same
    rocket, not derived from this flight's own track -- requested directly
    ("it's the same rocket, so descent is the same") for a flier known to
    reuse one airframe across sites. Recorded in the summary so this is
    never mistaken for a real per-flight derived rate later."""
    site = config.SITES[site_id]
    site_elev_ft = config.elev_ft_for_site(site_id)
    pad_lat, pad_lon = site["lat"], site["lon"]

    real_x_ft, real_y_ft = latlon_to_ft(landing_lat, landing_lon, pad_lat, pad_lon)
    real_dist_ft = math.hypot(real_x_ft, real_y_ft)

    time_fmt = "%H:%M:%S" if launch_time_local.count(":") == 2 else "%H:%M"
    launch_t = datetime.strptime(launch_time_local, time_fmt)

    launch = {"time_local": launch_time_local}
    if rail_lat is not None and rail_lon is not None:
        rail_x_ft, rail_y_ft = latlon_to_ft(rail_lat, rail_lon, pad_lat, pad_lon)
        launch["offset_from_pad_ft"] = {"x": round(rail_x_ft, 1), "y": round(rail_y_ft, 1), "dist": round(math.hypot(rail_x_ft, rail_y_ft), 1)}

    apogee_entry = {"altitude_agl_ft": round(apogee_agl_ft, 1), "position_source": "not_recorded"}
    predicted_landing = None
    rate_source_note = f'a descent rate reused from a previous flight of the same rocket ({reused_from})' if reused_from else 'a hand-reported descent rate for this flight'
    try:
        profiles, _ = hrrr_actual_profiles(site_id, target_date) if deploy and rate_fps is not None else ({}, None)
    except SystemExit:
        profiles = {}
    hour_a, hour_b, weight_b = hrrr_bracket(profiles, launch_t) if profiles else (launch_t.hour, launch_t.hour + 1, 0.0)
    if profiles:
        profile_a, profile_b = profiles[hour_a], profiles[hour_b]
        if len(profile_a) >= 2 and len(profile_b) >= 2:
            blended_profile = blend_wind_profiles(profile_a, profile_b, weight_b)
            if deploy == "single":
                phases = [(rate_fps, apogee_agl_ft, 0)]
            else:
                drogue, main = rate_fps
                phases = [(drogue, apogee_agl_ft, main_deploy_altitude_ft), (main, main_deploy_altitude_ft, 0)]
            sim_x, sim_y = sz.simulate(blended_profile, apogee_agl_ft, phases, site_elev_ft, lat_deg=config.SITES[site_id]["lat"])
            est_x, est_y = float(real_x_ft - sim_x), float(real_y_ft - sim_y)
            est_dist_ft = math.hypot(est_x, est_y)
            apogee_entry.update({
                "offset_from_pad_ft": {"x": round(est_x, 1), "y": round(est_y, 1), "dist": round(est_dist_ft, 1)},
                "boost_angle_from_vertical_deg": round(math.degrees(math.atan2(est_dist_ft, apogee_agl_ft)), 2),
                "configured_boost_angle_deg": config.BOOST_ANGLE_OFF_VERTICAL_DEG,
                "position_source": "estimated_from_landing_and_wind_model",
                "position_estimation_note": (
                    f"No GPS/track for this specific flight -- apogee position is *inferred*, not "
                    f"measured: assumes the descent-only wind simulation (real apogee altitude + "
                    f"{rate_source_note} + the real wind profile for this flight's actual time of day) "
                    f"is accurate, then backs the boost-phase offset out of the difference between that "
                    f"simulation and the real recorded landing point. predicted_landing_offset_from_pad_ft "
                    f"is this same estimated apogee plus that same descent sim, so it lands exactly on "
                    f"the real landing point by construction -- a self-consistency check, not an "
                    f"independent prediction (see delta_from_predictions, which has no self-simulated "
                    f"accuracy figure for this reason)."
                ),
            })
            predicted_landing = {"x": round(float(est_x + sim_x), 1), "y": round(float(est_y + sim_y), 1)}

    if altitude_bucket is None:
        altitude_bucket = nearest_altitude_bucket(site_id, target_date, apogee_agl_ft)
    comparison = compare_to_pipeline(site_id, target_date, real_x_ft, real_y_ft, real_dist_ft, altitude_bucket)

    completeness_bits = ["apogee altitude", "launch time", "landing GPS"]
    if rail_lat is not None:
        completeness_bits.append("rail GPS")
    if deploy and rate_fps is not None:
        completeness_bits.append(f"deploy config ({rate_source_note})")
    summary = {
        "site_id": site_id,
        "target_date": str(target_date),
        # Same convention analyze()/analyze_no_gps() use -- app.js's marker
        # click handler reads this unconditionally (snaps the time slider to
        # it) regardless of which analyze_*() produced the record.
        "closest_hour": hour_a if weight_b < 0.5 else hour_b,
        "data_completeness": (
            f"partial -- hand-entered facts only ({', '.join(completeness_bits)}), no barometric/GPS "
            f"track. Re-running against a real tracker log (see this module's own docstring for "
            f"supported formats) will overwrite this same file with a complete record."
        ),
        "launch": launch,
        "apogee": apogee_entry,
        "landing": {
            "lat": round(landing_lat, 6), "lon": round(landing_lon, 6),
            "offset_from_pad_ft": {"x": round(real_x_ft, 1), "y": round(real_y_ft, 1), "dist": round(real_dist_ft, 1)},
        },
        "delta_from_predictions": {"altitude_bucket_used_ft": altitude_bucket, **comparison},
    }
    if deploy:
        summary["deploy"] = deploy
    if deploy and rate_fps is not None:
        if deploy == "single":
            summary["descent_rates_ground_equivalent_fps"] = {"main": {"mean": rate_fps}, "note": rate_source_note}
        else:
            drogue, main = rate_fps
            summary["descent_rates_ground_equivalent_fps"] = {"drogue": {"mean": drogue}, "main": {"mean": main}, "note": rate_source_note}
        if main_deploy_altitude_ft is not None and deploy == "dual":
            summary["main_deploy"] = {"altitude_agl_ft": round(main_deploy_altitude_ft, 1), "note": rate_source_note}
    if predicted_landing:
        summary["predicted_landing_offset_from_pad_ft"] = predicted_landing
    return summary


# --- Tracker-specific loaders (expect more of these / replacements later) ---

def descent_sim_path(profile, apogee_agl_ft, phases, site_elev_ft, lat_deg, start_xy, step_ft=100.0, start_vel=(0.0, 0.0)):
    """The descent sim (sz.simulate(), same phases) traced as a path: one
    point every step_ft and at each phase boundary, as (seconds after
    apogee, AGL ft, x ft east, y ft north of the pad). Each point is a full
    sim from apogee down to that altitude, so the last one is exactly the
    predicted landing. Time comes from the density-scaled phase rates."""
    levels = sorted({apogee_agl_ft, 0.0, *(p[2] for p in phases),
                     *[h for h in (k * step_ft for k in range(int(apogee_agl_ft // step_ft) + 1)) if 0 < h < apogee_agl_ft]},
                    reverse=True)

    def rate_at(h):
        for r, top, bot, *_ in phases:
            if bot <= h <= top:
                return r
        return phases[-1][0]

    out, t = [], 0.0
    for k, h in enumerate(levels):
        if k:
            z = levels[k - 1]
            while z > h + 1e-9:  # dt = dz / rate, 5 ft steps
                d = min(5.0, z - h)
                t += d / sz.descent_rate_at(z - d / 2, rate_at(z - d / 2), site_elev_ft)
                z -= d
        clipped = [(r, top, max(bot, h)) for r, top, bot, *_ in phases if top > h]
        x, y = (sz.simulate(profile, apogee_agl_ft, clipped, site_elev_ft, start_vel_ftps=start_vel, lat_deg=lat_deg)
                if clipped else (0.0, 0.0))
        out.append((round(t, 2), h, start_xy[0] + float(x), start_xy[1] + float(y)))
    return out


def analyze_partial_gps(site_id: str, target_date: date, samples: list[FlightSample],
                         rail_lat: float, rail_lon: float, landing_lat: float, landing_lon: float,
                         anchor_t: datetime, anchor_agl_ft: float, anchor_lat: float, anchor_lon: float,
                         wind_hour_a: int | None = None, wind_hour_b: int | None = None, altitude_bucket: int | None = None,
                         landing_note: str = "Real GPS fix.",
                         extras: dict | None = None) -> dict:
    """Same reusable core as analyze()/analyze_no_gps() -- for an altimeter with SOME real GPS
    during descent, just not at apogee itself (see load_fluctus_fbb(): this altimeter's
    ascent-phase GPS never gets a real 3D lock, and a real gap happens to bracket apogee/
    drogue-deploy too, but tracking resumes partway down the drogue descent).

    Unlike analyze_no_gps() (zero GPS anywhere, so apogee must be backsolved from the real
    *landing* point -- the only real position available, hundreds of seconds and possibly
    several more gaps away), this backsolves apogee from `anchor_*` instead: a real GPS fix
    taken partway down the drogue descent, above main-deploy altitude. Shorter, more locally-
    accurate extrapolation -- fewer altitude bands of wind-shear assumption to bridge -- and
    it means predicted_landing_offset_from_pad_ft is no longer tautological the way it is for
    analyze_no_gps(): apogee's position here is solved to match the anchor, not the landing
    point, so predicting forward from apogee all the way to the ground is a genuine, testable
    prediction rather than landing exactly on the real point by construction. That's why this
    DOES publish a self_simulated_boost_adjusted accuracy figure, same as the full-GPS analyze()
    path -- analyze_no_gps() deliberately doesn't, for the opposite reason.

    anchor_t/anchor_agl_ft must be above main-deploy altitude (still within the drogue phase) --
    the partial simulation below only ever applies the drogue rate."""
    site = config.SITES[site_id]
    site_elev_ft = config.elev_ft_for_site(site_id)
    pad_lat, pad_lon = site["lat"], site["lon"]

    apogee_idx = find_apogee_index(samples)
    apogee = samples[apogee_idx]
    liftoff = samples[find_liftoff_index(samples, 0.0, apogee_idx)]
    main_deploy_idx = find_main_deploy_index(samples, apogee_idx)
    if main_deploy_idx is None:
        raise ValueError("couldn't find a main-deploy changepoint -- inspect the flight data manually")
    main_deploy = samples[main_deploy_idx]
    if anchor_agl_ft <= main_deploy.agl_ft:
        raise ValueError(f"apogee_anchor ({anchor_agl_ft}ft) must be above main-deploy altitude ({main_deploy.agl_ft}ft) -- it's meant to sit in the drogue phase")

    rail_x_ft, rail_y_ft = latlon_to_ft(rail_lat, rail_lon, pad_lat, pad_lon)
    rail_dist_ft = math.hypot(rail_x_ft, rail_y_ft)
    real_x_ft, real_y_ft = latlon_to_ft(landing_lat, landing_lon, pad_lat, pad_lon)
    real_dist_ft = math.hypot(real_x_ft, real_y_ft)
    anchor_x_ft, anchor_y_ft = latlon_to_ft(anchor_lat, anchor_lon, pad_lat, pad_lon)

    drogue_segment = samples[apogee_idx:main_deploy_idx + 1]
    drogue_rate, dg_lo, dg_hi = implied_ground_rate(drogue_segment, site_elev_ft)
    main_rate, mg_lo, mg_hi = implied_ground_rate(samples[main_deploy_idx:], site_elev_ft)
    density_scaling_check = check_density_scaling(drogue_segment, main_deploy.agl_ft, site_elev_ft)

    # Real wind profile, blended between the two bracketing HRRR-analysis
    # hours to the real apogee time -- same as analyze()/analyze_no_gps().
    profiles, wind_source = hrrr_actual_profiles(site_id, target_date)
    if wind_hour_a is None or wind_hour_b is None:
        wind_hour_a, wind_hour_b, weight_b = hrrr_bracket(profiles, apogee.t)
    else:
        span = (wind_hour_b - wind_hour_a) * 3600 or 1
        weight_b = max(0.0, min(1.0, (apogee.t - datetime.combine(apogee.t.date(), sz.dtime(wind_hour_a, 0))).total_seconds() / span))
    blended_profile = blend_wind_profiles(profiles[wind_hour_a], profiles[wind_hour_b], weight_b)

    # Apogee position: backsolved from the anchor (partial sim, apogee down
    # to the anchor's altitude only, drogue rate) -- not from the landing
    # point. See docstring for why this is preferred when an anchor exists.
    anchor_sim_x, anchor_sim_y = sz.simulate(blended_profile, apogee.agl_ft, [(drogue_rate, apogee.agl_ft, anchor_agl_ft)], site_elev_ft, lat_deg=config.SITES[site_id]["lat"])
    est_x, est_y = float(anchor_x_ft - anchor_sim_x), float(anchor_y_ft - anchor_sim_y)
    est_dist_ft = math.hypot(est_x, est_y)
    estimated_boost_angle_deg = math.degrees(math.atan2(est_dist_ft, apogee.agl_ft))

    # Full descent sim (apogee all the way to the ground) from that SAME
    # estimated apogee -- a genuine prediction now, not solved to match
    # anything at the ground. Scored against the real landing point below.
    phases = [(drogue_rate, apogee.agl_ft, main_deploy.agl_ft), (main_rate, main_deploy.agl_ft, 0)]
    sim_x, sim_y = sz.simulate(blended_profile, apogee.agl_ft, phases, site_elev_ft, lat_deg=config.SITES[site_id]["lat"])
    pred_x, pred_y = float(est_x + sim_x), float(est_y + sim_y)
    if extras is not None:  # the same sim as a path, for the standard flight KML
        extras["sim_path"] = descent_sim_path(blended_profile, apogee.agl_ft, phases, site_elev_ft,
                                              config.SITES[site_id]["lat"], (est_x, est_y))
        extras["sim_apogee_t"] = apogee.t
        extras["sim_start"] = f"estimated apogee, back-solved from the first descent GPS fix ({anchor_t.strftime('%H:%M:%S')}, {anchor_agl_ft:,.0f} ft)"
        extras["sim_wind"] = f"HRRR analysis {wind_hour_a:02d}:00/{wind_hour_b:02d}:00 at {apogee.t.strftime('%H:%M')}"

    # Denominator for the accuracy delta below: how far the wind actually
    # carried the rocket from (estimated) apogee to the real landing --
    # same framing analyze()'s own descent_drift_dist_ft uses, just against
    # an estimated apogee instead of a measured one.
    descent_drift_dist_ft = math.hypot(real_x_ft - est_x, real_y_ft - est_y)
    boost_adjusted_delta = _delta(pred_x, pred_y, real_x_ft, real_y_ft, descent_drift_dist_ft, pct_key="pct_of_descent_drift")

    if altitude_bucket is None:
        altitude_bucket = nearest_altitude_bucket(site_id, target_date, apogee.agl_ft)
    comparison = compare_to_pipeline(site_id, target_date, real_x_ft, real_y_ft, real_dist_ft, altitude_bucket, (wind_hour_a, wind_hour_b))
    closest_hour = wind_hour_a if weight_b < 0.5 else wind_hour_b

    return {
        "site_id": site_id,
        "target_date": str(target_date),
        "deploy": "dual",
        "closest_hour": closest_hour,
        "launch": {
            "time_local": liftoff.t.strftime("%H:%M:%S.%f")[:-3],
            "offset_from_pad_ft": {"x": round(rail_x_ft, 1), "y": round(rail_y_ft, 1), "dist": round(rail_dist_ft, 1)},
        },
        "apogee": {
            "time_local": apogee.t.strftime("%H:%M:%S.%f")[:-3],
            "altitude_agl_ft": round(apogee.agl_ft, 1),
            "offset_from_pad_ft": {"x": round(est_x, 1), "y": round(est_y, 1), "dist": round(est_dist_ft, 1)},
            "boost_angle_from_vertical_deg": round(estimated_boost_angle_deg, 2),
            "configured_boost_angle_deg": config.BOOST_ANGLE_OFF_VERTICAL_DEG,
            "position_source": "estimated_from_descent_anchor_and_wind_model",
            "position_estimation_note": (
                "No usable GPS fix at apogee on this flight -- this position is *inferred*, not measured: it "
                f"assumes the descent-only wind simulation (real derived drogue rate + the real wind profile "
                f"for this flight's actual time of day) is accurate from apogee down to {anchor_agl_ft:.0f}ft AGL "
                f"({anchor_t.strftime('%H:%M:%S')}), then backs the boost-phase offset out of the difference "
                "between that simulation and a real GPS fix at that altitude -- not the real landing point, which "
                "is farther away (in both time and additional GPS gaps) and would need a longer, less locally-"
                "accurate extrapolation to bridge. Because apogee isn't solved to match the landing point here, "
                "predicted_landing_offset_from_pad_ft is a genuine independent prediction, scored below "
                "(self_simulated_boost_adjusted) -- unlike analyze_no_gps(), where it's a tautology by construction."
            ),
        },
        "main_deploy": {"time_local": main_deploy.t.strftime("%H:%M:%S.%f")[:-3], "altitude_agl_ft": round(main_deploy.agl_ft, 1)},
        "descent_rates_ground_equivalent_fps": {
            "drogue": {"mean": round(drogue_rate, 1), "range": [round(dg_lo, 1), round(dg_hi, 1)]},
            "main": {"mean": round(main_rate, 1), "range": [round(mg_lo, 1), round(mg_hi, 1)]},
            "configured_dual_deploy_fps": config.DUAL_DEPLOY_RATES_FPS,
        },
        "density_scaling_check": density_scaling_check,
        "landing": {
            "lat": round(landing_lat, 6), "lon": round(landing_lon, 6),
            "offset_from_pad_ft": {"x": round(real_x_ft, 1), "y": round(real_y_ft, 1), "dist": round(real_dist_ft, 1)},
            "note": landing_note,
        },
        "predicted_landing_offset_from_pad_ft": {"x": round(pred_x, 1), "y": round(pred_y, 1)},
        # Where the sim starts (the app measures the sim landing from there): every
        # path so far starts it at apogee, measured or estimated; the ascent is not simulated.
        "sim": {"start": "apogee", "ascent_simulated": False},
        "delta_from_predictions": {
            "self_simulated_boost_adjusted": boost_adjusted_delta,
            "altitude_bucket_used_ft": altitude_bucket,
            **comparison,
        },
    }


def load_aim_xtra_csv(path: str) -> tuple[list[FlightSample], float]:
    """An AIM XTRA altimeter's simplified 20Hz CSV export (clock/time/lat/lon/
    alt (m)/altitude AGL (ft)/vertical speed (ft/min)/speed (m/s)/g force/
    state) -- full GPS throughout, including touchdown itself (altitude AGL
    settles to ~0, even slightly negative, rather than needing
    extrapolate_touchdown() to project past the last fix the way the Deluxe
    tracker's format does). altitude AGL (ft) is already zeroed to the pad at
    power-up (same convention as the BlueRaven loader's barometer), so the
    ground-level baseline is just the flight's own first sample rather than a
    separately-specified averaging window. vertical speed (ft/min) is used
    directly as vertv_fps rather than deriving it from altitude deltas (both
    should closely agree, but the device's own reading avoids the last-sample
    noise deltas amplify); horzv_fps/heading_deg are left at 0.0 -- unlike the
    Deluxe tracker, extrapolate_touchdown() barely moves anything here since
    the last real fix already sits within a few feet of the ground baseline,
    so there's nothing meaningful left for them to project.

    The device's own "state" column (Pad/Boost/Coast/Decent) lags the real
    liftoff moment by a fraction of a second (still reads "Pad" a full second
    in, already climbing under several G by then) -- not used here for
    anything; find_liftoff_index()'s own altitude-threshold approach finds the
    approximate liftoff moment the same way it does for every other tracker
    format.

    Decimated to ~1 sample/sec, same reasoning as load_blueraven_lr_csv():
    find_main_deploy_index()'s windowing (6-sample trailing baseline,
    3-sample confirmation, +7-sample post-apogee skip) is tuned against
    roughly-1Hz data. Run against this format's native 20Hz undecimated,
    apogee's own near-zero-crossing vertical-velocity noise false-triggered a
    "main deploy" 8 seconds after apogee (at 2127ft, barely below the 2478ft
    apogee) instead of the real one ~44 seconds later (~500ft, where the
    vertical-speed regime visibly and sustainedly changes from ~2000-3700
    ft/min to ~1000-1300 ft/min) -- confirmed directly against this loader's
    own first real flight.
    """
    import csv

    rows = list(csv.DictReader(open(path)))
    samples = [
        FlightSample(
            t=datetime.strptime(r["clock (text)"], "%H:%M:%S.%f"),
            agl_ft=float(r["altitude AGL (ft)"]),
            lat=float(r["lat (deg)"]), lon=float(r["lon (deg)"]),
            vertv_fps=float(r["vertical speed (ft/min)"]) / 60.0,
        )
        for r in rows
    ]
    sample_interval_s = (samples[1].t - samples[0].t).total_seconds()
    step = max(1, round(1.0 / sample_interval_s))
    samples = samples[::step]
    return samples, samples[0].agl_ft



def load_deluxe_tracker_csv(path: str, flight_start_after: str, ground_baseline_window: tuple[str, str]) -> tuple[list[FlightSample], float]:
    """One specific tracker export's CSV schema (TRACKER/DATE/TIME, GS Lat/
    Lon, TRACKER Lat/Lon/Alt asl, FIX, HORZV, VERTV, HEAD, Alt AGL (ft), ...)
    -- combined/compiled from multiple tracker sources into one file per the
    user, not a standard format. Expect this function (or a sibling one) to
    be replaced once there's a standard export format to write a general
    loader against; nothing above this point depends on its specific column
    names.

    flight_start_after: "HH:MM[:SS]" -- only rows at/after this time are
    considered (the raw log spans a long pre-launch idle period this isn't
    meant to search through automatically; a glitchy low-FIX-quality fix
    during that wait can otherwise look like a plausible false apogee).
    ground_baseline_window: (start, end) "HH:MM:SS" -- window shortly before
    liftoff to average for the tracker's own ground-level AGL reading (its
    "AGL" zero-point is whatever it was calibrated/reset to, often offset
    from true ground level by tens of feet -- confirmed on the first real
    flight run through this: a stable ~76ft plateau right before liftoff,
    distinct from a noisier near-zero plateau several minutes earlier that
    turned out to be a stale calibration state, not the real one).
    """
    import csv

    rows = list(csv.DictReader(open(path)))
    for r in rows:
        r["_t"] = datetime.strptime(r["TIME"], "%H:%M:%S.%f")
        r["_agl"] = float(r["Alt AGL (ft)"])
        r["_fix"] = int(r["FIX"])

    start_t = datetime.strptime(flight_start_after, "%H:%M:%S" if flight_start_after.count(":") == 2 else "%H:%M")
    flight_rows = [r for r in rows if r["_t"] >= start_t and r["_fix"] == 3]
    samples = [
        FlightSample(
            t=r["_t"], agl_ft=r["_agl"], lat=float(r["TRACKER Lat"]), lon=float(r["TRACKER Lon"]),
            horzv_fps=float(r["HORZV"]), heading_deg=float(r["HEAD"]), vertv_fps=float(r["VERTV"]),
        )
        for r in flight_rows
    ]

    win_start, win_end = (datetime.strptime(t, "%H:%M:%S") for t in ground_baseline_window)
    baseline_rows = [r for r in rows if win_start <= r["_t"] < win_end and r["_fix"] == 3]
    ground_agl_baseline = sum(r["_agl"] for r in baseline_rows) / len(baseline_rows)

    return samples, ground_agl_baseline


def load_blueraven_lr_csv(path: str) -> list[FlightSample]:
    """A BlueRaven altimeter's low-rate ("LR") export -- no GPS at all (see
    analyze_no_gps(), which this feeds instead of analyze()). agl_ft comes
    straight from the onboard barometer (Baro_Altitude_AGL_(feet)), already
    zeroed to the pad on power-up -- unlike the Deluxe tracker's own AGL
    scale, no separate ground-baseline window is needed to find true zero.
    lat/lon are 0.0 placeholders: analyze_no_gps() never reads them (real
    launch-rail/landing positions come from hand-recorded GPS pins passed in
    separately, not derived from a track).

    Deliberately does NOT touch this format's own onboard inertial-
    navigation fields (Inertial_Altitude/Inertial_DR_Position/
    Inertial_CR_position/Velocity_Up) -- BlueRaven's own user manual
    documents that these lose accuracy once the rocket's rotation rate
    exceeds the gyro's +-2000 deg/sec measurement range (common right around
    apogee/deployment), and it's not just a documented risk: checked
    directly against a real flight's raw high-rate gyro data, confirmed
    exactly that failure at apogee, and confirmed the corruption cascades
    into Velocity_Up too (BlueRaven's own summary-reported descent rates are
    downstream of that same channel) -- so this loader relies on the
    barometer alone throughout, same as it's used for the reliable altitude
    profile in every other tracker format this module supports.

    Decimated to ~1 sample/sec: the LR export itself runs much faster (50Hz
    on the flight this loader was built against), but find_main_deploy_index()'s
    windowing (a 6-sample trailing baseline, 3-sample confirmation, +7-sample
    post-apogee skip) is tuned against the Deluxe tracker's own roughly-1Hz
    cadence -- run against it undecimated, apogee's near-zero-crossing
    vertical-velocity noise (amplified right at apogee here specifically by
    the same attitude/tumble instability documented above) false-triggered a
    "main deploy" a fraction of a second after apogee instead of the real
    one two minutes later. Decimating instead of reworking those windows to
    be rate-aware keeps every tracker format feeding the shared core the
    same implicit sample-rate contract, rather than risking a change to
    logic the GPS-tracked path also depends on."""
    import csv

    rows = list(csv.DictReader(open(path)))
    samples = [
        FlightSample(
            t=datetime.strptime(f"{r['Year']}-{r['Month']}-{r['Day']} {r['Time']}", "%Y-%m-%d %H:%M:%S.%f"),
            agl_ft=float(r["Baro_Altitude_AGL_(feet)"]),
            lat=0.0, lon=0.0,
        )
        for r in rows
    ]
    sample_interval_s = (samples[1].t - samples[0].t).total_seconds()
    step = max(1, round(1.0 / sample_interval_s))
    return samples[::step]


def load_fluctus_fbb(path: str, launch_time_local: str, target_date: date, extras: dict | None = None) -> tuple[list[FlightSample], float, float, float, float, float, datetime, float, float, float]:
    """A Fluctus Blackbox (.fbb) export, parsed directly -- NOT the companion
    CSV export some Fluctus devices also produce. Confirmed on the first real
    flight run through this that the CSV silently *backward*-fills its own
    first ~28 samples' GPS columns with the flight's first genuinely real fix
    (which itself lands 40ms before liftoff, not at power-on) instead of
    leaving them honestly blank -- reading the source file sidesteps that,
    and the raw file already uses plain `.` decimals (no locale reformatting
    to undo either).

    Format: `version|counter|export_timestamp|<colon-separated header>|<preamble>|<records>`.
    <records> is a `!`-delimited sequence of the same colon-separated columns
    as the header, sparse-encoded: an empty field means "unchanged since the
    last sample," observed here only on gpsLat/gpsLng (they update off the
    GPS receiver's own fix rate, asynchronous to the ~50Hz IMU/baro sample
    clock everything else runs on). A handful of records carry a
    firmware-tagged event name in place of a bare timestamp, e.g.
    `#Launch#892996` -- used directly for liftoff/touchdown below rather than
    re-derived by threshold, since they're a more authoritative primary
    source than post-hoc inference. `export_timestamp` (top of the file)
    looks like it should anchor the ms clock to a real wall-clock time, but
    doesn't -- confirmed wrong against this same flight (flier reported done
    flying by 4pm; the header read 16:11), almost certainly this file's
    download/export time rather than the flight's. `launch_time_local`
    ("HH:MM" or "HH:MM:SS", real reported liftoff time) is what actually
    anchors it instead.

    baro-altitude (m) is already zeroed to the pad at power-up, same
    convention as every other loader here.

    Returns (samples, ground_agl_baseline, rail_lat, rail_lon, landing_lat,
    landing_lon, anchor_t, anchor_agl_ft, anchor_lat, anchor_lon) -- feeds
    analyze_partial_gps(), not analyze() or analyze_no_gps(): this
    altimeter's ascent-phase GPS never got a real 3D lock at all (gpsAltMSL
    sits frozen at ground level through the entire climb even as baro passes
    2600m), and there's a genuine ~36s dropout spanning apogee and drogue
    deploy, so treating any position from that stretch (or extrapolating it
    from the far-away landing point) as reliable would overstate this data's
    real quality -- but unlike a true no-GPS altimeter (load_blueraven_lr_csv()),
    tracking DOES resume partway down the drogue descent, which
    analyze_partial_gps() can anchor to directly instead. rail_lat/rail_lon
    and landing_lat/landing_lon are NOT hand-recorded pins the way they are
    for a true no-GPS altimeter, though -- they're this file's own real
    fixes, taken only from confirmed-clean moments: the last fix before the
    device's own tagged Launch (10 sats, still on the pad, 40ms before
    liftoff) and the real fix closest to the device's own tagged Touchdown
    (10 sats, matching baro's own return to ~ground level).

    anchor_t/anchor_agl_ft/anchor_lat/anchor_lon: the first fix after the
    apogee-area blackout where GPS altitude has actually caught up with the
    barometer (within 100m), not just present -- tracking resumes with 11
    satellites well before that, but altitude reads thousands of feet off
    for the next several fixes while the receiver's fused solution is still
    settling, and treating one of those as "signal reacquired" would anchor
    the wind-model backsolve to a fix that isn't really trustworthy yet.

    samples[].lat/.lon are 0.0 placeholders, same as load_blueraven_lr_csv()
    -- analyze_partial_gps() never reads them (real positions come from the
    four lat/lon values above and the anchor).

    Decimated to ~1 sample/sec, same reasoning as load_blueraven_lr_csv():
    find_main_deploy_index()'s windowing is tuned against roughly-1Hz data.
    Doesn't rely on the P1/P2 pyro-channel fire events (confirmed separately
    to read 23.43s/138.53s past Launch, matching the auto-detected apogee and
    a clean regime change in the decimated baro profile) -- kept as an
    independent cross-check against find_main_deploy_index()'s own detection
    rather than fed in directly, so a real disagreement between "pyro fired"
    and "descent rate changed" wouldn't silently go unnoticed.
    """
    import re

    with open(path, encoding="utf-8", errors="replace") as f:
        content = f.read()
    _version, _counter, _export_timestamp, header_line, rest = content.split("|", 4)
    columns = header_line.split(":")
    raw_records = rest[rest.index("!"):].split("!")[1:]

    lat_i, lng_i = columns.index("gpsLat"), columns.index("gpsLng")
    baro_i = columns.index("baro-altitude (m)")
    altmsl_i = columns.index("gpsAltMSL")

    records = []
    tags = {}
    for raw in raw_records:
        if raw.startswith("#BBox end"):
            break
        fields = raw.split(":")
        tfield = fields[0]
        if tfield.startswith("#"):
            m = re.match(r"#(.*)#(\d+)", tfield)
            t_ms = int(m.group(2))
            tags[m.group(1)] = len(records)
        else:
            t_ms = int(tfield)
        records.append(dict(
            t_ms=t_ms, baro_m=float(fields[baro_i]),
            lat=float(fields[lat_i]) if fields[lat_i] else None,
            lng=float(fields[lng_i]) if fields[lng_i] else None,
            altmsl=float(fields[altmsl_i]) if fields[altmsl_i] else None,
        ))

    launch_idx, touchdown_idx = tags["Launch"], tags["Touchdown"]
    launch_t_ms = records[launch_idx]["t_ms"]
    touchdown_t_ms = records[touchdown_idx]["t_ms"]

    rail_fix = next(r for r in reversed(records[:launch_idx]) if r["lat"] is not None)
    landing_fix = min((r for r in records if r["lat"] is not None), key=lambda r: abs(r["t_ms"] - touchdown_t_ms))

    ground_agl_baseline = sum(r["baro_m"] for r in records[:launch_idx]) / launch_idx * 3.28084

    # First fix after the apogee-area blackout where GPS altitude has
    # actually caught up with the barometer (within 100m) -- see this
    # function's own docstring for why "present" isn't the same as
    # "trustworthy" here. Distinct real fixes only (records with the same
    # lat/lon as their predecessor are forward-filled, not a new sample).
    distinct_after_launch = []
    prev_key = None
    for r in records[launch_idx:]:
        if r["lat"] is None:
            continue
        key = (r["lat"], r["lng"])
        if key != prev_key:
            distinct_after_launch.append(r)
            prev_key = key
    # Scanning from launch would false-positive during ascent: gpsAltMSL sits
    # frozen near the pad's own ground elevation the whole climb (no real fix
    # at all, not just a noisy one), and baro's climbing AGL value transiently
    # passes within 100m of that frozen number purely by coincidence. Skip
    # past the blackout itself (the biggest gap in the whole track) first, so
    # the search only considers fixes after GPS has actually had a chance to
    # reacquire.
    biggest_gap_i = max(range(1, len(distinct_after_launch)),
                         key=lambda i: distinct_after_launch[i]["t_ms"] - distinct_after_launch[i - 1]["t_ms"])
    apogee_anchor_fix = next(r for r in distinct_after_launch[biggest_gap_i:]
                              if r["altmsl"] is not None and abs(r["altmsl"] - r["baro_m"]) < 100)

    launch_dt = datetime.strptime(launch_time_local, "%H:%M:%S" if launch_time_local.count(":") == 2 else "%H:%M")
    wall_clock_anchor = datetime.combine(target_date, launch_dt.time())

    samples = [
        FlightSample(
            t=wall_clock_anchor + timedelta(seconds=(r["t_ms"] - launch_t_ms) / 1000.0),
            agl_ft=r["baro_m"] * 3.28084,
            lat=0.0, lon=0.0,
        )
        for r in records
    ]
    sample_interval_s = (samples[1].t - samples[0].t).total_seconds()
    step = max(1, round(1.0 / sample_interval_s))
    samples = samples[::step]

    if extras is not None:  # the real GPS fixes, rail -> landing, for the standard flight KML
        def at(r):
            return wall_clock_anchor + timedelta(seconds=(r["t_ms"] - launch_t_ms) / 1000.0)
        extras["gps_fixes"] = [dict(t=at(r), lat=r["lat"], lon=r["lng"], gps_alt_msl_ft=r["altmsl"] * 3.28084 if r["altmsl"] is not None else None,
                                    baro_agl_ft=r["baro_m"] * 3.28084)
                               for r in [rail_fix] + [r for r in distinct_after_launch if r["t_ms"] <= landing_fix["t_ms"]]]
        extras["launch_t"] = at(records[launch_idx])
        extras["landing_t"] = at(landing_fix)
    apogee_anchor_t = wall_clock_anchor + timedelta(seconds=(apogee_anchor_fix["t_ms"] - launch_t_ms) / 1000.0)
    apogee_anchor_agl_ft = apogee_anchor_fix["baro_m"] * 3.28084

    return (samples, ground_agl_baseline, rail_fix["lat"], rail_fix["lng"], landing_fix["lat"], landing_fix["lng"],
            apogee_anchor_t, apogee_anchor_agl_ft, apogee_anchor_fix["lat"], apogee_anchor_fix["lng"])


def _nmea_checksum_ok(line: str) -> bool:
    """NMEA 0183 checksum: XOR of every char between '$' and '*' equals the
    two hex digits after '*'. Lines without one are rejected, not trusted --
    a raw serial log has torn/merged lines (power blips, buffer overruns)."""
    if not line.startswith("$") or "*" not in line:
        return False
    body, _, tail = line[1:].partition("*")
    if len(tail) < 2:
        return False
    x = 0
    for ch in body:
        x ^= ord(ch)
    try:
        return x == int(tail[:2], 16)
    except ValueError:
        return False


def _nmea_deg(value: str, hemi: str) -> float:
    """ddmm.mmmm / dddmm.mmmm + N/S/E/W -> signed decimal degrees."""
    v = float(value)
    deg = int(v // 100)
    out = deg + (v - deg * 100) / 60.0
    return -out if hemi in ("S", "W") else out


def load_nmea(path: str, flight_start_after: str | None = None, flight_end_before: str | None = None,
              baseline_s: float = 60.0, max_hdop: float = 5.0) -> tuple[list[FlightSample], float, dict]:
    """A raw NMEA 0183 GPS log (e.g. a GPS tracker's .TXT dump): $xxGGA for
    position/altitude/fix quality/satellites/HDOP, joined by timestamp with
    $xxRMC for the date and ground speed/course. Any talker prefix (GP, GN,
    GL, ...). Lines failing their checksum are dropped. GGA fixes with no
    fix (quality 0) or HDOP above max_hdop are dropped. Duplicate
    timestamps keep the first.

    Times: NMEA is UTC; converted to the site's local wall-clock time
    (config.SITE_TZ) and returned naive, same convention as every other
    loader here. The date comes from RMC (GGA carries none), so a log that
    crosses UTC midnight stays correct.

    Altitude: GPS altitude MSL, converted to AGL against the pad: the
    median of the fixes in the `baseline_s` seconds before liftoff.
    agl_ft is therefore true AGL at the pad and the returned ground baseline
    is 0.0. GPS altitude is noisier than baro and can lag at apogee
    (Pawhuska 2026-09-27: GPS apogee ~700 ft below both baro altimeters), so
    apogee altitude from this loader is a GPS figure; positions are what it's for.

    Flight window: found automatically unless flight_start_after /
    flight_end_before ("HH:MM[:SS]" local) are given. Apogee = the highest
    fix. Liftoff = the first fix after which altitude never comes back within
    10 ft of the pre-launch level (median of the fixes 150-300 s before apogee).
    The returned samples run
    from `baseline_s` before liftoff to the first moment after apogee when
    the tracker sits still (< 15 ft horizontal and < 15 ft vertical motion
    over 10 s) -- a terrain-independent "landed", since the landing spot's
    elevation needn't match the pad's.

    Returns (samples, ground_agl_baseline=0.0, info), where info records the
    pad MSL altitude, counts of dropped lines/fixes, and the window found --
    worth keeping alongside a summary as the data-quality record.
    """
    gga: dict[str, dict] = {}
    rmc: dict[str, dict] = {}
    n_lines = n_bad = 0
    with open(path, encoding="ascii", errors="replace") as fh:
        for raw in fh:
            line = raw.strip()
            if not line.startswith("$"):
                continue
            n_lines += 1
            if not _nmea_checksum_ok(line):
                n_bad += 1
                continue
            f = line.split("*")[0].split(",")
            kind = f[0][3:]
            try:
                if kind == "GGA" and len(f) >= 10 and f[1] and f[2] and f[4]:
                    if f[1] not in gga:
                        gga[f[1]] = dict(lat=_nmea_deg(f[2], f[3]), lon=_nmea_deg(f[4], f[5]), quality=int(f[6] or 0),
                                         sats=int(f[7] or 0), hdop=float(f[8]) if f[8] else None,
                                         alt_m=float(f[9]) if f[9] else None)
                elif kind == "RMC" and len(f) >= 10 and f[1] and f[9]:
                    if f[1] not in rmc:
                        rmc[f[1]] = dict(valid=f[2] == "A", knots=float(f[7]) if f[7] else None,
                                         course=float(f[8]) if f[8] else None, ddmmyy=f[9])
            except ValueError:
                n_bad += 1

    if not rmc:
        raise ValueError(f"{path}: no RMC sentences, so no date to anchor GGA times to")
    tz = sz._SITE_TZ
    rmc_times = sorted(rmc)

    def utc_dt(hhmmss: str, ddmmyy: str) -> datetime:
        d = datetime.strptime(ddmmyy, "%d%m%y").date()
        h, m, sec = int(hhmmss[:2]), int(hhmmss[2:4]), float(hhmmss[4:])
        return datetime(d.year, d.month, d.day, h, m, tzinfo=timezone.utc) + timedelta(seconds=sec)

    # Each GGA takes the date of the nearest RMC at or before it (same second
    # normally); a GGA before the first RMC takes the first RMC's date.
    fixes = []
    n_dropped = 0
    import bisect
    for hhmmss in sorted(gga):
        g = gga[hhmmss]
        if g["quality"] == 0 or g["alt_m"] is None or (g["hdop"] is not None and g["hdop"] > max_hdop):
            n_dropped += 1
            continue
        k = bisect.bisect_right(rmc_times, hhmmss) - 1
        r = rmc[rmc_times[max(k, 0)]]
        t_local = utc_dt(hhmmss, r["ddmmyy"]).astimezone(tz).replace(tzinfo=None)
        same = rmc.get(hhmmss)
        fixes.append(dict(t=t_local, lat=g["lat"], lon=g["lon"], msl_ft=g["alt_m"] * 3.28084, sats=g["sats"], hdop=g["hdop"],
                          horzv=(same["knots"] * 1.68781) if same and same["valid"] and same["knots"] is not None else 0.0,
                          head=same["course"] if same and same["valid"] and same["course"] is not None else 0.0))
    fixes.sort(key=lambda x: x["t"])
    # Stale positions: under boost a receiver can repeat its last position
    # while its own Doppler speed says it's moving (Hutto 2026-11-07:
    # 09:08:59-09:09:01 at one lat/lon while reporting 33-42 fps, then a
    # 780 ft jump). Dropped, so they don't count as fixes before apogee or
    # draw a straight line in the track. A still tracker (speed ~0) repeating
    # its position is kept.
    kept, n_stale = [], 0
    for x in fixes:
        if kept and x["lat"] == kept[-1]["lat"] and x["lon"] == kept[-1]["lon"] and x["horzv"] > 10:
            n_stale += 1
            continue
        kept.append(x)
    fixes = kept
    # A log crossing UTC midnight before its first RMC would sort wrong; the
    # time-of-day sort above is within one RMC date, re-sorted here by full time.

    def parse_local(hhmm: str, ref: datetime) -> datetime:
        t = datetime.strptime(hhmm, "%H:%M:%S" if hhmm.count(":") == 2 else "%H:%M").time()
        return datetime.combine(ref.date(), t)

    if flight_start_after:
        start = parse_local(flight_start_after, fixes[0]["t"])
        fixes = [x for x in fixes if x["t"] >= start]
    if flight_end_before:
        end = parse_local(flight_end_before, fixes[0]["t"])
        fixes = [x for x in fixes if x["t"] < end]
    if len(fixes) < 10:
        raise ValueError(f"{path}: only {len(fixes)} usable fixes in the window")

    ap = max(range(len(fixes)), key=lambda i: fixes[i]["msl_ft"])
    t_ap = fixes[ap]["t"]
    pre = [x["msl_ft"] for x in fixes[:ap] if 150 <= (t_ap - x["t"]).total_seconds() <= 300]
    if not pre:
        pre = [x["msl_ft"] for x in fixes[:max(1, ap // 2)]]
    pre_level = sorted(pre)[len(pre) // 2]
    # Liftoff = the first fix after which altitude never returns to the pad
    # level. Not "last fix near the pad": receivers lose lock under boost and
    # report a frozen near-ground altitude for many seconds (Pawhuska:
    # ~20 ft for 15 s while the rocket climbed), which that rule would take
    # for the pad.
    lift = 0
    for i in range(ap):
        if fixes[i]["msl_ft"] < pre_level + 10:
            lift = i + 1
    lift = min(lift, ap)
    t_lift = fixes[lift]["t"]
    base = [x["msl_ft"] for x in fixes[:lift + 1] if (t_lift - x["t"]).total_seconds() <= baseline_s]
    pad_msl_ft = sorted(base)[len(base) // 2]

    land = len(fixes) - 1
    for i in range(ap + 1, len(fixes)):
        window = [x for x in fixes[i:] if (x["t"] - fixes[i]["t"]).total_seconds() <= 10]
        if len(window) < 5 or (window[-1]["t"] - window[0]["t"]).total_seconds() < 8:
            continue
        x0, y0 = latlon_to_ft(window[0]["lat"], window[0]["lon"], window[0]["lat"], window[0]["lon"])
        horiz = max(math.hypot(*latlon_to_ft(w["lat"], w["lon"], window[0]["lat"], window[0]["lon"])) for w in window)
        vert = max(w["msl_ft"] for w in window) - min(w["msl_ft"] for w in window)
        if horiz < 15 and vert < 15:
            land = i
            break

    first = next(i for i in range(lift + 1) if (t_lift - fixes[i]["t"]).total_seconds() <= baseline_s)
    samples = [
        FlightSample(t=x["t"], agl_ft=x["msl_ft"] - pad_msl_ft, lat=x["lat"], lon=x["lon"],
                     horzv_fps=x["horzv"], heading_deg=x["head"], sats=x["sats"], hdop=x["hdop"])
        for x in fixes[first:land + 1]
    ]
    gaps = [(b.t - a.t).total_seconds() for a, b in zip(samples, samples[1:])]
    # Boost blackout: receivers commonly lose lock under boost acceleration.
    # The first fix after liftoff with >= 10 satellites marks where positions
    # are trustworthy again. If the highest fix is already falling fast, the
    # receiver missed the real apogee (Pawhuska: first good fix ~12 s after
    # baro apogee, already at 87 fps).
    lift_s = next(i for i, x in enumerate(samples) if x.t >= t_lift)
    ap_s = next(i for i, x in enumerate(samples) if x.t >= t_ap)
    reacq = next((x for x in samples[lift_s + 1:] if (x.sats or 0) >= 10), None)
    nxt = samples[ap_s + 1] if ap_s + 1 < len(samples) else None
    apogee_vz = (samples[ap_s].agl_ft - nxt.agl_ft) / (nxt.t - samples[ap_s].t).total_seconds() if nxt else None
    info = {
        "format": "nmea0183",
        "pad_gps_alt_msl_ft": round(pad_msl_ft, 1),
        "sentences": n_lines, "bad_checksum_or_parse": n_bad, "fixes_dropped_no_fix_or_hdop": n_dropped, "stale_positions_dropped": n_stale,
        "window_local": [samples[0].t.strftime("%H:%M:%S"), samples[-1].t.strftime("%H:%M:%S")],
        "liftoff_local": t_lift.strftime("%H:%M:%S"), "apogee_local": t_ap.strftime("%H:%M:%S"),
        "landed_local": fixes[land]["t"].strftime("%H:%M:%S"),
        "n_samples": len(samples), "max_gap_s": round(max(gaps), 1) if gaps else None,
        "sats_range": [min(x.sats for x in samples), max(x.sats for x in samples)],
        "altitude_source": "GPS (MSL minus pad median)",
        "boost_min_sats": min((x.sats or 0) for x in samples[lift_s:ap_s + 1]),
        "first_fix_with_10_sats_after_liftoff_local": reacq.t.strftime("%H:%M:%S") if reacq else None,
        "highest_fix_descent_rate_fps": round(apogee_vz, 1) if apogee_vz is not None else None,
        "highest_fix_may_be_after_real_apogee": bool(apogee_vz is not None and apogee_vz > 30),
    }
    # If the receiver lost lock under boost, its ascent fixes are garbage
    # (frozen altitude, then late jumps) and would fool analyze()'s
    # liftoff finder (last sample within 150 ft of the ground) into picking a
    # mid-boost fix ~3,000 ft downrange (Pawhuska). Ascent positions
    # aren't used for the descent comparison, so drop them and keep liftoff
    # -> highest fix. The count is recorded.
    if info["boost_min_sats"] < 10:
        info["ascent_fixes_dropped_boost_blackout"] = ap_s - lift_s - 1
        samples = samples[:lift_s + 1] + samples[ap_s:]
    return samples, 0.0, info


def load_eggtimer_xlsx(path: str, launch_time_local: datetime, board: str = "proton") -> tuple[list[FlightSample], dict]:
    """Barometric altitude from an Eggtimer altimeter workbook (the
    Eggtimer data-download spreadsheet: a '<Board> Data' sheet with T
    (seconds from launch) and Alt (ft AGL) -- 20 Hz through nose-over, 2 Hz
    after on the board seen so far -- plus a '<Board> Summary'
    sheet). board: "proton" or "quasar". The 'Alt' column is the raw baro
    altitude the board's own summary apogee is read from.

    T is anchored to wall-clock time with launch_time_local (e.g. GPS liftoff
    from load_nmea()). Decimated to ~1 Hz like the other baro loaders, since
    find_main_deploy_index()'s windowing is tuned for roughly 1 Hz.
    lat/lon are 0.0 placeholders: positions come from a GPS source.

    Returns (samples, info) with the board's apogee (ft, T, wall-clock time)
    and a full-rate altitude lookup for interpolation (`alt_at`, not
    serialised)."""
    import openpyxl

    sheet = {"proton": "Proton Data", "quasar": "Quasar Data"}[board]
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    rows = list(wb[sheet].iter_rows(values_only=True))
    hdr = next(r for r in rows[:5] if r and "T" in r and "Alt" in r)
    ti, ai = hdr.index("T"), hdr.index("Alt")
    data = [(float(r[ti]), float(r[ai])) for r in rows[rows.index(hdr) + 1:]
            if r and isinstance(r[ti], (int, float)) and isinstance(r[ai], (int, float))]
    return eggtimer_from_series(data, launch_time_local, board)


def load_eggtimer_nmea_telemetry(path: str) -> tuple[list[tuple[float, float]], datetime, dict] | None:
    """Barometric altitude from Eggtimer telemetry lines interleaved with the
    NMEA in a ground-station log (an Eggtimer Quasar's WiFi station saves
    both): `<00737>!6>{007>#0101>@6>(-0020>%04721>^0734>...` with
    `<` altitude ft AGL, `#` seconds since liftoff, `(` vertical speed fps,
    `%` the board's peak altitude, `!`/`@` flight phase. About every 2 s.

    Each line's flight time is anchored to the GPS time of the GGA just
    before it; liftoff = the median of (GGA time - `#`) over the flight, good
    to about a second. Hutto 2026-11-07: liftoff 09:08:48, which the GPS
    alone put at 09:09:02 (its altitude froze through boost while the
    position kept moving). Returns (series [(T s, AGL ft)], liftoff local
    time, info) or None if the file has no telemetry. Device and rocket name
    fields in the log are not read."""
    import re
    gga_t, rmc_date, offsets, series, peak = None, None, [], {}, None
    with open(path, "rb") as fh:
        for raw in fh:
            line = raw.decode("ascii", "ignore").replace("\x00", "").strip()
            if "RMC," in line:
                f = line[line.index("RMC,") - 3:].split(",")
                if len(f) > 9 and re.fullmatch(r"\d{6}", f[9] or ""):
                    rmc_date = f[9]
            if "GGA," in line:
                f = line[line.index("GGA,") - 3:].split(",")
                if len(f) > 1 and re.fullmatch(r"\d{6}(\.\d+)?", f[1] or "") and rmc_date:
                    d = datetime.strptime(rmc_date, "%d%m%y").date()
                    h, m, sec = int(f[1][:2]), int(f[1][2:4]), float(f[1][4:])
                    gga_t = datetime(d.year, d.month, d.day, h, m, tzinfo=timezone.utc) + timedelta(seconds=sec)
                continue
            alt = re.search(r"<(\d{5})>", line)
            ft = re.search(r"#(\d{4})>", line)
            pk = re.search(r"%(\d{5})>", line)
            if pk:
                peak = int(pk.group(1))
            if alt and ft:
                T = float(ft.group(1))
                if T > 0 and gga_t is not None:
                    offsets.append(gga_t - timedelta(seconds=T))
                series.setdefault(T, float(alt.group(1)))
    if len(offsets) < 5:
        return None
    offsets.sort()
    liftoff_utc = offsets[len(offsets) // 2]
    spread = (offsets[-1] - offsets[0]).total_seconds()
    data = [(0.0, 0.0)] + sorted((T, a) for T, a in series.items() if T > 0)
    liftoff_local = liftoff_utc.astimezone(sz._SITE_TZ).replace(tzinfo=None)
    info = {"format": "eggtimer_telemetry_in_nmea", "liftoff_local": liftoff_local.strftime("%H:%M:%S"),
            "liftoff_anchor_spread_s": round(spread, 1), "telemetry_points": len(data) - 1, "board_peak_ft": peak}
    return data, liftoff_local, info


def baro_on_gps(gps: list[FlightSample], alt_at, liftoff_local: datetime) -> tuple[list[FlightSample], datetime]:
    """GPS positions with baro altitude: each fix's agl_ft replaced by the
    baro altitude at its time, trimmed at baro touchdown (first return to
    ground after the peak). For a GPS whose altitude can't be trusted but
    whose position can (Hutto 2026-11-07: GPS altitude ran ~1,900 ft high for
    52 s after boost, then jumped back; position stayed continuous)."""
    from dataclasses import replace
    after = [x for x in gps if x.t > liftoff_local + timedelta(seconds=5)]
    peak_t = max(after, key=lambda x: alt_at(x.t)).t if after else liftoff_local
    touchdown = next((x.t for x in gps if x.t > peak_t and alt_at(x.t) <= 0.5), gps[-1].t)
    out = [replace(x, agl_ft=alt_at(x.t), vertv_fps=None) for x in gps if x.t <= touchdown]
    return out, touchdown


def eggtimer_from_series(data: list[tuple[float, float]], launch_time_local: datetime, board: str = "proton") -> tuple[list[FlightSample], dict]:
    """The Eggtimer loader's processing, from its full-rate (T s, AGL ft)
    series: shared by the .xlsx loader and the standard KML reader (which
    carries the same series), so both give identical samples and alt_at."""
    data = sorted(data)
    ap_T, ap_ft = max(data, key=lambda d: d[1])
    # Decimate by time, not row count: the board logs 20 Hz until nose-over,
    # then drops to 2 Hz (Pawhuska Proton: 0.05 s to T+25.85, 0.5 s after).
    samples, next_T = [], 0.0
    for T, a in data:
        if T >= next_T - 1e-9:
            samples.append(FlightSample(t=launch_time_local + timedelta(seconds=T), agl_ft=a, lat=0.0, lon=0.0))
            next_T = math.floor(T) + 1.0
    # Keep the true peak: thinning to 1 Hz can skip it (Pawhuska: 11,118 ft
    # sample vs the board's 11,120 ft apogee), and apogee drives the re-sim.
    ap_t = launch_time_local + timedelta(seconds=ap_T)
    if all(x.t != ap_t for x in samples):
        samples.append(FlightSample(t=ap_t, agl_ft=ap_ft, lat=0.0, lon=0.0))
        samples.sort(key=lambda x: x.t)

    import bisect
    ts = [d[0] for d in data]

    def alt_at(t_local: datetime) -> float:
        T = (t_local - launch_time_local).total_seconds()
        k = bisect.bisect_left(ts, T)
        if k <= 0:
            return data[0][1]
        if k >= len(data):
            return data[-1][1]
        (t0, a0), (t1, a1) = data[k - 1], data[k]
        return a0 + (a1 - a0) * (T - t0) / (t1 - t0) if t1 > t0 else a0

    info = {"format": f"eggtimer_xlsx/{board}", "apogee_ft": ap_ft, "apogee_T_s": ap_T,
            "apogee_local": (launch_time_local + timedelta(seconds=ap_T)).strftime("%H:%M:%S.%f")[:-4],
            "launch_anchor_local": launch_time_local.strftime("%H:%M:%S"), "n_samples_1hz": len(samples), "alt_at": alt_at,
            "series": data}
    return samples, info


def baro_gps_alignment_check(gps: list[FlightSample], alt_at, t_from: datetime, span_s: float = 90.0,
                             max_shift_s: float = 3.0) -> dict:
    """Report-only check on the baro clock anchor: the shift (s) that best
    matches baro and GPS *descent rates* over span_s after t_from. Rates,
    not altitudes, because GPS-minus-baro altitude isn't a constant offset.
    It scales with height (Pawhuska: +425 ft at 8,900 ft, +44 ft at 200 ft,
    ~4%), and an altitude fit trades that scale error for a fake clock
    shift. Not applied: GPS liftoff is already good to about 1 s, and at 1 Hz
    the rate match is flat within a couple of seconds."""
    pts = [x for x in gps if t_from <= x.t <= t_from + timedelta(seconds=span_s)]
    scores = []
    k = -max_shift_s
    while k <= max_shift_s + 1e-9:
        d = []
        for p_, q in zip(pts, pts[1:]):
            dt = (q.t - p_.t).total_seconds()
            g = (p_.agl_ft - q.agl_ft) / dt
            b = (alt_at(p_.t + timedelta(seconds=k)) - alt_at(q.t + timedelta(seconds=k))) / dt
            d.append(g - b)
        m = sum(d) / len(d)
        scores.append((round(k, 1), sum((v - m) ** 2 for v in d) / len(d)))
        k += 0.5
    best = min(scores, key=lambda x: x[1])
    zero = next(v for kk, v in scores if kk == 0.0)
    diffs = [x.agl_ft - alt_at(x.t) for x in gps if x.t >= t_from]
    return {"best_rate_match_shift_s": best[0], "rate_diff_var_best": round(best[1], 1), "rate_diff_var_at_0s": round(zero, 1),
            "applied_shift_s": 0.0,
            "gps_minus_baro_ft": {"first": round(diffs[0], 1), "last": round(diffs[-1], 1), "median": round(sorted(diffs)[len(diffs) // 2], 1)}}



# --- GPS (NMEA) + baro (Eggtimer) flights, shared by the raw-log and KML paths

def summarize_gps_baro(site_id: str, target_date: date, gps: list[FlightSample], info: dict,
                       baro: list[FlightSample], binfo: dict, board: str, cross: dict | None,
                       extras: dict | None = None) -> dict:
    """GPS lost lock under boost and missed apogee: baro gives apogee and all
    altitudes, the first good GPS fix after the blackout anchors position
    (analyze_partial_gps()). Same inputs whether they came from the raw logs
    or from a standard flight KML (gps_baro_from_kml())."""
    lift = next(x for x in gps if x.t.strftime("%H:%M:%S") >= info["liftoff_local"])
    gps_ap = gps[find_apogee_index(gps)]
    align = baro_gps_alignment_check(gps, binfo["alt_at"], gps_ap.t)
    baro_ap_t = lift.t + timedelta(seconds=binfo["apogee_T_s"])
    before = [x for x in gps if baro_ap_t - timedelta(seconds=3) <= x.t < baro_ap_t]
    after = [x for x in gps if baro_ap_t < x.t <= baro_ap_t + timedelta(seconds=3)]
    if before and after:
        raise SystemExit("GPS has fixes on both sides of the baro apogee -- the GPS-only path (no --baro-xlsx) applies; "
                         "baro-for-altitude on a clean GPS flight isn't wired up yet")
    anchor = gps_ap
    anchor_agl = binfo["alt_at"](anchor.t)
    landing = gps[-1]
    summary = analyze_partial_gps(site_id, target_date, baro, lift.lat, lift.lon, landing.lat, landing.lon,
                                  anchor.t, anchor_agl, anchor.lat, anchor.lon,
                                  landing_note="Last GPS fix once the tracker sat still on the ground (load_nmea()).",
                                  extras=extras)
    summary["source_data"] = {
        "gps": info,
        "baro": {k: v for k, v in binfo.items() if k not in ("alt_at", "series")},
        "baro_cross_check": cross,
        "baro_clock": {"anchor": "GPS liftoff = baro T 0", **align},
        "anchor": {"time_local": anchor.t.strftime("%H:%M:%S"), "baro_agl_ft": round(anchor_agl, 1), "gps_agl_ft": round(anchor.agl_ft, 1)},
        "method": "GPS lost lock under boost and missed apogee: apogee altitude/time and all altitudes from baro; "
                  "apogee position back-solved from the first good GPS fix (analyze_partial_gps); no apogee velocity, re-sim starts from rest",
    }
    return summary


def analyze_nmea(site_id: str, target_date: date, path: str, samples: list[FlightSample], ground_baseline: float, info: dict,
                 extras: dict | None = None) -> tuple[dict, list[FlightSample], float, str, str]:
    """An NMEA log through analyze(): GPS-only, or, when the log also holds
    Eggtimer baro telemetry (load_eggtimer_nmea_telemetry()), GPS positions
    with baro altitudes (baro_on_gps()). Returns (summary, the samples used,
    their ground baseline, altitude source label, recorder label)."""
    tele = load_eggtimer_nmea_telemetry(path)
    if tele:
        # Baro telemetry in the same log: GPS for position, baro for every
        # altitude (and liftoff and touchdown).
        series, lift_t, tinfo = tele
        _, binfo = eggtimer_from_series(series, lift_t, "quasar")
        samples, touchdown = baro_on_gps(samples, binfo["alt_at"], lift_t)
        ground_baseline = 0.0
        agl_source, recorder = "baro (Eggtimer telemetry)", "NMEA GPS + Eggtimer baro telemetry"
        summary = analyze(site_id, target_date, samples, ground_baseline, extras=extras)
        summary["source_data"] = {
            "gps": {k: v for k, v in info.items() if k not in ("liftoff_local", "apogee_local", "landed_local", "highest_fix_may_be_after_real_apogee",
                                                               "highest_fix_descent_rate_fps", "first_fix_with_10_sats_after_liftoff_local", "altitude_source")},
            "baro": {**tinfo, **{k: v for k, v in binfo.items() if k not in ("alt_at", "series", "format", "launch_anchor_local")}},
            "touchdown_local": touchdown.strftime("%H:%M:%S"),
            "method": "GPS positions with Eggtimer baro telemetry altitudes from the same log (baro_on_gps): liftoff from the telemetry "
                      "flight clock, apogee/rates/main deploy from baro, track trimmed at baro touchdown",
        }
    else:
        agl_source, recorder = "GPS (MSL minus pad median)", "NMEA GPS"
        summary = analyze(site_id, target_date, samples, ground_baseline, extras=extras)
        summary["source_data"] = info
        if info["highest_fix_may_be_after_real_apogee"]:
            summary["apogee"]["note"] = (
                f"GPS lost lock under boost (down to {info['boost_min_sats']} satellites); the highest GPS fix is already "
                f"falling at {info['highest_fix_descent_rate_fps']} fps, so it comes after the real apogee. Altitude and "
                f"position here are that first good descent fix, not the true apogee. Use a baro altimeter for apogee altitude.")
    return summary, samples, ground_baseline, agl_source, recorder


# Standard flight KML converters live in flight_kml_convert.py (one per analysis path).
from flight_kml_convert import KML_RAIL_S, rocket_name as kml_rocket_name, kml_from_gps_baro  # noqa: E402,F401
from flight_kml_convert import write_file as write_flight_kml_file, gps_baro_inputs as gps_baro_from_kml  # noqa: E402,F401


if __name__ == "__main__":
    import argparse

    def out_path_for(site, target_date, explicit, label=None):
        if explicit:
            return explicit
        stem = f"{target_date}_{label}_summary.json" if label else f"{target_date}_summary.json"
        return str(config.SITE_DIR / "data" / site / "real_flights" / stem)

    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="tracker", required=True)

    p_deluxe = sub.add_parser("deluxe", help="GPS-tracked flight (Deluxe-format CSV) -- full boost+descent reconstruction")
    p_deluxe.add_argument("csv_path")
    p_deluxe.add_argument("--site", required=True, choices=list(config.SITES))
    p_deluxe.add_argument("--date", required=True, type=date.fromisoformat)
    p_deluxe.add_argument("--flight-start-after", required=True, help="HH:MM or HH:MM:SS -- skip the pre-launch idle period in the raw log")
    p_deluxe.add_argument("--label", default=None)
    p_deluxe.add_argument("--baseline-window", nargs=2, required=True, metavar=("START", "END"), help="HH:MM:SS HH:MM:SS -- window right before liftoff to measure the tracker's own ground-level AGL reading")
    p_deluxe.add_argument("--out", default=None)
    p_deluxe.add_argument("--to-kml", action="store_true", help="also write the standard flight KML (flight_kml.py) under real_flights/tracks/<date>/")
    p_deluxe.add_argument("--name", default=None, help="rocket name for the KML file name (asked for if missing)")
    p_deluxe.add_argument("--motor", default=None, help="motor for the KML file name, e.g. K1103X (asked for if missing; either it or --name may be blank)")
    p_deluxe.add_argument("--kml-out", default=None, help="explicit KML path (default real_flights/tracks/<date>/<HHMM>_<rocket>.kml)")
    p_deluxe.add_argument("--analysis", action="store_true", help="also write the fix-by-fix descent analysis (flight_analysis.py) under real_flights/analysis/")

    p_br = sub.add_parser("blueraven", help="No-GPS altimeter (BlueRaven LR export) -- apogee/rates only, real launch/landing come from hand-recorded GPS pins")
    p_br.add_argument("lr_csv_path")
    p_br.add_argument("--site", required=True, choices=list(config.SITES))
    p_br.add_argument("--date", required=True, type=date.fromisoformat)
    p_br.add_argument("--rail-lat", required=True, type=float)
    p_br.add_argument("--rail-lon", required=True, type=float)
    p_br.add_argument("--landing-lat", required=True, type=float)
    p_br.add_argument("--landing-lon", required=True, type=float)
    p_br.add_argument("--label", default=None, help="distinguishes multiple same-day flights in the output filename, e.g. a motor designation like J270")
    p_br.add_argument("--out", default=None)
    p_br.add_argument("--recorder", default="BlueRaven", help="recorder name written to the KML (no serial numbers)")
    p_br.add_argument("--to-kml", action="store_true", help="also write the standard flight KML (flight_kml.py) under real_flights/tracks/<date>/")
    p_br.add_argument("--name", default=None, help="rocket name for the KML file name (asked for if missing)")
    p_br.add_argument("--motor", default=None, help="motor for the KML file name, e.g. K1103X (asked for if missing; either it or --name may be blank)")
    p_br.add_argument("--kml-out", default=None, help="explicit KML path (default real_flights/tracks/<date>/<HHMM>_<rocket>.kml)")

    p_aim = sub.add_parser("aim_xtra", help="GPS-tracked flight (AIM XTRA simplified CSV) -- full boost+descent reconstruction, GPS through touchdown")
    p_aim.add_argument("csv_path")
    p_aim.add_argument("--site", required=True, choices=list(config.SITES))
    p_aim.add_argument("--date", required=True, type=date.fromisoformat)
    p_aim.add_argument("--label", default=None, help="distinguishes multiple same-day flights in the output filename, e.g. a motor designation like J270")
    p_aim.add_argument("--out", default=None)
    p_aim.add_argument("--to-kml", action="store_true", help="also write the standard flight KML (flight_kml.py) under real_flights/tracks/<date>/")
    p_aim.add_argument("--name", default=None, help="rocket name for the KML file name (asked for if missing)")
    p_aim.add_argument("--motor", default=None, help="motor for the KML file name, e.g. K1103X (asked for if missing; either it or --name may be blank)")
    p_aim.add_argument("--kml-out", default=None, help="explicit KML path (default real_flights/tracks/<date>/<HHMM>_<rocket>.kml)")
    p_aim.add_argument("--analysis", action="store_true", help="also write the fix-by-fix descent analysis (flight_analysis.py) under real_flights/analysis/")

    p_fluctus = sub.add_parser("fluctus", help="Fluctus Blackbox (.fbb) export -- barometer-only reconstruction (this altimeter's ascent-phase GPS never gets a real 3D lock); rail/landing GPS come from the file's own real fixes near its Launch/Touchdown tags, not hand pins")
    p_fluctus.add_argument("fbb_path")
    p_fluctus.add_argument("--site", required=True, choices=list(config.SITES))
    p_fluctus.add_argument("--date", required=True, type=date.fromisoformat)
    p_fluctus.add_argument("--launch-time-local", required=True, help="HH:MM or HH:MM:SS -- real reported liftoff time; the .fbb header's own timestamp is unreliable (confirmed wrong against this pipeline's first real flight)")
    p_fluctus.add_argument("--label", default=None, help="distinguishes multiple same-day flights in the output filename, e.g. a motor designation like J270")
    p_fluctus.add_argument("--out", default=None)
    p_fluctus.add_argument("--to-kml", action="store_true", help="also write the standard flight KML (flight_kml.py) under real_flights/tracks/<date>/")
    p_fluctus.add_argument("--name", default=None, help="rocket name for the KML file name (asked for if missing)")
    p_fluctus.add_argument("--motor", default=None, help="motor for the KML file name, e.g. K1103X (asked for if missing; either it or --name may be blank)")
    p_fluctus.add_argument("--kml-out", default=None, help="explicit KML path (default real_flights/tracks/<date>/<HHMM>_<rocket>.kml)")

    p_nmea = sub.add_parser("nmea", help="Raw NMEA 0183 GPS log (GGA+RMC, e.g. a GPS tracker's .TXT dump) -- full boost+descent reconstruction from GPS; altitude is GPS, not baro")
    p_nmea.add_argument("nmea_path")
    p_nmea.add_argument("--site", required=True, choices=list(config.SITES))
    p_nmea.add_argument("--date", required=True, type=date.fromisoformat)
    p_nmea.add_argument("--flight-start-after", default=None, help="HH:MM[:SS] local -- only if the log holds more than one flight or the auto window is wrong")
    p_nmea.add_argument("--flight-end-before", default=None, help="HH:MM[:SS] local")
    p_nmea.add_argument("--baro-xlsx", default=None, help="Eggtimer workbook with baro altitude for the same flight. Used for apogee/altitudes when GPS misses apogee (lost lock under boost)")
    p_nmea.add_argument("--baro-board", choices=["proton", "quasar"], default="proton", help="which Eggtimer sheet in --baro-xlsx is primary (the other, if present, is reported as a cross-check)")
    p_nmea.add_argument("--label", default=None, help="distinguishes multiple same-day flights in the output filename, e.g. a motor designation like J270")
    p_nmea.add_argument("--out", default=None)
    p_nmea.add_argument("--to-kml", action="store_true", help="also write the standard flight KML (flight_kml.py) under real_flights/tracks/<date>/")
    p_nmea.add_argument("--name", default=None, help="rocket name for the KML file name (asked for if missing)")
    p_nmea.add_argument("--motor", default=None, help="motor for the KML file name, e.g. K1103X (asked for if missing; either it or --name may be blank)")
    p_nmea.add_argument("--kml-out", default=None, help="explicit KML path (default real_flights/tracks/<date>/<HHMM>_<rocket>.kml)")
    p_nmea.add_argument("--analysis", action="store_true", help="also write the fix-by-fix descent analysis (flight_analysis.py) under real_flights/analysis/")

    p_kml = sub.add_parser("kml", help="Standard flight KML (flight_kml.py, written by --to-kml): the published source -- same summary/analysis as from the raw logs")
    p_kml.add_argument("kml_path")
    p_kml.add_argument("--site", required=True, choices=list(config.SITES))
    p_kml.add_argument("--date", required=True, type=date.fromisoformat)
    p_kml.add_argument("--label", default=None)
    p_kml.add_argument("--out", default=None)
    p_kml.add_argument("--analysis", action="store_true", help="also write the fix-by-fix descent analysis next to the summary")

    p_manual = sub.add_parser("manual", help="Headline facts only (apogee altitude/launch time/landing GPS, optionally rail GPS + a known/reused descent config) -- no track at all; a placeholder record until a real tracker log is available")
    p_manual.add_argument("--site", required=True, choices=list(config.SITES))
    p_manual.add_argument("--date", required=True, type=date.fromisoformat)
    p_manual.add_argument("--apogee-ft", required=True, type=float)
    p_manual.add_argument("--launch-time-local", required=True, help="HH:MM or HH:MM:SS")
    p_manual.add_argument("--landing-lat", required=True, type=float)
    p_manual.add_argument("--landing-lon", required=True, type=float)
    p_manual.add_argument("--rail-lat", type=float, default=None)
    p_manual.add_argument("--rail-lon", type=float, default=None)
    p_manual.add_argument("--deploy", choices=["single", "dual"], default=None, help="only meaningful together with --rate-fps -- unlocks an estimated apogee position/predicted landing")
    p_manual.add_argument("--rate-fps", type=float, nargs="+", default=None, help="one value for --deploy single, two (drogue main) for --deploy dual")
    p_manual.add_argument("--main-deploy-alt-ft", type=float, default=None, help="required with --deploy dual")
    p_manual.add_argument("--reused-from", default=None, help='e.g. "apache_pass 2026-07-04" -- labels --rate-fps/--main-deploy-alt-ft as coming from a previous flight of the same rocket, not this one\'s own track')
    p_manual.add_argument("--label", default=None, help="distinguishes multiple same-day flights in the output filename, e.g. a flier's callsign")
    p_manual.add_argument("--out", default=None)


    def link_kml(out_path, summary, kml_path):
        """Records the flight's standard KML in its summary (track_kml, a path
        relative to the summary's folder) so the app can link to it, then
        rewrites the summary."""
        summary["track_kml"] = Path(os.path.relpath(kml_path, os.path.dirname(os.path.abspath(out_path)))).as_posix()
        write_summary(out_path, summary)
        print(f"standard KML -> {kml_path}")

    def maybe_write_analysis(args, out_path, summary, gps, alt_of, altitude_source):
        if not getattr(args, "analysis", False):
            return
        import flight_analysis
        ap = find_apogee_index(gps)
        descent = gps[ap:]
        a = flight_analysis.build_analysis(args.site, args.date, getattr(args, "label", None), descent, alt_of, summary, altitude_source)
        path = flight_analysis.write_analysis(out_path, a)
        print(f"analysis: {len(a['track'])} fixes, {a['band_ft']:.0f} ft bands -> {path}")
        for ph in a["smoothing"]["phases"]:
            d = ph["detection"]
            print(f"  {ph['name']:7s} {ph['top_ft']}-{ph['bottom_ft']} ft: "
                  + (f"{d['motion']} at {d['period_s']} s, p={d['p_value']}, {d['peak_ratio']}x background" if d.get("period_s") else "")
                  + ("" if d["significant"] else f"  -> not smoothed ({d.get('reason')})"))
        for k, v in a["variants"].items():
            st = v["stats"]
            print(f"  {k:8s} bands {len(v['bands'])}, worst {st['worst_band_mph']} mph, sum of band deltas {st['sum_band_delta_ft']} ft, "
                  f"band-to-band delta correlation {st['band_delta_lag1_corr']:+.2f}"
                  + "".join(f"; {p['name']}: {p['oscillation_power_left_pct']}% osc. power left near T, {p['power_left_6_100_pct']}% over 6-100 s, {p['removed_rms_ft']} ft RMS removed, window {p['window_s']} s / {p['window_ft']} ft"
                            for p in v["phases"] if p["applied"]))
    args = parser.parse_args()
    import flight_kml_convert as fkc

    out_path = out_path_for(args.site, args.date, args.out, getattr(args, "label", None))

    if args.tracker == "deluxe":
        samples, ground_baseline = load_deluxe_tracker_csv(args.csv_path, args.flight_start_after, tuple(args.baseline_window))
        extras = {}
        summary = analyze(args.site, args.date, samples, ground_baseline, extras=extras)
        write_summary(out_path, summary)
        if args.to_kml:
            fk = fkc.kml_from_gps_full(args.site, args.date, samples, ground_baseline, summary, kml_rocket_name(args), extras,
                                       "Deluxe tracker (GPS)", "tracker AGL")
            link_kml(out_path, summary, write_flight_kml_file(fk, args.kml_out))
        maybe_write_analysis(args, out_path, summary, samples, lambda x: x.agl_ft - ground_baseline, "GPS (tracker AGL minus pad baseline)")
        headline = summary["delta_from_predictions"]["self_simulated_boost_adjusted"]
        print(f"apogee {summary['apogee']['altitude_agl_ft']}ft, "
              f"landing {summary['landing']['offset_from_pad_ft']['dist']}ft from pad, "
              f"boost-adjusted error {headline['ft']}ft ({headline['pct_of_descent_drift']}% of actual descent drift)")
    elif args.tracker == "aim_xtra":
        samples, ground_baseline = load_aim_xtra_csv(args.csv_path)
        extras = {}
        summary = analyze(args.site, args.date, samples, ground_baseline, extras=extras)
        write_summary(out_path, summary)
        if args.to_kml:
            fk = fkc.kml_from_gps_full(args.site, args.date, samples, ground_baseline, summary, kml_rocket_name(args), extras,
                                       "AIM XTRA (GPS + baro)", "AIM XTRA AGL")
            link_kml(out_path, summary, write_flight_kml_file(fk, args.kml_out))
        maybe_write_analysis(args, out_path, summary, samples, lambda x: x.agl_ft - ground_baseline, "AIM XTRA altitude AGL")
        headline = summary["delta_from_predictions"]["self_simulated_boost_adjusted"]
        print(f"apogee {summary['apogee']['altitude_agl_ft']}ft, "
              f"landing {summary['landing']['offset_from_pad_ft']['dist']}ft from pad, "
              f"boost-adjusted error {headline['ft']}ft ({headline['pct_of_descent_drift']}% of actual descent drift)")
    elif args.tracker == "nmea" and args.baro_xlsx:
        gps, _, info = load_nmea(args.nmea_path, args.flight_start_after, args.flight_end_before)
        if gps[0].t.date() != args.date:
            raise SystemExit(f"--date {args.date} doesn't match the log's own date {gps[0].t.date()} (local)")
        lift = next(x for x in gps if x.t.strftime("%H:%M:%S") >= info["liftoff_local"])
        baro, binfo = load_eggtimer_xlsx(args.baro_xlsx, lift.t, args.baro_board)
        other = "quasar" if args.baro_board == "proton" else "proton"
        try:
            _, oinfo = load_eggtimer_xlsx(args.baro_xlsx, lift.t, other)
            cross = {"board": other, "apogee_ft": oinfo["apogee_ft"], "apogee_T_s": oinfo["apogee_T_s"]}
        except KeyError:
            cross = None
        extras = {}
        summary = summarize_gps_baro(args.site, args.date, gps, info, baro, binfo, args.baro_board, cross, extras)
        write_summary(out_path, summary)
        maybe_write_analysis(args, out_path, summary, gps, lambda x: binfo["alt_at"](x.t), f"baro ({args.baro_board})")
        if args.to_kml:
            fk = kml_from_gps_baro(args.site, args.date, gps, info, binfo, args.baro_board, cross, summary, kml_rocket_name(args), extras)
            link_kml(out_path, summary, write_flight_kml_file(fk, args.kml_out))
        a_ = summary["source_data"]["anchor"]
        align = summary["source_data"]["baro_clock"]
        headline = summary["delta_from_predictions"]["self_simulated_boost_adjusted"]
        print(f"apogee {summary['apogee']['altitude_agl_ft']}ft (baro {args.baro_board}), anchor {a_['time_local']} "
              f"at {a_['baro_agl_ft']:.0f}ft baro / {a_['gps_agl_ft']:.0f}ft GPS, best rate-match clock shift {align['best_rate_match_shift_s']}s (not applied), "
              f"landing {summary['landing']['offset_from_pad_ft']['dist']}ft from pad, "
              f"boost-adjusted error {headline['ft']}ft ({headline['pct_of_descent_drift']}% of actual descent drift)")
    elif args.tracker == "kml":
        import flight_kml
        fk = flight_kml.read_flight_kml(args.kml_path)
        summary, samples, alt_of = fkc.summary_from_kml(fk, args.site, args.date)
        link_kml(out_path, summary, os.path.abspath(args.kml_path))
        if alt_of is not None:
            maybe_write_analysis(args, out_path, summary, samples, alt_of, fk.meta.get("altitude_source") or fk.meta.get("agl_source", "baro"))
        d = summary["delta_from_predictions"].get("self_simulated_boost_adjusted") or {}
        print(f"from KML ({fk.meta['summary_method']}): apogee {summary['apogee']['altitude_agl_ft']}ft, "
              f"landing {summary['landing']['offset_from_pad_ft']['dist']}ft from pad"
              + (f", boost-adjusted error {d['ft']}ft ({d['pct_of_descent_drift']}% of actual descent drift)" if d else ""))
    elif args.tracker == "nmea":
        samples, ground_baseline, info = load_nmea(args.nmea_path, args.flight_start_after, args.flight_end_before)
        if samples[0].t.date() != args.date:
            raise SystemExit(f"--date {args.date} doesn't match the log's own date {samples[0].t.date()} (local)")
        extras = {}
        summary, samples, ground_baseline, agl_source, recorder = analyze_nmea(args.site, args.date, args.nmea_path, samples, ground_baseline, info, extras)
        write_summary(out_path, summary)
        if args.to_kml:
            fk = fkc.kml_from_gps_full(args.site, args.date, samples, ground_baseline, summary, kml_rocket_name(args), extras,
                                       recorder, agl_source)
            link_kml(out_path, summary, write_flight_kml_file(fk, args.kml_out))
        maybe_write_analysis(args, out_path, summary, samples, lambda x: x.agl_ft - ground_baseline, agl_source)
        headline = summary["delta_from_predictions"]["self_simulated_boost_adjusted"]
        print(f"apogee {summary['apogee']['altitude_agl_ft']}ft ({agl_source}), "
              f"landing {summary['landing']['offset_from_pad_ft']['dist']}ft from pad, "
              f"boost-adjusted error {headline['ft']}ft ({headline['pct_of_descent_drift']}% of actual descent drift)")
    elif args.tracker == "blueraven":
        samples = load_blueraven_lr_csv(args.lr_csv_path)
        extras = {}
        summary = analyze_no_gps(args.site, args.date, samples, args.rail_lat, args.rail_lon, args.landing_lat, args.landing_lon, extras=extras)
        write_summary(out_path, summary)
        if args.to_kml:
            fk = fkc.kml_from_no_gps(args.site, args.date, samples, (args.rail_lat, args.rail_lon), (args.landing_lat, args.landing_lon),
                                     summary, kml_rocket_name(args), extras, args.recorder)
            link_kml(out_path, summary, write_flight_kml_file(fk, args.kml_out))
        apogee = summary["apogee"]
        print(f"apogee {summary['apogee']['altitude_agl_ft']}ft, "
              f"landing {summary['landing']['offset_from_pad_ft']['dist']}ft from pad, "
              f"estimated boost angle {apogee['boost_angle_from_vertical_deg']} deg off vertical "
              f"(estimated apogee offset {apogee['offset_from_pad_ft']['dist']}ft -- no GPS on this flight, "
              f"see apogee.position_estimation_note; no self-simulated accuracy figure, "
              f"see delta_from_predictions -- only the T-0 model-forecast comparisons are independent scoring here)")
    elif args.tracker == "fluctus":
        (samples, ground_baseline, rail_lat, rail_lon, landing_lat, landing_lon,
         anchor_t, anchor_agl_ft, anchor_lat, anchor_lon) = load_fluctus_fbb(args.fbb_path, args.launch_time_local, args.date, extras=(fx := {}))
        extras = {}
        summary = analyze_partial_gps(args.site, args.date, samples, rail_lat, rail_lon, landing_lat, landing_lon,
                                       anchor_t, anchor_agl_ft, anchor_lat, anchor_lon,
                                       landing_note="This altimeter's own real GPS fix closest to its firmware-tagged Touchdown event "
                                                    "(10 satellites, matching the barometer's own return to ~ground level) -- not a hand-recorded pin.",
                                       extras=extras)
        write_summary(out_path, summary)
        if args.to_kml:
            fk = fkc.kml_from_fluctus(args.site, args.date, samples, ground_baseline, (rail_lat, rail_lon), (landing_lat, landing_lon),
                                      (anchor_t, anchor_agl_ft, anchor_lat, anchor_lon), summary, kml_rocket_name(args), extras, fx)
            link_kml(out_path, summary, write_flight_kml_file(fk, args.kml_out))
        apogee = summary["apogee"]
        headline = summary["delta_from_predictions"]["self_simulated_boost_adjusted"]
        print(f"apogee {summary['apogee']['altitude_agl_ft']}ft, "
              f"landing {summary['landing']['offset_from_pad_ft']['dist']}ft from pad, "
              f"estimated boost angle {apogee['boost_angle_from_vertical_deg']} deg off vertical "
              f"(estimated apogee offset {apogee['offset_from_pad_ft']['dist']}ft, backsolved from a real GPS fix "
              f"partway down the drogue descent, not the far-away landing point -- see apogee.position_estimation_note; "
              f"boost-adjusted error {headline['ft']}ft ({headline['pct_of_descent_drift']}% of actual descent drift))")
    else:
        rate_fps = None
        if args.rate_fps is not None:
            rate_fps = args.rate_fps[0] if args.deploy == "single" else tuple(args.rate_fps)
        summary = analyze_manual(args.site, args.date, args.apogee_ft, args.launch_time_local,
                                  args.landing_lat, args.landing_lon, args.rail_lat, args.rail_lon,
                                  args.deploy, rate_fps, args.main_deploy_alt_ft, args.reused_from)
        write_summary(out_path, summary)
        print(f"apogee {summary['apogee']['altitude_agl_ft']}ft, "
              f"landing {summary['landing']['offset_from_pad_ft']['dist']}ft from pad -- {summary['data_completeness']}")
    print(f"-> {out_path}")

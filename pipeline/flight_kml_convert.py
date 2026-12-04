"""Tracker logs -> standard flight KML (flight_kml.py) and back.

One converter per analysis path in analyze_real_flight.py. Each KML carries
exactly the inputs that path needs, so `analyze_real_flight.py kml` rebuilds
the summary and analysis from the published file alone:

  summary_method      analysis path              track             analysis inputs
  gps_full            analyze()                  GPS fixes         the same fixes (+ tracker AGL, speeds)
  gps_baro_partial    analyze_partial_gps()      GPS fixes         full-rate baro series (Eggtimer)
  fluctus_partial     analyze_partial_gps()      GPS fixes         1 Hz baro series + rail/landing/anchor fixes
  no_gps              analyze_no_gps()           none              1 Hz baro series + hand rail/landing pins

Every KML also carries the flight's descent sim as a second, derived track.
Text is terse data lines (user, 2026-12-04): readers got the file from
splashcast and know the mapping. Distances are from the rail.
"""

from __future__ import annotations

import math
from datetime import date, datetime, timedelta
from pathlib import Path

import config
import flight_kml as fkml
import splash_zones as sz

EVENT_GAP_S = 10.0  # GPS gaps this long get lost/regained events (every gap > flight_kml.GAP_S breaks the track)
KML_RAIL_S = 10.0  # seconds of rail fixes kept before liftoff (launch position)
COMPASS_16 = ["N", "NNE", "NE", "ENE", "E", "ESE", "SE", "SSE", "S", "SSW", "SW", "WSW", "W", "WNW", "NW", "NNW"]


def _arf():
    import analyze_real_flight as arf  # late: analyze_real_flight imports this module from its CLI
    return arf


def rocket_name(args) -> tuple[str | None, str | None]:
    """(rocket, motor) from --name / --motor, asked for when missing; either may
    be left blank, not both. User-defined per flight: drag races fly the same
    kit side by side, and the motor tells them apart as often as the name."""
    def ask(flag, prompt):
        v = getattr(args, flag, None)
        if v is None:
            try:
                v = input(prompt).strip()
            except EOFError:
                v = ""
        return v or None
    rocket = ask("name", "Rocket name (e.g. 98mm Alien Interceptor; Enter to skip): ")
    motor = ask("motor", "Motor (e.g. K1103X; Enter to skip): ")
    if not (rocket or motor):
        raise SystemExit("--to-kml needs a rocket name (--name) or a motor (--motor)")
    return rocket, motor


def _title(name, t):
    rocket, motor = name
    return " \u00b7 ".join([n for n in (rocket, motor) if n] + [t.strftime("%H:%M")])


# --- shared text --------------------------------------------------------------

def _latlon(site, off):
    dlat, dlon = sz.ft_to_dlatlon(off["x"], off["y"], site["lat"])
    return site["lat"] + dlat, site["lon"] + dlon


def _polar(rail, off):
    x, y = off["x"] - rail["x"], off["y"] - rail["y"]
    return math.hypot(x, y), (math.degrees(math.atan2(x, y)) + 360) % 360


def _polar_txt(rail, off):
    d, brg = _polar(rail, off)
    return f"{d:,.0f} ft {brg:03.0f}° {COMPASS_16[round(brg / 22.5) % 16]}"


def _t(target_date, hms):
    fmt = "%H:%M:%S.%f" if "." in hms else "%H:%M:%S"
    return datetime.combine(target_date, datetime.strptime(hms, fmt).time())


def _text(summary, apogee_src, landing_src, extras, track_alt):
    """(document lines, sim-path lines) for one flight."""
    rail = summary["launch"]["offset_from_pad_ft"]
    land = summary["landing"]["offset_from_pad_ft"]
    md = summary.get("main_deploy") or {}
    rates = summary["descent_rates_ground_equivalent_fps"]
    ap = summary["apogee"]
    lines = [f"Launch {summary['launch']['time_local'][:8]}",
             f"Apogee {ap['altitude_agl_ft']:,.0f} ft ({apogee_src})",
             f"Drogue {rates['drogue']['mean']:.0f} fps · main {md.get('altitude_agl_ft', 0):,.0f} ft, {rates['main']['mean']:.0f} fps",
             f"Landing ({landing_src}): {_polar_txt(rail, land)} from rail"]
    sim = []
    pred = summary.get("predicted_landing_offset_from_pad_ft")
    if pred:
        d_real, b_real = _polar(rail, land)
        d_sim, b_sim = _polar(rail, pred)
        dd, dbrg = d_real - d_sim, ((b_real - b_sim + 540) % 360) - 180
        apart = math.hypot(land["x"] - pred["x"], land["y"] - pred["y"])
        sim = [f"Sim landing: {_polar_txt(rail, pred)} from rail"]
        if (extras or {}).get("sim_start", "").startswith("estimated apogee, solved"):
            sim.append("Sim is solved to land on the landing pin (no GPS): not an independent prediction")
        else:
            sim.append(f"Δ {apart:,.0f} ft apart: {abs(dd):,.0f} ft {'farther' if dd >= 0 else 'closer'}, "
                       f"{abs(dbrg):.0f}° {'cw' if dbrg > 0 else 'ccw'}")
        if extras and extras.get("sim_start"):
            sim.append(f"Sim starts at the {extras['sim_start']}. Ascent not simulated.")
    return lines + sim + [f"Track altitude: {track_alt}"], sim


def _sim_paths(site, summary, extras):
    if not (extras and extras.get("sim_path")):
        return []
    md = summary.get("main_deploy") or {}
    rates = summary["descent_rates_ground_equivalent_fps"]
    t_ap = extras["sim_apogee_t"]
    pts = [(t_ap + timedelta(seconds=ts), *_latlon(site, {"x": x, "y": y}), h) for ts, h, x, y in extras["sim_path"]]
    _, sim_lines = _text(summary, "", "", extras, "")
    desc = [f"Apogee {summary['apogee']['altitude_agl_ft']:,.0f} ft: {extras.get('sim_start', 'apogee')}",
            f"Drogue {rates['drogue']['mean']:.0f} fps, main {md.get('altitude_agl_ft', 0):,.0f} ft at {rates['main']['mean']:.0f} fps",
            f"Wind: {extras['sim_wind']}"] + [l for l in sim_lines if not l.startswith("Sim starts")]
    return [fkml.SimPath(name="Sim (HRRR analysis)", description="\n".join(desc), points=pts)]


def _meta(site_id, target_date, name, launch_t, landing_t, method, recorders, extra):
    site = config.SITES[site_id]
    m = {"format": fkml.FORMAT, "site_id": site_id, "date": target_date.isoformat(),
         "launch_local": launch_t.strftime("%H:%M:%S"), "landing_local": landing_t.strftime("%H:%M:%S"),
         "timezone": config.SITE_TZ, "rocket_name": name[0], "motor": name[1], "site_elev_ft": round(site["elev_m"] * fkml.FT_PER_M, 1),
         "recorders": recorders, "summary_method": method,
         "trimmed": f"rail ({KML_RAIL_S:.0f} s) to landing", "converter": "analyze_real_flight.py --to-kml"}
    m.update(extra)
    return m


def _baro_series(samples, t0):
    """1 Hz analysis samples (baro AGL) as (seconds after launch, AGL ft)."""
    return [(round((x.t - t0).total_seconds(), 3), x.agl_ft) for x in samples]


def _samples_from_baro(series, t0):
    FS = _arf().FlightSample
    return [FS(t=t0 + timedelta(seconds=T), agl_ft=a, lat=0.0, lon=0.0) for T, a in series]


def _gps_events(fixes, agl_of, launch_t, apogee_t, ascent_note):
    """GPS lost/regained events at every track break."""
    ev = []
    segs = fkml.segments(fixes)
    for s_prev, s_next in zip(segs, segs[1:]):
        a, b = s_prev[-1], s_next[0]
        gap = (b.t - a.t).total_seconds()
        if gap < EVENT_GAP_S:  # still a track break, just not worth an event
            continue
        if a.t < apogee_t and b.t > apogee_t:
            why = ascent_note or "spans apogee"
        else:
            why = "ascent" if b.t <= apogee_t else "descent"
        ev.append(fkml.Event(a.t, "gps_lost", a.lat, a.lon, agl_of(a), "gps", f"{gap:.0f} s gap ({why})"))
        ev.append(fkml.Event(b.t, "gps_regained", b.lat, b.lon, agl_of(b), "gps", f"after {gap:.0f} s"))
    return ev


def _main_event(summary, target_date, fixes, src="baro"):
    md = summary.get("main_deploy") or {}
    if not md.get("time_local"):
        return []
    t_md = _t(target_date, md["time_local"])
    if fixes:
        near = min(fixes, key=lambda f: abs((f.t - t_md).total_seconds()))
        return [fkml.Event(t_md, "main", near.lat, near.lon, md["altitude_agl_ft"], src,
                           f"rate change; position from fix {abs((near.t - t_md).total_seconds()):.1f} s away")]
    return []


# --- gps_full: analyze(), every fix carries position (Deluxe, AIM XTRA) -------

def kml_from_gps_full(site_id, target_date, samples, baseline, summary, name, extras, recorder, agl_source):
    """Fixes trimmed to KML_RAIL_S before liftoff -> the last fix (the tracker
    log ends at or just above the ground; analyze() extrapolates touchdown).
    The analysis samples are these same fixes."""
    site = config.SITES[site_id]
    launch_t = _t(target_date, summary["launch"]["time_local"])
    tod = lambda t: datetime.combine(target_date, t.time())  # some loaders carry no date
    kept = [x for x in samples if tod(x.t) >= launch_t - timedelta(seconds=KML_RAIL_S)]
    fixes = [fkml.Fix(t=tod(x.t), lat=x.lat, lon=x.lon, agl_ft=x.agl_ft - baseline, sats=x.sats, hdop=x.hdop,
                      horz_speed_fps=x.horzv_fps if x.horzv_fps or x.heading_deg else None,
                      heading_deg=x.heading_deg if x.horzv_fps or x.heading_deg else None, vert_speed_fps=x.vertv_fps)
             for x in kept]
    ap = summary["apogee"]
    ap_t = _t(target_date, ap["time_local"])
    agl = lambda f: f.agl_ft
    ev = [fkml.Event(launch_t, "launch", fixes[0].lat, fixes[0].lon, 0.0, "gps", "GPS")]
    ev += _gps_events(fixes, agl, launch_t, ap_t, None)
    a_lat, a_lon = _latlon(site, ap["offset_from_pad_ft"])
    rail = summary["launch"]["offset_from_pad_ft"]
    ev.append(fkml.Event(ap_t, "apogee", a_lat, a_lon, ap["altitude_agl_ft"], "gps", f"GPS; {_polar_txt(rail, ap['offset_from_pad_ft'])} from rail"))
    ev += _main_event(summary, target_date, fixes, src="gps")
    land = summary["landing"]
    land_t = fixes[-1].t
    ev.append(fkml.Event(land_t, "landing", land["lat"], land["lon"], 0.0, "gps",
                         f"last fix projected to the ground; {_polar_txt(rail, land['offset_from_pad_ft'])} from rail"))
    lines, _ = _text(summary, f"GPS, {agl_source}", "GPS", extras, f"{agl_source} + site elevation")
    meta = _meta(site_id, target_date, name, launch_t, land_t, "gps_full", [recorder],
                 {"title": _title(name, launch_t), "description": "\n".join(lines),
                  "agl_source": agl_source, "agl_baseline_ft": round(baseline, 3)})
    return fkml.FlightKML(meta=meta, fixes=fixes, events=ev, sim_paths=_sim_paths(site, summary, extras))


def summary_gps_full(fk, site_id, target_date, extras=None):
    m = fk.meta
    launch_t = _t(target_date, m["launch_local"])
    FS, base = _arf().FlightSample, m["agl_baseline_ft"]
    samples = [FS(t=f.t, agl_ft=f.agl_ft + base, lat=f.lat, lon=f.lon, horzv_fps=f.horz_speed_fps or 0.0,
                  heading_deg=f.heading_deg or 0.0, vertv_fps=f.vert_speed_fps, sats=f.sats, hdop=f.hdop) for f in fk.fixes]
    return _arf().analyze(site_id, target_date, samples, base, extras=extras), samples, (lambda x: x.agl_ft - base)


# --- fluctus_partial: analyze_partial_gps() from a Fluctus .fbb ----------------

def kml_from_fluctus(site_id, target_date, samples, baseline, rail, landing, anchor, summary, name, extras, fx):
    site = config.SITES[site_id]
    launch_t, land_t = fx["launch_t"], fx["landing_t"]
    # Fixes between liftoff and the sim anchor (the loader's first fix whose
    # GPS altitude caught up with baro) are dropped: on the ascent GPS altitude
    # sits frozen at the pad while baro climbs and positions jump, and just
    # after the apogee gap altitude is still thousands of feet off. The rail
    # fix stays (on the pad, 10 sats).
    raw = fx["gps_fixes"]
    keep = [raw[0]] + [f for f in raw[1:] if f["t"] >= anchor[0] - timedelta(milliseconds=500)]
    dropped = len(raw) - len(keep)
    fixes = [fkml.Fix(t=f["t"], lat=f["lat"], lon=f["lon"], gps_alt_msl_ft=f["gps_alt_msl_ft"], baro_agl_ft=round(f["baro_agl_ft"] - baseline, 2))
             for f in keep]
    ap = summary["apogee"]
    ap_t = _t(target_date, ap["time_local"])
    agl = lambda f: f.baro_agl_ft
    rail_off = summary["launch"]["offset_from_pad_ft"]
    ev = [fkml.Event(launch_t, "launch", rail[0], rail[1], 0.0, "firmware", "Fluctus Launch tag; position from the last pad fix")]
    for e in _gps_events(fixes, agl, launch_t, ap_t, "no 3D lock until the sim anchor"):
        if e.type == "gps_regained" and abs((e.t - anchor[0]).total_seconds()) < 0.5:
            e.comment = "first locked descent fix (sim anchor)"
        ev.append(e)
    a_lat, a_lon = _latlon(site, ap["offset_from_pad_ft"])
    ev.append(fkml.Event(ap_t, "apogee", a_lat, a_lon, ap["altitude_agl_ft"], "estimated",
                         f"baro. Position back-solved from the {anchor[0].strftime('%H:%M:%S')} fix; {_polar_txt(rail_off, ap['offset_from_pad_ft'])} from rail"))
    ev += _main_event(summary, target_date, fixes)
    ev.append(fkml.Event(land_t, "landing", landing[0], landing[1], 0.0, "firmware",
                         f"Fluctus Touchdown tag, nearest fix; {_polar_txt(rail_off, summary['landing']['offset_from_pad_ft'])} from rail"))
    lines, _ = _text(summary, "baro, position estimated", "GPS", extras, "baro AGL + site elevation")
    meta = _meta(site_id, target_date, name, launch_t, land_t, "fluctus_partial", ["Fluctus (baro + GPS)"],
                 {"title": _title(name, launch_t), "description": "\n".join(lines),
                  "gps_fixes_dropped": f"{dropped} between liftoff and the sim anchor (no 3D lock)",
                  "agl_baseline_ft": round(baseline, 3), "fluctus_launch_local": launch_t.strftime("%H:%M:%S.%f"),
                  "rail": list(rail), "landing": list(landing),
                  "anchor": {"t": anchor[0].strftime("%H:%M:%S.%f"), "agl_ft": anchor[1], "lat": anchor[2], "lon": anchor[3]}})
    return fkml.FlightKML(meta=meta, fixes=fixes, events=ev, baro_series=_baro_series(samples, launch_t), sim_paths=_sim_paths(site, summary, extras))


FLUCTUS_LANDING_NOTE = ("This altimeter's own real GPS fix closest to its firmware-tagged Touchdown event "
                        "(10 satellites, matching the barometer's own return to ~ground level) -- not a hand-recorded pin.")


def summary_fluctus(fk, site_id, target_date, extras=None):
    m = fk.meta
    samples = _samples_from_baro(fk.baro_series, _t(target_date, m["fluctus_launch_local"]))
    a = m["anchor"]
    s = _arf().analyze_partial_gps(site_id, target_date, samples, *m["rail"], *m["landing"], _t(target_date, a["t"]), a["agl_ft"], a["lat"], a["lon"],
                                   landing_note=FLUCTUS_LANDING_NOTE, extras=extras)
    return s, samples, None


# --- no_gps: analyze_no_gps() (BlueRaven), hand-pinned rail and landing ------

def kml_from_no_gps(site_id, target_date, samples, rail, landing, summary, name, extras, recorder):
    site = config.SITES[site_id]
    launch_t = _t(target_date, summary["launch"]["time_local"])
    ap = summary["apogee"]
    ap_t = _t(target_date, ap["time_local"])
    tod = lambda t: datetime.combine(target_date, t.time())
    samples = [s_ for s_ in samples]
    t0 = tod(samples[0].t)
    land_t = _landing_from_baro(samples, ap_t, tod)
    rail_off = summary["launch"]["offset_from_pad_ft"]
    a_lat, a_lon = _latlon(site, ap["offset_from_pad_ft"])
    ev = [fkml.Event(launch_t, "launch", rail[0], rail[1], 0.0, "hand", "rail pin (hand); time from baro"),
          fkml.Event(ap_t, "apogee", a_lat, a_lon, ap["altitude_agl_ft"], "estimated",
                     f"baro. Position solved so the sim lands on the landing pin; {_polar_txt(rail_off, ap['offset_from_pad_ft'])} from rail"),
          fkml.Event(land_t, "landing", landing[0], landing[1], 0.0, "hand",
                     f"landing pin (hand); time from baro; {_polar_txt(rail_off, summary['landing']['offset_from_pad_ft'])} from rail")]
    md = summary.get("main_deploy") or {}
    if md.get("time_local"):
        ev.append(fkml.Event(_t(target_date, md["time_local"]), "main", a_lat, a_lon, md["altitude_agl_ft"], "estimated",
                             "baro rate change; no position (shown at apogee)"))
    lines, _ = _text(summary, "baro, position estimated", "hand pin", extras, "no GPS track; sim only")
    meta = _meta(site_id, target_date, name, launch_t, land_t, "no_gps", [recorder],
                 {"title": _title(name, launch_t), "description": "\n".join(lines),
                  "rail": list(rail), "landing": list(landing), "series_t0_local": t0.strftime("%H:%M:%S.%f")})
    return fkml.FlightKML(meta=meta, fixes=[], events=ev, baro_series=_baro_series(samples, t0), sim_paths=_sim_paths(site, summary, extras))


def _landing_from_baro(samples, ap_t, tod):
    """First sample after apogee within 15 ft of the ground."""
    for x in samples:
        if tod(x.t) > ap_t and x.agl_ft < 15:
            return tod(x.t).replace(microsecond=0)
    return tod(samples[-1].t).replace(microsecond=0)


def summary_no_gps(fk, site_id, target_date, extras=None):
    m = fk.meta
    samples = _samples_from_baro(fk.baro_series, _t(target_date, m["series_t0_local"]))
    return _arf().analyze_no_gps(site_id, target_date, samples, *m["rail"], *m["landing"], extras=extras), samples, None


# --- gps_baro_partial (Pawhuska: NMEA + Eggtimer) -----------------------------

def kml_from_gps_baro(site_id, target_date, gps, info, binfo, board, cross, summary, name, extras=None):
    site = config.SITES[site_id]
    lift = next(x for x in gps if x.t.strftime("%H:%M:%S") >= info["liftoff_local"])
    landing = gps[-1]
    pad_msl = info["pad_gps_alt_msl_ft"]
    alt_at = binfo["alt_at"]
    baro_end = lift.t + timedelta(seconds=binfo["series"][-1][0])
    kept = [x for x in gps if lift.t - timedelta(seconds=KML_RAIL_S) <= x.t <= landing.t]
    fixes = [fkml.Fix(t=x.t, lat=x.lat, lon=x.lon, gps_alt_msl_ft=round(x.agl_ft + pad_msl, 2),
                      baro_agl_ft=round(alt_at(x.t), 2) if lift.t <= x.t <= baro_end else None,
                      sats=x.sats, hdop=x.hdop, horz_speed_fps=round(x.horzv_fps, 2), heading_deg=round(x.heading_deg, 1))
             for x in kept]
    agl = lambda f: f.baro_agl_ft if f.baro_agl_ft is not None else f.gps_alt_msl_ft - pad_msl
    ap_t = lift.t + timedelta(seconds=binfo["apogee_T_s"])
    anchor = summary["source_data"]["anchor"]
    rail = summary["launch"]["offset_from_pad_ft"]
    ev = [fkml.Event(lift.t, "launch", lift.lat, lift.lon, 0.0, "gps", "GPS")]
    for e in _gps_events(fixes, agl, lift.t, ap_t, f"boost, {info.get('boost_min_sats')} sats"):
        if e.type == "gps_regained" and e.t.strftime("%H:%M:%S") == anchor["time_local"]:
            e.comment = "first descent fix (sim anchor)"
        ev.append(e)
    ap = summary["apogee"]
    a_lat, a_lon = _latlon(site, ap["offset_from_pad_ft"])
    ev.append(fkml.Event(ap_t, "apogee", a_lat, a_lon, binfo["apogee_ft"], "estimated",
                         f"{board.capitalize()} baro" + (f"; {cross['board'].capitalize()} {cross['apogee_ft']:,.0f} ft" if cross else "")
                         + f". Position back-solved from the {anchor['time_local']} fix; {_polar_txt(rail, ap['offset_from_pad_ft'])} from rail"))
    ev += _main_event(summary, target_date, fixes)
    ev.append(fkml.Event(landing.t, "landing", landing.lat, landing.lon, 0.0, "gps",
                         f"GPS; {_polar_txt(rail, summary['landing']['offset_from_pad_ft'])} from rail"))
    apo_src = f"{board.capitalize()} baro" + (f"; {cross['board'].capitalize()} {cross['apogee_ft']:,.0f}" if cross else "") + ", position estimated"
    lines, _ = _text(summary, apo_src, "GPS", extras, "baro AGL + site elevation; GPS where no baro")
    meta = _meta(site_id, target_date, name, lift.t, landing.t, "gps_baro_partial", ["GPS (NMEA 0183)", f"Eggtimer {board.capitalize()}"],
                 {"title": _title(name, lift.t), "description": "\n".join(lines),
                  "pad_gps_alt_msl_ft": pad_msl, "baro_board": board, "baro_cross_check": cross, "gps_info": info})
    return fkml.FlightKML(meta=meta, fixes=fixes, events=ev, baro_series=binfo["series"], sim_paths=_sim_paths(site, summary, extras))


def gps_baro_inputs(fk):
    arf = _arf()
    m = fk.meta
    day = date.fromisoformat(m["date"])
    gps = [arf.FlightSample(t=f.t, agl_ft=f.gps_alt_msl_ft - m["pad_gps_alt_msl_ft"], lat=f.lat, lon=f.lon,
                            horzv_fps=f.horz_speed_fps or 0.0, heading_deg=f.heading_deg or 0.0, sats=f.sats, hdop=f.hdop)
           for f in fk.fixes]
    baro, binfo = arf.eggtimer_from_series(fk.baro_series, _t(day, m["launch_local"]), m["baro_board"])
    return gps, dict(m["gps_info"]), baro, binfo


def summary_gps_baro(fk, site_id, target_date, extras=None):
    gps, info, baro, binfo = gps_baro_inputs(fk)
    s = _arf().summarize_gps_baro(site_id, target_date, gps, info, baro, binfo, fk.meta["baro_board"], fk.meta.get("baro_cross_check"), extras)
    return s, gps, (lambda x: binfo["alt_at"](x.t))


SUMMARY_FROM = {"gps_full": summary_gps_full, "fluctus_partial": summary_fluctus, "no_gps": summary_no_gps,
                "gps_baro_partial": summary_gps_baro}


def summary_from_kml(fk, site_id, target_date, extras=None):
    """(summary, analysis samples or None, alt_of for the analysis) from a standard flight KML."""
    method = fk.meta.get("summary_method")
    if method not in SUMMARY_FROM:
        raise SystemExit(f"unknown summary_method {method!r}")
    return SUMMARY_FROM[method](fk, site_id, target_date, extras)


# --- writing ------------------------------------------------------------------

def write_file(fk, explicit_path=None) -> str:
    """real_flights/tracks/<date>/<HHMM>_<rocket>.kml (seconds added if a
    different flight already has that name), then the privacy check; a failed
    check stops the run."""
    m = fk.meta
    day = date.fromisoformat(m["date"])
    launch, landing = _t(day, m["launch_local"]), _t(day, m["landing_local"])
    if explicit_path:
        path = Path(explicit_path)
    else:
        d = config.SITE_DIR / "data" / m["site_id"] / "real_flights" / "tracks" / m["date"]
        d.mkdir(parents=True, exist_ok=True)
        path = d / fkml.file_name(launch, m["rocket_name"], motor=m.get("motor"))
        if path.exists() and fkml.read_flight_kml(str(path)).meta.get("launch_local") != m["launch_local"]:
            path = d / fkml.file_name(launch, m["rocket_name"], with_seconds=True, motor=m.get("motor"))
    fkml.write_flight_kml(str(path), fk)
    # landing_local is whole seconds; the last fix may sit up to 1 s past it
    problems = fkml.check_privacy(str(path), launch, landing + timedelta(seconds=1), rail_s=KML_RAIL_S + 1)
    if problems:
        raise SystemExit(f"privacy check failed for {path}: " + "; ".join(problems))
    return str(path)

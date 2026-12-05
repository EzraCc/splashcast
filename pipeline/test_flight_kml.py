"""Checks for flight_kml.py -- run with `python test_flight_kml.py` from inside
pipeline/ (plain asserts; pytest also picks it up).

Round trip (write -> read gives back the same fixes, events, metadata and baro
series), segment splitting at GPS gaps, and the privacy check catching fixes
outside rail -> landing, stray points (a home/base-station pin), file names,
serial numbers and caller-supplied names. If Pawhuska's raw logs are present
locally, the KML-driven summary must match the raw-log one.
"""

import os
import tempfile
import xml.etree.ElementTree as ET
from datetime import date, datetime, timedelta

import flight_kml as fk

T0 = datetime(2026, 9, 27, 10, 41, 40)
META = {"title": "Test rocket · 10:41", "description": "Synthetic flight.", "format": fk.FORMAT,
        "site_id": "pawhuska", "date": "2026-09-27", "launch_local": "10:41:40", "landing_local": "10:43:40",
        "timezone": "America/Chicago", "rocket_name": "Test rocket", "site_elev_ft": 1003.9,
        "pad_gps_alt_msl_ft": 980.2, "summary_method": "test", "gps_info": {"liftoff_local": "10:41:40", "n": 3}}


def _flight(gap_at=None):
    fixes = []
    for k in range(-5, 121):
        if gap_at is not None and gap_at <= k < gap_at + 8:
            continue
        alt = max(0.0, 3000 - abs(k - 30) * 50) if k >= 0 else 0.0
        fixes.append(fk.Fix(t=T0 + timedelta(seconds=k), lat=36.6764 + k * 1e-5, lon=-96.4061 + k * 2e-5,
                            gps_alt_msl_ft=980.2 + alt * 1.04, baro_agl_ft=alt if k >= 0 else None,
                            sats=20, hdop=0.6, horz_speed_fps=12.5, heading_deg=70.0))
    events = [fk.Event(T0, "launch", fixes[5].lat, fixes[5].lon, 0.0, "gps", "Liftoff."),
              fk.Event(T0 + timedelta(seconds=30), "apogee", 36.68, -96.40, 3000.0, "estimated", "Apogee (estimated position)."),
              fk.Event(T0 + timedelta(seconds=120), "landing", fixes[-1].lat, fixes[-1].lon, 0.0, "gps", "On the ground.")]
    sim = fk.SimPath(name="Sim (test)", description="Derived.",
                     points=[(T0 + timedelta(seconds=30 + k), 36.68 + k * 1e-5, -96.40, 3000.0 - k * 33.0) for k in range(91)])
    return fk.FlightKML(meta=dict(META), fixes=fixes, events=events, baro_series=[(0.0, 0.0), (0.05, 1.2), (30.0, 3000.0), (120.0, 0.0)],
                        sim_paths=[sim])


def _write(f):
    d = tempfile.mkdtemp()
    return fk.write_flight_kml(os.path.join(d, fk.file_name(T0, f.meta["rocket_name"])), f)


def test_file_name():
    assert fk.file_name(T0, "98mm Alien Interceptor") == "1041_98mm-alien-interceptor.kml"
    assert fk.file_name(T0, "Drag race #2!", with_seconds=True) == "104140_drag-race-2.kml"
    assert fk.file_name(T0, "98mm Alien Interceptor", motor="M1297W") == "1041_98mm-alien-interceptor_m1297w.kml"
    assert fk.file_name(T0, None, motor="K1103X") == "1041_k1103x.kml"
    try:
        fk.file_name(T0, None)
        raise AssertionError("no rocket and no motor must fail")
    except ValueError:
        pass


def test_round_trip():
    f = _flight()
    back = fk.read_flight_kml(_write(f))
    assert len(back.fixes) == len(f.fixes)
    for a, b in zip(f.fixes, back.fixes):
        assert a.t == b.t and abs(a.lat - b.lat) < 1e-8 and abs(a.lon - b.lon) < 1e-8
        assert abs(a.gps_alt_msl_ft - b.gps_alt_msl_ft) < 0.051
        assert (a.baro_agl_ft is None) == (b.baro_agl_ft is None)
        assert a.sats == b.sats and a.hdop == b.hdop
    assert [(e.t, e.type, e.source, e.comment) for e in f.events] == [(e.t, e.type, e.source, e.comment) for e in back.events]
    assert back.baro_series == f.baro_series
    for k, v in META.items():
        assert back.meta[k] == v, (k, back.meta[k], v)


def test_sim_path_is_drawn_but_not_read_as_fixes():
    path = _write(_flight())
    root = ET.parse(path).getroot()
    sims = [pm for pm in root.iter(f"{{{fk.KML_NS}}}Placemark") if pm.findtext(f"{{{fk.KML_NS}}}styleUrl") == "#sim"]
    assert len(sims) == 1
    tr = sims[0].find(f"{{{fk.GX_NS}}}Track")
    assert tr[0].text == "absolute" and len(tr.findall(f"{{{fk.GX_NS}}}coord")) == 91
    assert len(fk.read_flight_kml(path).fixes) == len(_flight().fixes)


def test_gap_splits_the_track():
    path = _write(_flight(gap_at=40))
    tracks = list(ET.parse(path).getroot().iter(f"{{{fk.GX_NS}}}MultiTrack"))[0].findall(f"{{{fk.GX_NS}}}Track")
    assert len(tracks) == 2
    for tr in tracks:  # altitude mode on every track (Google Earth reads it there, not on the MultiTrack)
        assert tr[0].tag == f"{{{fk.KML_NS}}}altitudeMode" and tr[0].text == "absolute"
    for tr in tracks:  # every per-fix array has one value per <when>
        n = len(tr.findall(f"{{{fk.KML_NS}}}when"))
        assert n == len(tr.findall(f"{{{fk.GX_NS}}}coord"))
        assert all(len(a.findall(f"{{{fk.GX_NS}}}value")) == n for a in tr.iter(f"{{{fk.GX_NS}}}SimpleArrayData"))


def test_privacy_clean_file_passes():
    assert fk.check_privacy(_write(_flight()), T0, T0 + timedelta(seconds=120), rail_s=6) == []


def test_privacy_catches_fixes_outside_rail_to_landing():
    f = _flight()
    f.fixes.insert(0, fk.Fix(t=T0 - timedelta(minutes=20), lat=36.0, lon=-96.0, gps_alt_msl_ft=980.0))
    problems = fk.check_privacy(_write(f), T0, T0 + timedelta(seconds=120), rail_s=6)
    assert any("outside rail->landing" in p for p in problems), problems


def test_privacy_catches_a_stray_point_and_text():
    path = _write(_flight())
    root = ET.parse(path).getroot()
    doc = root.find(f"{{{fk.KML_NS}}}Document")
    pm = ET.SubElement(doc, f"{{{fk.KML_NS}}}Placemark")
    ET.SubElement(pm, f"{{{fk.KML_NS}}}name").text = "Home"
    pt = ET.SubElement(pm, f"{{{fk.KML_NS}}}Point")
    ET.SubElement(pt, f"{{{fk.KML_NS}}}coordinates").text = "-96.4,36.6,0"
    doc.find(f"{{{fk.KML_NS}}}description").text = "From 98mm AI 27EP26.TXT, SN0829, flown by J. Doe."
    ET.ElementTree(root).write(path, encoding="utf-8", xml_declaration=True)
    problems = fk.check_privacy(path, T0, T0 + timedelta(seconds=120), rail_s=6, forbidden_words=("Doe",))
    joined = " | ".join(problems)
    for want in ("aren't events", "'Home'", ".TXT", "SN0829", "'Doe'"):
        assert want.lower() in joined.lower(), (want, problems)


def test_no_gps_flight_has_events_and_sim_only():
    f = _flight()
    f.fixes = []
    path = _write(f)
    back = fk.read_flight_kml(path)
    assert back.fixes == [] and len(back.events) == 3 and back.baro_series == f.baro_series
    root = ET.parse(path).getroot()
    assert not [pm for pm in root.iter(f"{{{fk.KML_NS}}}Placemark") if pm.findtext(f"{{{fk.KML_NS}}}styleUrl") == "#gps"]
    assert fk.check_privacy(path, T0, T0 + timedelta(seconds=120), rail_s=6) == []


def test_tracker_agl_fix_fields():
    """Deluxe / AIM XTRA: the tracker's own pad-zeroed AGL, no GPS MSL altitude, no pad MSL in meta."""
    f = _flight()
    f.meta.pop("pad_gps_alt_msl_ft")
    for x in f.fixes:
        x.agl_ft, x.vert_speed_fps, x.gps_alt_msl_ft, x.baro_agl_ft = (x.baro_agl_ft or 0.0) + 0.125, -12.345, None, None
    path = _write(f)
    back = fk.read_flight_kml(path)
    assert all(abs(a.agl_ft - b.agl_ft) < 0.001 and b.vert_speed_fps == -12.345 and b.gps_alt_msl_ft is None
               for a, b in zip(f.fixes, back.fixes))
    names = {a.get("name") for a in ET.parse(path).getroot().iter(f"{{{fk.GX_NS}}}SimpleArrayData")}
    assert "agl_ft" in names and "gps_alt_msl_ft" not in names  # only fields the flight has


def _local(pattern):
    """A raw log by glob (raw file names stay out of the repo: some carry initials)."""
    import glob
    m = glob.glob(os.path.join("data", "actuals", "**", pattern), recursive=True)
    return m[0] if len(m) == 1 else None


def _key_fields(s):
    return (s["apogee"], s["launch"], s["landing"], s.get("main_deploy"), s["descent_rates_ground_equivalent_fps"],
            s.get("predicted_landing_offset_from_pad_ft"), s["delta_from_predictions"].get("self_simulated_boost_adjusted"))


def test_local_flights_kml_rebuilds_the_raw_summary():
    """Local only: every converter, raw log -> summary == raw log -> KML -> summary. Skips missing logs."""
    import analyze_real_flight as arf
    import flight_kml_convert as fkc
    cases = []
    p = _local("*deluxe*.csv")
    if p:
        def hearne(p=p):
            day = date(2026, 7, 11)
            sm, base = arf.load_deluxe_tracker_csv(p, "12:10", ("12:11:00", "12:12:16"))
            ex = {}
            s = arf.analyze("hearne", day, sm, base, extras=ex)
            return "hearne", day, s, fkc.kml_from_gps_full("hearne", day, sm, base, s, ("Test", None), ex, "Deluxe tracker (GPS)", "tracker AGL")
        cases.append(hearne)
    for mot in ("J270", "J435"):
        p = _local(f"{mot}_AIM_XTRA*.csv")
        if p:
            def aim(p=p):
                day = date(2026, 7, 25)
                sm, base = arf.load_aim_xtra_csv(p)
                ex = {}
                s = arf.analyze("tripoli_houston_south", day, sm, base, extras=ex)
                return "tripoli_houston_south", day, s, fkc.kml_from_gps_full("tripoli_houston_south", day, sm, base, s, ("Test", None), ex, "AIM XTRA", "AIM XTRA AGL")
            cases.append(aim)
    p = _local("*.fbb")
    if p:
        def fluctus(p=p):
            day, fx, ex = date(2026, 8, 1), {}, {}
            sm, base, rla, rlo, lla, llo, *anc = arf.load_fluctus_fbb(p, "11:26:00", day, extras=fx)
            s = arf.analyze_partial_gps("hutto", day, sm, rla, rlo, lla, llo, *anc, landing_note=fkc.FLUCTUS_LANDING_NOTE, extras=ex)
            return "hutto", day, s, fkc.kml_from_fluctus("hutto", day, sm, base, (rla, rlo), (lla, llo), tuple(anc), s, ("Test", None), ex, fx)
        cases.append(fluctus)
    p = _local("*_LR_07-04-2026*.csv")
    if p:
        def no_gps(p=p):
            day, ex = date(2026, 7, 4), {}
            rail, land = (30.677451, -97.142654), (30.682651, -97.146858)
            sm = arf.load_blueraven_lr_csv(p)
            s = arf.analyze_no_gps("apache_pass", day, sm, *rail, *land, extras=ex)
            return "apache_pass", day, s, fkc.kml_from_no_gps("apache_pass", day, sm, rail, land, s, ("Test", None), ex, "BlueRaven (baro)")
        cases.append(no_gps)
    p = _local("*j450*.nmea")
    if p:
        def nmea_telemetry(p=p):
            day, ex = date(2026, 11, 7), {}
            sm, base, info = arf.load_nmea(p)
            s, sm, base, agl_src, rec = arf.analyze_nmea("hutto", day, p, sm, base, info, ex)
            return "hutto", day, s, fkc.kml_from_gps_full("hutto", day, sm, base, s, ("Test", None), ex, rec, agl_src)
        cases.append(nmea_telemetry)
    if not cases:
        print("  (skipped: no raw logs present)")
    for make in cases:
        site, day, raw, k = make()
        path = fkc.write_file(k, os.path.join(tempfile.mkdtemp(), "t.kml"))  # privacy check runs here
        back, _, _ = fkc.summary_from_kml(fk.read_flight_kml(path), site, day)
        assert _key_fields(back) == _key_fields(raw), (make.__name__, site)
        assert k.sim_paths and k.sim_paths[0].points[-1][3] == 0.0


def test_pawhuska_kml_matches_raw_logs():
    """Local only: needs the raw logs (gitignored). Skipped elsewhere."""
    import analyze_real_flight as arf
    P = "data/actuals/pawhuska/2026_09_27/"
    txt, xlsx = P + "98mm AI 27EP26.TXT", P + "20260927 98mm Alien Interceptor High Frontier.xlsx"
    if not (os.path.exists(txt) and os.path.exists(xlsx)):
        print("  (skipped: Pawhuska raw logs not present)")
        return
    day = date(2026, 9, 27)
    gps, _, info = arf.load_nmea(txt)
    lift = next(x for x in gps if x.t.strftime("%H:%M:%S") >= info["liftoff_local"])
    baro, binfo = arf.load_eggtimer_xlsx(xlsx, lift.t, "proton")
    extras = {}
    raw = arf.summarize_gps_baro("pawhuska", day, gps, info, baro, binfo, "proton", None, extras)
    t_end, h_end, x_end, y_end = extras["sim_path"][-1]
    pl = raw["predicted_landing_offset_from_pad_ft"]
    assert h_end == 0.0 and abs(x_end - pl["x"]) < 0.06 and abs(y_end - pl["y"]) < 0.06, (x_end, y_end, pl)
    k = arf.kml_from_gps_baro("pawhuska", day, gps, info, binfo, "proton", None, raw, ("Test rocket", "M1297W"), extras)
    path = arf.write_flight_kml_file(k, os.path.join(tempfile.mkdtemp(), "t.kml"))
    g2, i2, b2, bi2 = arf.gps_baro_from_kml(fk.read_flight_kml(path))
    assert g2[0].t == lift.t - timedelta(seconds=arf.KML_RAIL_S) and g2[-1].t == gps[-1].t
    back = arf.summarize_gps_baro("pawhuska", day, g2, i2, b2, bi2, "proton", None)
    assert back["apogee"] == raw["apogee"] and back["landing"] == raw["landing"]
    assert back["delta_from_predictions"]["self_simulated_boost_adjusted"] == raw["delta_from_predictions"]["self_simulated_boost_adjusted"]
    assert back["main_deploy"] == raw["main_deploy"]


def test_eggtimer_telemetry_in_nmea():
    """Eggtimer telemetry lines between NMEA sentences: liftoff from GGA time minus the flight clock, altitude series, board peak."""
    import analyze_real_flight as arf
    lines = ["$GNRMC,150846.000,A,3036.9,N,09729.8,W,0,0,071126,,,A,V*00"]
    alts = {0: 0, 2: 1200, 4: 2400, 6: 3100, 8: 3000, 10: 2600, 12: 2200, 14: 0}
    for T, a in alts.items():
        hh, mm, ss = 15, 8, 48 + T
        mm, ss = mm + ss // 60, ss % 60
        lines.append(f"$GNGGA,{hh:02d}{mm:02d}{ss:02d}.000,3036.9,N,09729.8,W,1,12,0.8,200.0,M,-22.6,M,,*00")
        lines.append(f"<{a:05d}>!6>{{000>#{T:04d}>@6>(-0020>%03110>^0500>=Name>")
    path = os.path.join(tempfile.mkdtemp(), "t.nmea")
    with open(path, "w") as f:
        f.write("\r\n".join(lines))
    series, lift, info = arf.load_eggtimer_nmea_telemetry(path)
    assert lift.strftime("%H:%M:%S") == "09:08:48", lift  # 15:08:48 UTC, CST
    assert series[0] == (0.0, 0.0) and (6.0, 3100.0) in series
    assert info["board_peak_ft"] == 3110 and info["liftoff_anchor_spread_s"] == 0.0
    plain = os.path.join(tempfile.mkdtemp(), "p.nmea")
    with open(plain, "w") as f:
        f.write("\n".join(l for l in lines if l.startswith("$")))
    assert arf.load_eggtimer_nmea_telemetry(plain) is None


def test_hrrr_bracket_uses_the_hours_around_the_launch():
    """Not fixed 11/13 hours: 13:50 blends 13 and 15 on a 9/11/13/15 date, 10:41 blends 10 and 11 on an hourly one."""
    import analyze_real_flight as arf
    from datetime import datetime as dt
    two_hourly = {9: [], 11: [], 13: [], 15: []}
    a, b, w = arf.hrrr_bracket(two_hourly, dt(2026, 7, 25, 13, 50))
    assert (a, b) == (13, 15) and abs(w - 50 / 120) < 1e-9
    a, b, w = arf.hrrr_bracket(dict.fromkeys(range(8, 18), []), dt(2026, 9, 27, 10, 41))
    assert (a, b) == (10, 11) and abs(w - 41 / 60) < 1e-9
    assert arf.hrrr_bracket(two_hourly, dt(2026, 7, 25, 8, 0))[:2] == (9, 9)
    assert arf.hrrr_bracket(two_hourly, dt(2026, 7, 25, 16, 30))[:2] == (15, 15)


def test_apogee_velocity_after_boost_blackout():
    """GPS back right at apogee: velocity from the fixes after it. Not when the fix is already falling, or has fixes before it."""
    import analyze_real_flight as arf
    from datetime import datetime as dt, timedelta as td
    t0 = dt(2026, 11, 7, 9, 9, 2)
    lat0, lon0, ft_lat = 30.6, -97.5, 1 / 364000.0  # ~ft per degree latitude

    def fix(s, agl, north_ft):
        return arf.FlightSample(t=t0 + td(seconds=s), agl_ft=agl, lat=lat0 + north_ft * ft_lat, lon=lon0)
    at_apogee = [fix(-5, 3000, -200), fix(0, 4700, 0), fix(4, 4560, 170), fix(5, 4520, 212)]
    vx, vy, n = arf.gps_velocity_after_blackout(at_apogee, 1)
    assert n == 2 and abs(vx) < 1 and 40 < vy < 44, (n, vx, vy)  # the +5 s fix is outside the 4 s span
    falling = [fix(0, 10500, 0), fix(1, 10413, 20), fix(2, 10326, 40)]  # 87 fps: past apogee
    assert arf.gps_velocity_after_blackout(falling, 0) is None
    no_gap = [fix(-1, 4690, -40), fix(0, 4700, 0), fix(4, 4560, 170)]
    assert arf.gps_velocity_after_blackout(no_gap, 1) is None


def test_sim_starts_after_a_post_apogee_coast():
    """Excess speed along rail->apogee leaving apogee: sim starts at the first fix with two calm intervals after it."""
    import analyze_real_flight as arf
    from datetime import datetime as dt, timedelta as td
    t0, lat0, lon0, ft = dt(2026, 11, 7, 9, 9, 0), 30.6, -97.5, 1 / 364000.0
    wind = [(0.0, 0.0, 0.0), (20000.0, 0.0, 0.0)]  # calm
    north = [0, 50, 100, 150, 160, 170, 180, 190]  # 50 fps coast for 3 s, then 10 fps
    sm = [arf.FlightSample(t=t0 + td(seconds=k), agl_ft=5000 - 40 * k, lat=lat0 + n * ft, lon=lon0) for k, n in enumerate(north)]
    i, info = arf.find_sim_start(sm, 0, len(sm), wind, lat0, lon0, (0.0, -1000.0), (0.0, 0.0))
    assert i == 3 and info["seconds_after_apogee"] == 3.0 and abs(info["horizontal_ft"] - 150) < 2, (i, info)
    # The same motion across the boost direction isn't a coast.
    assert arf.find_sim_start(sm, 0, len(sm), wind, lat0, lon0, (-1000.0, 0.0), (0.0, 0.0)) == (0, None)
    # Apogee straight over the rail: no boost direction to test.
    assert arf.find_sim_start(sm, 0, len(sm), wind, lat0, lon0, (0.0, -50.0), (0.0, 0.0)) == (0, None)


if __name__ == "__main__":
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for t in tests:
        t()
        print(f"ok  {t.__name__}")
    print(f"{len(tests)} passed")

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
    k = arf.kml_from_gps_baro("pawhuska", day, gps, info, binfo, "proton", None, raw, "Test rocket", extras)
    path = arf.write_flight_kml_file(k, os.path.join(tempfile.mkdtemp(), "t.kml"))
    g2, i2, b2, bi2 = arf.gps_baro_from_kml(fk.read_flight_kml(path))
    assert g2[0].t == lift.t - timedelta(seconds=arf.KML_RAIL_S) and g2[-1].t == gps[-1].t
    back = arf.summarize_gps_baro("pawhuska", day, g2, i2, b2, bi2, "proton", None)
    assert back["apogee"] == raw["apogee"] and back["landing"] == raw["landing"]
    assert back["delta_from_predictions"]["self_simulated_boost_adjusted"] == raw["delta_from_predictions"]["self_simulated_boost_adjusted"]
    assert back["main_deploy"] == raw["main_deploy"]


if __name__ == "__main__":
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for t in tests:
        t()
        print(f"ok  {t.__name__}")
    print(f"{len(tests)} passed")

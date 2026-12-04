"""Standard flight KML: one file per real flight, converted from whatever
tracker logged it, trimmed to launch rail -> landing, and the published
source for every real-flight figure (see .claude/plans/flight-kml-standard.md).

Uses KML 2.2 and Google's gx: extension as they are, so the file opens in
Google Earth directly:

- the GPS track is a gx:MultiTrack of gx:Track segments (<when> + <gx:coord>
  per fix); a gap in the fixes starts a new segment, so it's never drawn as
  if measured;
- per-fix values ride along as ExtendedData/SchemaData/gx:SimpleArrayData
  (Google Earth plots them in its elevation profile);
- events (launch, apogee, GPS lost/regained, main, landing, ...) are
  Placemarks with a TimeStamp, a Point, a comment and ExtendedData;
- flight-level facts are Document ExtendedData <Data> entries, keyed
  "splashcast:..." so they read as this project's own convention.

Track altitude (coordinates): site elevation + AGL, baro AGL where a baro log
covers the fix, GPS AGL (GPS MSL minus the pad's GPS median) otherwise. GPS
MSL and baro AGL are both kept per fix.

Only measured fixes go in the track. Anything estimated (e.g. the apogee
position on a flight whose GPS lost lock under boost) is an event with
source "estimated".

Privacy: the writer only ever emits what it's given plus generated text, so
the trimming (rail -> landing) and the choice of fields happen in the
converter (analyze_real_flight.py --to-kml); check_privacy() verifies the
result. No names of people, serial numbers or source file names.

Standard library only.
"""

from __future__ import annotations

import json
import math
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

FORMAT = "splashcast-flight-kml/1"
KML_NS = "http://www.opengis.net/kml/2.2"
GX_NS = "http://www.google.com/kml/ext/2.2"
FT_PER_M = 3.28084
GAP_S = 2.5  # fix interval above which the track splits (flight_analysis.py's gap rule)
REAL_FLIGHT_KML_COLOR = "ff8c1ee9"  # #e91e8c (site's real-flight pink), KML aabbggrr
SIM_KML_COLOR = "ff0087a8"          # #a88700 (site's sim gold)

EVENT_TYPES = ("launch", "burnout", "apogee", "drogue", "main", "gps_lost", "gps_regained", "landing", "note")
EVENT_SOURCES = ("gps", "baro", "firmware", "estimated", "hand")
FIX_FIELDS = ("gps_alt_msl_ft", "baro_agl_ft", "agl_ft", "sats", "hdop", "horz_speed_fps", "heading_deg", "vert_speed_fps")
_FIX_DECIMALS = {"gps_alt_msl_ft": 2, "baro_agl_ft": 2, "agl_ft": 3, "sats": 0, "hdop": 2, "horz_speed_fps": 3, "heading_deg": 2, "vert_speed_fps": 3}

ET.register_namespace("", KML_NS)
ET.register_namespace("gx", GX_NS)


def _k(tag):
    return f"{{{KML_NS}}}{tag}"


def _g(tag):
    return f"{{{GX_NS}}}{tag}"


@dataclass
class Fix:
    t: datetime          # local, naive (site time zone)
    lat: float
    lon: float
    gps_alt_msl_ft: float | None = None
    baro_agl_ft: float | None = None
    agl_ft: float | None = None   # the tracker's own AGL, pad-zeroed (Deluxe, AIM XTRA), when there's no separate baro
    sats: int | None = None
    hdop: float | None = None
    horz_speed_fps: float | None = None
    heading_deg: float | None = None
    vert_speed_fps: float | None = None


@dataclass
class Event:
    t: datetime
    type: str
    lat: float
    lon: float
    alt_agl_ft: float
    source: str
    comment: str = ""

    def __post_init__(self):
        if self.type not in EVENT_TYPES:
            raise ValueError(f"event type {self.type!r} not in {EVENT_TYPES}")
        if self.source not in EVENT_SOURCES:
            raise ValueError(f"event source {self.source!r} not in {EVENT_SOURCES}")


@dataclass
class SimPath:
    """A modelled path drawn next to the GPS track (e.g. the flight's descent
    sim). Derived, not measured: written for viewing, never read back as data."""
    name: str
    description: str
    points: list[tuple[datetime, float, float, float]]  # (local time, lat, lon, AGL ft)


@dataclass
class FlightKML:
    meta: dict
    fixes: list[Fix]
    events: list[Event]
    baro_series: list[tuple[float, float]] | None = None  # (seconds after launch, AGL ft), full logged rate
    sim_paths: list[SimPath] = field(default_factory=list)
    extra: dict = field(default_factory=dict)


def slug(name: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    if not s:
        raise ValueError("rocket name gives an empty file name")
    return s


def file_name(launch_local: datetime, rocket_name: str | None, with_seconds: bool = False, motor: str | None = None) -> str:
    """<HHMM>_<rocket>_<motor>.kml, or whichever of the two is known; seconds
    added when two flights share a minute and a name (drag races fly the same
    kit, often on the same motor)."""
    parts = [slug(n) for n in (rocket_name, motor) if n]
    if len(parts) == 2 and parts[0] == parts[1]:
        parts = parts[:1]
    if not parts:
        raise ValueError("a flight KML needs a rocket name or a motor")
    return f"{launch_local.strftime('%H%M%S' if with_seconds else '%H%M')}_{'_'.join(parts)}.kml"


def segments(fixes: list[Fix], gap_s: float = GAP_S) -> list[list[Fix]]:
    out = []
    for f in fixes:
        if out and (f.t - out[-1][-1].t).total_seconds() <= gap_s:
            out[-1].append(f)
        else:
            out.append([f])
    return out


def _num(v, nd):
    if v is None or (isinstance(v, float) and math.isnan(v)):
        return ""
    return f"{v:.{nd}f}" if isinstance(v, float) else str(v)


def _iso(t: datetime, tz: ZoneInfo) -> str:
    return t.replace(tzinfo=tz).isoformat(timespec="milliseconds")


def _sub(parent, tag, text=None, **attrib):
    el = ET.SubElement(parent, tag, attrib)
    if text is not None:
        el.text = text
    return el


def write_flight_kml(path: str, flight: FlightKML) -> str:
    m = flight.meta
    tz = ZoneInfo(m["timezone"])
    elev_ft = float(m["site_elev_ft"])
    pad_msl = m.get("pad_gps_alt_msl_ft")

    def alt_m(f: Fix) -> float:
        if f.baro_agl_ft is not None:
            agl = f.baro_agl_ft
        elif f.agl_ft is not None:
            agl = f.agl_ft
        else:
            agl = f.gps_alt_msl_ft - float(pad_msl)
        return (elev_ft + max(0.0, agl)) / FT_PER_M

    kml = ET.Element(_k("kml"))
    doc = _sub(kml, _k("Document"))
    _sub(doc, _k("name"), m["title"])
    _sub(doc, _k("description"), m.get("description", ""))
    # One fixed style set, so every flight reads the same in Google Earth.
    st = _sub(doc, _k("Style"), id="gps")
    ls = _sub(st, _k("LineStyle"))
    _sub(ls, _k("color"), REAL_FLIGHT_KML_COLOR)
    _sub(ls, _k("width"), "3")
    ics = _sub(st, _k("IconStyle"))
    _sub(ics, _k("scale"), "0")  # no icon per fix
    for sid, color, scale in (("event", REAL_FLIGHT_KML_COLOR, "1.1"), ("event_estimated", "80" + REAL_FLIGHT_KML_COLOR[2:], "1.0")):
        st = _sub(doc, _k("Style"), id=sid)
        ics = _sub(st, _k("IconStyle"))
        _sub(ics, _k("color"), color)
        _sub(ics, _k("scale"), scale)

    st = _sub(doc, _k("Style"), id="sim")
    ls = _sub(st, _k("LineStyle"))
    _sub(ls, _k("color"), SIM_KML_COLOR)
    _sub(ls, _k("width"), "2")
    ics = _sub(st, _k("IconStyle"))
    _sub(ics, _k("scale"), "0")

    sch = _sub(doc, _k("Schema"), id="fix", name="fix")
    types = {"sats": "int"}
    for f in FIX_FIELDS:
        sf = _sub(sch, _g("SimpleArrayField"), name=f, type=types.get(f, "float"))
        _sub(sf, _k("displayName"), f)

    ext = _sub(doc, _k("ExtendedData"))
    for key, val in m.items():
        if key in ("title", "description"):
            continue
        d = _sub(ext, _k("Data"), name=f"splashcast:{key}")
        _sub(d, _k("value"), val if isinstance(val, str) else json.dumps(val, separators=(",", ":")))
    if flight.baro_series is not None:
        d = _sub(ext, _k("Data"), name="splashcast:baro_series")
        _sub(d, _k("value"), ";".join(f"{T:.3f},{a:.3f}" for T, a in flight.baro_series))

    if flight.fixes:  # no GPS track at all on a no-GPS flight: events + sim only
        _write_gps_track(doc, flight, tz, alt_m)
    _write_rest(doc, flight, tz, elev_ft)

    ET.indent(kml, space=" ")
    with open(path, "wb") as fh:
        fh.write(b'<?xml version="1.0" encoding="UTF-8"?>\n')
        fh.write(ET.tostring(kml, encoding="utf-8"))
    return path


def _write_gps_track(doc, flight, tz, alt_m):
    used = [n for n in FIX_FIELDS if any(getattr(f, n) is not None for f in flight.fixes)]
    pm = _sub(doc, _k("Placemark"))
    _sub(pm, _k("name"), "GPS track")
    _sub(pm, _k("styleUrl"), "#gps")
    mt = _sub(pm, _g("MultiTrack"))
    _sub(mt, _g("interpolate"), "0")
    for seg in segments(flight.fixes):
        tr = _sub(mt, _g("Track"))
        # Per track, first child: Google Earth ignores altitudeMode on the
        # MultiTrack and clamps the path to the ground without this.
        _sub(tr, _k("altitudeMode"), "absolute")
        for f in seg:
            _sub(tr, _k("when"), _iso(f.t, tz))
        for f in seg:
            _sub(tr, _g("coord"), f"{f.lon:.8f} {f.lat:.8f} {alt_m(f):.2f}")
        ed = _sub(tr, _k("ExtendedData"))
        sd = _sub(ed, _k("SchemaData"), schemaUrl="#fix")
        for name in used:
            arr = _sub(sd, _g("SimpleArrayData"), name=name)
            for f in seg:
                _sub(arr, _g("value"), _num(getattr(f, name), _FIX_DECIMALS[name]))


def _write_rest(doc, flight, tz, elev_ft):
    for sp in flight.sim_paths:
        pm = _sub(doc, _k("Placemark"))
        _sub(pm, _k("name"), sp.name)
        _sub(pm, _k("description"), sp.description)
        _sub(pm, _k("styleUrl"), "#sim")
        ed = _sub(pm, _k("ExtendedData"))
        d = _sub(ed, _k("Data"), name="splashcast:kind")
        _sub(d, _k("value"), "sim")
        tr = _sub(pm, _g("Track"))
        _sub(tr, _k("altitudeMode"), "absolute")
        for t, _lat, _lon, _h in sp.points:
            _sub(tr, _k("when"), _iso(t, tz))
        for _t, lat, lon, h in sp.points:
            _sub(tr, _g("coord"), f"{lon:.8f} {lat:.8f} {(elev_ft + max(0.0, h)) / FT_PER_M:.2f}")

    folder = _sub(doc, _k("Folder"))
    _sub(folder, _k("name"), "Events")
    for e in sorted(flight.events, key=lambda e: e.t):
        pm = _sub(folder, _k("Placemark"))
        _sub(pm, _k("name"), event_title(e))
        _sub(pm, _k("styleUrl"), "#event_estimated" if e.source == "estimated" else "#event")
        _sub(pm, _k("description"), e.comment)
        ts = _sub(pm, _k("TimeStamp"))
        _sub(ts, _k("when"), _iso(e.t, tz))
        ed = _sub(pm, _k("ExtendedData"))
        for key, val in (("type", e.type), ("source", e.source), ("alt_agl_ft", f"{e.alt_agl_ft:.1f}")):
            d = _sub(ed, _k("Data"), name=key)
            _sub(d, _k("value"), val)
        pt = _sub(pm, _k("Point"))
        _sub(pt, _k("altitudeMode"), "absolute")
        _sub(pt, _k("coordinates"), f"{e.lon:.8f},{e.lat:.8f},{(elev_ft + max(0.0, e.alt_agl_ft)) / FT_PER_M:.2f}")



def event_title(e: Event) -> str:
    label = {"gps_lost": "GPS lost", "gps_regained": "GPS regained"}.get(e.type, e.type.capitalize())
    alt = f" {e.alt_agl_ft:,.0f} ft" if e.type not in ("launch", "landing") and e.alt_agl_ft >= 1 else ""
    est = " (est.)" if e.source == "estimated" else ""
    return f"{label}{alt}{est}"


def read_flight_kml(path: str) -> FlightKML:
    root = ET.parse(path).getroot()
    doc = root.find(_k("Document"))
    meta = {"title": doc.findtext(_k("name"), ""), "description": doc.findtext(_k("description"), "")}
    baro_series = None
    for d in doc.find(_k("ExtendedData")).findall(_k("Data")):
        name, val = d.get("name"), d.findtext(_k("value"), "")
        if not name.startswith("splashcast:"):
            continue
        key = name.split(":", 1)[1]
        if key == "baro_series":
            baro_series = [tuple(map(float, p.split(","))) for p in val.split(";") if p]
            continue
        try:
            meta[key] = json.loads(val)
        except json.JSONDecodeError:
            meta[key] = val
    if meta.get("format") != FORMAT:
        raise ValueError(f"{path}: not a {FORMAT} file (format={meta.get('format')!r})")
    tz = ZoneInfo(meta["timezone"])

    def local(s):
        return datetime.fromisoformat(s).astimezone(tz).replace(tzinfo=None)

    fixes = []
    gps_pm = next((pm for pm in doc.findall(_k("Placemark")) if pm.findtext(_k("styleUrl")) == "#gps"), None)
    for tr in ([] if gps_pm is None else gps_pm.iter(_g("Track"))):
        whens = [local(w.text) for w in tr.findall(_k("when"))]
        coords = [list(map(float, c.text.split())) for c in tr.findall(_g("coord"))]
        arrays = {}
        for arr in tr.iter(_g("SimpleArrayData")):
            arrays[arr.get("name")] = [v.text or "" for v in arr.findall(_g("value"))]
        for i, (t, (lon, lat, _alt)) in enumerate(zip(whens, coords)):
            def val(name, cast=float):
                s = arrays.get(name, [""] * len(whens))[i]
                return cast(s) if s != "" else None
            fixes.append(Fix(t=t, lat=lat, lon=lon, **{n: val(n, int if n == "sats" else float) for n in FIX_FIELDS}))
    events = []
    for pm in doc.iter(_k("Placemark")):
        ts = pm.find(_k("TimeStamp"))
        if ts is None:
            continue
        data = {d.get("name"): d.findtext(_k("value"), "") for d in pm.find(_k("ExtendedData")).findall(_k("Data"))}
        lon, lat, _alt = map(float, pm.find(_k("Point")).findtext(_k("coordinates")).split(","))
        events.append(Event(t=local(ts.findtext(_k("when"))), type=data["type"], lat=lat, lon=lon,
                            alt_agl_ft=float(data["alt_agl_ft"]), source=data["source"],
                            comment=pm.findtext(_k("description"), "") or ""))
    return FlightKML(meta=meta, fixes=fixes, events=events, baro_series=baro_series)


# --- privacy -----------------------------------------------------------------

_FORBIDDEN_PATTERNS = (
    re.compile(r"\.(txt|csv|fbb|xlsx|kml)\b", re.I),       # source file names
    re.compile(r"\bS/?N\s*\d{3,}|\bSN\d{3,}", re.I),          # serial numbers
    re.compile(r"\b(home|base station|receiver|waypoint)\b", re.I),
)


def check_privacy(path: str, launch_local: datetime, landing_local: datetime, rail_s: float = 15.0,
                  forbidden_words: tuple[str, ...] = ()) -> list[str]:
    """Problems found in a written file (empty list = clean): fixes or events
    outside [launch - rail_s, landing], points that aren't track fixes or
    events, source file names, serial numbers, site/base-station words, and
    any caller-supplied words (flyer names or initials from the source)."""
    problems = []
    fk = read_flight_kml(path)
    lo, hi = launch_local - timedelta(seconds=rail_s), landing_local + timedelta(seconds=0.5)
    out = [f.t for f in fk.fixes if not (lo <= f.t <= hi)]
    if out:
        problems.append(f"{len(out)} fixes outside rail->landing ({min(out)} .. {max(out)})")
    for e in fk.events:
        if not (lo <= e.t <= hi):
            problems.append(f"event {e.type} at {e.t} outside rail->landing")
    root = ET.parse(path).getroot()
    pts = sum(1 for _ in root.iter(_k("Point")))
    if pts != len(fk.events):
        problems.append(f"{pts - len(fk.events)} Point(s) that aren't events (e.g. a home/base-station pin)")
    text = open(path, encoding="utf-8").read()
    # Generated text only: strip the numeric arrays/coords before word checks.
    words = re.sub(r"<(gx:value|gx:coord|when|coordinates)>[^<]*</", "</", text)
    for pat in _FORBIDDEN_PATTERNS:
        hit = pat.search(words)
        if hit:
            problems.append(f"forbidden text {hit.group(0)!r}")
    for w in forbidden_words:
        if w and re.search(rf"\b{re.escape(w)}\b", words, re.I):
            problems.append(f"forbidden word {w!r}")
    return problems

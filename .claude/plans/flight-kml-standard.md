Status: in-progress
Priority: high
Type: new-feature
Last updated: 2026-12-04

# Real flights as standard KML (convert, ingest, publish)

## Context
Real flights arrive from several trackers in different formats: NMEA .TXT, Deluxe CSV, AIM XTRA CSV,
Fluctus .fbb, BlueRaven CSV, Eggtimer .xlsx, and hand-made KMLs. Today the raw logs stay local and
only the derived summary is published, so nobody else can see a flight's track or its deltas. The user
(2026-12-04): convert every flight to one standard format, KML that opens directly in Google Earth, and
ingest from that. Don't invent a standard: use KML's own track element. For privacy, strip site GPS
(e.g. Black Rock's home-location point) and trim each log to launch rail → landing. People who send
the files have approved their use here. Add event rows with comments (apogee, GPS signal loss, ...),
then publish the KML. It should carry everything the pipeline already uses or plans to.

Supersedes the "GPS tracks stay local only" decision in
[real-flight-path-deltas.md](real-flight-path-deltas.md) for converted, trimmed KMLs. Raw logs stay local.

## Format (proposed, awaiting user OK)
One `.kml` per flight, KML 2.2 + Google's `gx:` extension (Google Earth reads it natively):
- **Track**: one `gx:Track` per continuous measured stretch: `<when>` per fix (ISO time with UTC
  offset), `<gx:coord>` lon lat alt (absolute MSL ft→m). A GPS loss starts a new track segment
  (`gx:MultiTrack`), so a gap is never drawn as if measured.
- **Per-fix data** (`ExtendedData/SchemaData` + `gx:SimpleArrayData`, Google Earth shows it in its
  elevation profile): `gps_alt_msl_m`, `baro_agl_ft` (when a baro is fused), `sats`, `hdop`,
  `horz_speed_fps`, `vert_speed_fps`, `source` (`gps` | `gps+baro`).
- **Altitude in the coordinates**: baro AGL + site elevation when a baro log is fused (GPS altitude
  runs ~4% high on Pawhuska), GPS altitude otherwise. Both are kept in the arrays.
- **Only measured fixes in the track.** Estimated things (apogee position on a no-GPS-at-apogee
  flight, interpolated boost) go in as event placemarks flagged `estimated`, never as track points.
- **Events**: one `Placemark` each with `TimeStamp`, a point, a comment in `description`, and
  `ExtendedData`: `type` (launch, burnout, apogee, drogue, main, gps_lost, gps_regained, landing,
  note), `source` (gps | baro | firmware | estimated | hand), `alt_agl_ft`.
- **Document metadata** (`Document/ExtendedData`): format version (`splashcast-flight-kml/1`),
  site_id, date, launch time, site elevation, tracker/board types, altitude source, converter
  version, and a list of what was stripped/trimmed.
- **Styling**: one fixed style set so every flight looks the same in Google Earth: measured track
  solid, events as icons. Colours match the site (real flight pink).
- **Naming** (user, 2026-12-04): `site/data/<site>/real_flights/tracks/<date>/<HHMM>_<rocket-slug>.kml`.
  Site and date come from the path, not the file name. The rocket name is user-defined at conversion
  (`--name`, asked for if missing), since drag races fly the same kit side by side. If two flights
  share a minute and a name, the time gets seconds (`HHMMSS`).

## Privacy rules (converter enforces, test checks)
- Trim to rail → landing: drop everything before launch detection minus a few seconds on the rail,
  and after the tracker settles on the ground.
- Drop site/base-station points: home location, receiver position, ground-station fixes, waypoints.
- No person names, initials, serial numbers or source file names in the output. Description
  is generated, not copied.
- Known risk to state plainly: the track still shows where the rocket flew and landed; that's the
  point, and the senders approved it.

## Tasks
- [x] User OK on the format and privacy rules above (2026-12-04; altitude = baro where available)
- [x] `pipeline/flight_kml.py`: `write_flight_kml(samples, events, meta)` and `read_flight_kml(path)`
      → `(samples, events, meta)`, stdlib XML only
- [x] Round-trip test: write → read gives the same samples/events (within float rounding); privacy
      test: no fixes outside rail→landing, no forbidden fields, no names
- [x] `analyze_real_flight.py kml` subcommand (GPS + baro flights so far): summary + analysis from a standard KML, so the published
      file is the source of truth
- [ ] Converters (`--to-kml`) from each loader, one flight at a time, checking the KML-driven summary
      and analysis match the raw-driven ones:
  - [x] Pawhuska (NMEA + Eggtimer baro, 2026-12-04: summary exact, analysis within last rounding digit): GPS lost liftoff → ~16 s past apogee
  - [ ] Hearne (Deluxe CSV)
  - [ ] J270 / J435 (AIM XTRA CSV)
  - [ ] Hutto (Fluctus .fbb, gaps): returns every real fix
  - [ ] Apache Pass (BlueRaven, no GPS track): events/pins only
- [ ] Open each in Google Earth (user) to check it reads as expected
- [ ] Viewer: load the GPS track from the published KML; analysis built from it, published alongside
- [ ] Publish on main after merge (cron rule: feature branches stay out of site/data)

## Decisions
- 2026-12-04 (user): KML over GPX. GPX vs KML test on Pawhuska stays on hold unless KML falls short.
- 2026-12-04 (user): publish converted, trimmed KMLs; raw logs stay local.
- 2026-12-04 (user): track coordinates use baro altitude (+ site elevation) where a baro log exists;
  GPS altitude stays in the per-fix data.

## Detours
- (none yet)

## Open questions
- ~~Rocket/motor names in the KML?~~ Answered 2026-12-04 (user): rocket name + launch time in the file
  name, user-defined per flight; no people.
- Include the ascent where GPS has it? Default: yes (rail → landing, as the user said).

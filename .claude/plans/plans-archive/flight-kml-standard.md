Status: done
Priority: high
Type: new-feature
Last updated: 2026-12-06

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
- [x] Converters (`--to-kml`) from each loader, one flight at a time, checking the KML-driven summary
      and analysis match the raw-driven ones:
  - [x] Pawhuska (NMEA + Eggtimer baro, 2026-12-04: summary exact, analysis within last rounding digit): GPS lost liftoff → ~16 s past apogee
  - [x] Hearne (Deluxe CSV), 2026-12-04: KML summary == raw summary
  - [x] J270 / J435 (AIM XTRA CSV), 2026-12-04: same
  - [x] Hutto (Fluctus .fbb, gaps), 2026-12-04: same; fixes before the sim anchor dropped (no 3D lock)
  - [x] Apache Pass + Hutto H128W (BlueRaven, no GPS track), 2026-12-04: events + sim only
  - All 8 existing flights converted. New loaders wait for new real GPS data (user, 2026-12-05).
- [x] Open each in Google Earth (user) to check it reads as expected: Pawhuska spot-checked, "worked well
      enough for now" (user, 2026-12-05)
- [x] Viewer: load the GPS track from the published KML; analysis built from it, published alongside.
      Done as: `analyze_real_flight.py kml ... --analysis` builds the summary and analysis JSON from the
      published KML; the viewer reads the track from the analysis JSON (`track`, smoothing variants) and
      links the KML (`track_kml`) for download. The browser does not parse KML itself.
- [x] Publish on main after merge (cron rule: feature branches stay out of site/data): KMLs, summaries
      republished from them, analyses (user, 2026-12-04: "start putting these to the main repo"). Done 2026-12-04.
- [x] ~~Real rocket names for the motor-only flights and the Hutto Fluctus flight, and the Pawhuska motor~~
      moved to Open questions 2026-12-05: user-owned data, not blocking the format.

## Decisions
- 2026-12-04 (user): KML over GPX. GPX vs KML test on Pawhuska stays on hold unless KML falls short.
- 2026-12-04 (user): publish converted, trimmed KMLs; raw logs stay local.
- 2026-12-04: converters live in `flight_kml_convert.py`, one per analysis path (gps_full, fluctus_partial,
  no_gps, gps_baro_partial). Each KML carries exactly the inputs its path needs, so `kml` ingest rebuilds
  the summary with no raw log.
- 2026-12-04: GPS lost/regained events only for gaps >= 10 s; every gap > 2.5 s still breaks the track.
- ~~2026-12-04: rocket names = motor designations where the real name isn't known (user can rename).~~ —
  superseded 2026-12-04: the motor is its own field.
- 2026-12-04 (user): file names carry the motor: `<HHMM>_<rocket>_<motor>.kml` (`--motor`, asked for
  like `--name`; either may be blank, not both). Flights with only a known motor are motor-only.
- 2026-12-04: analysis files published (gitignore entry removed), since the track is public in the KML.
- 2026-12-04 (user): track coordinates use baro altitude (+ site elevation) where a baro log exists;
  GPS altitude stays in the per-fix data.

## Detours
- 2026-12-04: privacy check failed J435 because landing_local is whole seconds and the last fix was at
  :11.521; the check now allows up to 1 s past it.

## Open questions
- ~~Rocket/motor names in the KML?~~ Answered 2026-12-04 (user): rocket name + launch time in the file
  name, user-defined per flight; no people.
- Include the ascent where GPS has it? Default: yes (rail → landing, as the user said).
- ~~Real rocket names for the motor-only flights and the Hutto Fluctus flight, and the Pawhuska motor~~
  dropped 2026-12-06 (user): existing flights keep what they have unless the user provides names/motors;
  rocket name and motor are captured for new flights going forward.

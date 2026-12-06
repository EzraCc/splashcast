Status: in-progress
Priority: high
Type: refinement
Last updated: 2026-12-06

# Real level heights and altimeter temperature error

## Context
User (2026-12-06), after the real-flight write-up: pressure levels sit at heights set by the air
temperature, so converting them needs temperature. Open-Meteo and the HRRR file both publish temperature
and geopotential height per level, but the pipeline keeps wind only and places levels with the ICAO
standard atmosphere (`std_atm_ft()`). Our baro altimeters probably assume the same standard
atmosphere, so their altitudes carry their own temperature error. Start with a few launch dates and
measure how much it moves landings across apogees and times before changing the pipeline.

Why geopotential height isn't used today: it was pulled until 2026-08 and dropped as unused
(CHANGELOG 2026-08, `pull_live_forecast.py:74`/`:122`). spec.md §9 keeps switching to it open, deferred
on purpose because it changes every published point and needs its own validation. A hot August capture
showed about 330 ft between it and `std_atm_ft()` (CHANGELOG, "Info-hint states plainly...").

## Phase 1 results (2026-12-06, scratchpad experiment; HRRR f00 TMP/HGT/UGRD/VGRD, 3 dates × 10/12/14 local)
- **Altimeters:** Featherweight documents the ISA model for the Raven. Rocketry sources (Nakka, HMC E178)
  say hobby altimeters zero at pad pressure, assume 15 °C at sea level and the standard lapse rate,
  with no temperature correction: about 0.37% per °C off standard, reading low when warm. No published
  Eggtimer formula was found, but Pawhuska's Eggtimer Proton behaves exactly as ISA predicts (below).
- **Predicted under-reading of a pad-zeroed ISA altimeter (true vs indicated):** Hutto 11-07
  1.0–2.7%, Pawhuska 09-27 3.5–4.7%, Hearne 07-11 4.8–5.6%. Grows with temperature and slightly with height.
- **Checked on Pawhuska** (741 fixes with GPS and baro): GPS AGL is 4.75% above baro (4.7–5.3% in
  every 2k ft band), against 3.7–4.4% predicted from the 10:00 HRRR temperatures (launch 10:41). Fluctus
  can't be used: its GPS altitude wanders 500–950 ft below baro (weak fix).
- **Level heights:** real heights sit 0–490 ft above the ISA placement in the lowest ~10k ft.
  Even November Hutto is 175–350 ft, because the ISA placement also misses the day's surface pressure
  (the ISA pressure altitude of the pad is 80–260 ft below its real elevation).
- **Landing shift (dual deploy, real main altitude):**
  - Slow 50/15 preset:
    - real levels only: 2–194 ft
    - real levels plus the baro apogee converted to true height: 21–142 ft
  - Fast 80/20 preset: about 60% of the slow figures.
  - At 10k ft that's about 1.5–4% of the drift. It's systematic, the same sign on warm days, but
    much smaller than forecast wind error (hundreds to thousands of ft) or preset-vs-real rates
    (36–3,078 ft).
- **The two errors partly cancel**, because both use ISA. Fixing the levels alone often moves the
  landing more than fixing both. For example, Pawhuska 10:00 at 10k ft: 164 vs 69 ft; Hutto 14:00 at
  10k ft: 194 vs 65 ft. Fix both together, or neither.

## Tasks
- [x] Phase 1: experiment on 3 dates × 3 hours × 3 apogees × 2 presets; altimeter check on Pawhuska
- [x] Decide the altitude frame: Baro/GPS toggle (2026-12-06)
- [x] Cron pullers: pull temperature and geopotential height for future captures (2026-12-06; HRRR levels committed as `live/<date>/actual_levels.parquet`): Open-Meteo `temperature_<lvl>hPa` and
      `geopotential_height_<lvl>hPa`; HRRR TMP and HGT (same GRIB, plus PRES/HGT surface)
- [x] ~~Backfill existing dates~~ Dropped 2026-12-06 (user): no historical pulls; temperature and height
      are captured going forward only. Scope had been 380 forecast captures (60 site/target dates, from
      2026-04-02) and 45 HRRR-actual dates.
- [x] Graceful degradation in the pullers (2026-12-06): Open-Meteo retries once without the per-level
      fields if a request is rejected; HRRR falls back to wind only and leaves NaN; no
      `actual_levels.parquet` without temperature. Tested both by forcing failures.
- [ ] Place levels at real heights (`build_profile_single()`, `build_actual_profile()`, app.js
      mirror), with a per-hour, per-model fallback to `std_atm_ft()` when heights are missing. That is
      every capture before 2026-12-06, so the fallback is the normal path for all history; the Baro/GPS
      toggle must say when it has no temperature data for a date (and do nothing there).
- [ ] Baro altitudes from real flights: convert to true height with the HRRR temperature profile
      (or keep everything in pressure altitude, per the frame decision)
- [ ] Density scaling of descent rates from the real temperature (`descent_rate_at()` uses ISA
      density; +15 °C is about 5% thinner air, about 2.5% faster descent). Second order; measure first.
- [ ] ~~Re-pull the HRRR actuals for past flight dates~~ (dropped 2026-12-06, no historical pulls); re-score
      flights flown after 2026-12-06 once they have temperature data
- [ ] Toggle UI (Baro | GPS) with an info button, specs.json section, permalink param
- [ ] Read the sim-apogee code (rocketry result + typed apogee) before deciding its frame
- [ ] Inversions: test once temperature per level is stored (from the path-deltas write-up)

## Decisions
- 2026-12-06 (user): add an altitude toggle, baro (pressure altitude) vs GPS (true/geopotential height),
  since both kinds of altimeter/tracker are in use. Design (user OK 2026-12-06, labels and order below):
  - One wind profile per model per hour, always at real (geopotential) heights. The toggle only changes
    how the flyer's *altitude inputs* are read: apogee and main-deploy altitude (an altimeter fires
    the main at its own baro reading). In baro mode they are converted from pad-zeroed ISA pressure
    altitude to true height with that model's own temperature profile for the hour. In GPS mode they
    are used as entered.
  - Default baro: most flyers' apogee numbers come from baro altimeters. A rocketry-sim result
    (geometric height) sets GPS mode automatically, as could a typed sim apogee (open question 3).
  - Real flights need no toggle: each one's altitude source is known (KML `recorders`/track altitude:
    Hearne GPS, the rest baro), so it's picked per flight.
  - Permalink parameter (e.g. `alt=baro|gps`); falls back to ISA placement when a model/hour has no
    temperature/height data.
- 2026-12-06: fix level heights and baro apogee conversion together, never one alone (phase 1: the
  errors partly cancel).

## Open questions
1. ~~Which altitude frame does the app work in?~~ Answered 2026-12-06 (user): both, with a toggle. Baro
   flyers care about pressure ("simple") altitude, GPS flyers about true height, and many flyers only
   estimate landings with no tracker. See Decisions.
2. ~~Is about 2–4% of drift worth~~ Moot given the toggle decision; kept for the record: is about 2–4% of drift worth a change to every published point? It's systematic and costs
   nothing at flight time, but it's an order of magnitude below the wind and rate errors.
3. ~~Toggle label and default for typed sim apogees~~ Answered 2026-12-06: Baro/GPS; sim apogees unchanged for now. Was: toggle label and default for typed sim apogees (OpenRocket/RockSim output is geometric height,
   so GPS mode is right for it): name the modes by data source ("Altimeter (baro)" / "GPS or sim")?

## Decisions, 2026-12-06 (user)
- Labels: **Baro** and **GPS**. The toggle gets an info button, and the what/why goes in the
  descriptive page (specs.json / specs.html "How it works").
- Sim apogees stay as they are for now, in both modes. The rocketry sim and the typed sim
  apogee need a code read first, to see what they calculate, before splitting and fixing that.
- Order: push and merge today's work, then pull the data. Update the cron pullers for future
  captures first, then backfill the existing dates (Open-Meteo historical-forecast API for forecasts,
  NOAA archive for HRRR actuals). The backfill may take a while.

- 2026-12-06 (user): no historical backfill. Everything before 2026-12-06 keeps the standard-atmosphere
  placement; the pullers must degrade gracefully when the new fields are missing.

## Detours
- Script and cached GRIB subsets: `/tmp/claude-1000/s/655304375668/scratchpad/levels/` (not in the
  repo). One bug fixed during the run: levels below ground (Pawhuska 1000 mb at 125 m vs 290 m
  terrain) were used as the interpolation floor.

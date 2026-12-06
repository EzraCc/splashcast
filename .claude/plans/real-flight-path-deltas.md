Status: in-progress
Priority: high
Type: new-feature
Last updated: 2026-12-06

# Real-flight path deltas: where along the descent does the model go wrong?

## Context
Requested 2026-12-03. Before building any probability machinery
([probabilistic-landing-zones.md](probabilistic-landing-zones.md), deferred), compare real GPS
tracks to the modelled descent and show **where** the deltas build up. Then reason about why:
shear placement, level spacing, descent-rate mismatch, apogee velocity, or plain forecast error.

What exists today (checked 2026-12-03):
- `analyze_real_flight.py` scores only the **landing point** (plus apogee, rates and boost angle)
  against the re-simulated and published predictions. Summary JSON goes to
  `site/data/<site>/real_flights/`.
- 7 published real-flight summaries across 5 sites (apache_pass, hearne, hutto ×2, pawhuska,
  tripoli_houston_south ×2). Raw logs for those dates are local-only in `pipeline/data/actuals/`
  (gitignored).
- The 3D History view draws a real flight's descent as a *simulated* dashed path, with only the
  real points (apogee, landing) solid. The GPS track itself is never compared along the way.

The landing delta is the sum of errors along the whole descent. The goal is to split it by
altitude band, so a miss can be attributed rather than just measured.

### User's approach (2026-12-03)
1. Forecast winds are means; real wind varies around them, with a spread that may or may not be published.
2. Each band should carry a ±1σ envelope (about 68%) around the mean, for speed and direction, not
   just one value.
3. A real flight gives lat/lon/alt through the descent.
4. Calculate real main and drogue rates automatically (drogue from a 2-3k ft window and down, main
   similarly, density-scaled to ground equivalent as today) and drive the sim with them. The sim's
   vertical timeline has to match the real one.
5. The sim steps every 50 ft. For each step, compare the sim's lat/lon change to the real lat/lon change
   **for that step alone** (isolated, not accumulated). Map the isolated delta along the whole descent path
   and list it in a table. Later, colour each band by how far outside its ±σ envelope the real
   motion was. That isolates altitudes where shear layers etc. were.

### Data reality check (2026-12-03, local logs)
- The AIM XTRA logs (houston_south J270/J435) have GPS fixes at **1 Hz**, even though rows are 20 Hz. At
  1 Hz a drogue at 80-100 fps covers 80-100 ft between fixes, so a 50 ft drogue band often holds
  **no fix at all**. Under a 20 fps main, a 50 ft band is about 2.5 fixes.
- GPS horizontal noise (about ±10 ft per fix) is comparable to a 50 ft band's own drift: 20 mph
  under a 20 fps main is about 73 ft per band. So isolated 50 ft deltas will be noisy. The cumulative
  path is clean.
- The BlueRaven LR logs (apache_pass, hutto) carry a **constant** lat/lon through descent, so there's no GPS
  in them. Those flights depend on a separate tracker file (events/Fluctus/KML) for a track.

### GPS triage (2026-12-03, local raw logs)
Per-file detail (local only, names carry initials): `pipeline/data/actuals/FLIGHT_LOG.md`.
| Flight | GPS through descent | Use for deltas? |
|---|---|---|
| pawhuska 09-27 AI (NMEA .TXT) | 1 Hz, 735 fixes, 10.5k ft GPS apogee, ~7.7k ft drift, 17-22 sats, HDOP ~0.5, fix-to-fix velocity jitter ~2 ft/s median (no spin signature) | **Yes, best case**. The published summary says "no GPS" and used hand-reported rates, so it predates or ignores this log. Needs an NMEA loader. GPS: 63-75 fps for ~15 s, main open ~1,100-1,200 ft below apogee (confirmed by the user), then a steady ~15 fps. GPS apogee 10.5k vs reported 11.2k. |
| hearne 07-11 (Deluxe) | ~1 Hz, 166 3D fixes, 10.4k ft, 3.4k ft drift, one 3 s gap | **Yes** |
| houston_south 07-25 J270/J435 (AIM XTRA) | 1 Hz, 70-74 fixes, ~2.5k ft, ~830 ft drift | Yes, but low and calm: deltas ≈ GPS noise |
| hutto 08-01 (Fluctus .fbb, zp) | 44 fixes, 0.28/s; gaps 36 s (8.6k→6.5k, the dashed apogee segment), 9 s, and two late gaps of 24 s (2.3k→0.8k) and 21 s (0.8k→0.3k) | Yes, as the long-interval case: the gaps become long spans with large accumulated deltas, drawn dashed |
| hutto 08-01 second Fluctus file (.csv) | Same flight as the .fbb above: identical clock, rows and baro | **Duplicate**: use the .fbb |
| apache_pass 07-04, hutto 08-01 H128W (BlueRaven LR) | No GPS (constant lat/lon); positions inferred | No |

## Tasks
- [x] Per-band comparison in `analyze_real_flight.py`: resample the GPS descent to the
      sim's altitude grid (or each model's real levels), and record the real horizontal position
      and velocity per band against the modelled path, for the HRRR-analysis "actual" and each
      forecast model, all driven by the same real apogee, real rates and real launch time.
      Done 2026-12-04/05: analysis file bands vs the HRRR actual; Model analysis (`model-compare.js`, archived model-comparison plan) adds every forecast capture/model in the browser from the same real start, rates and time.
- [x] ~~**Span-agnostic drift core** (2026-12-03): standalone `splash_zones.drift_segment()`~~:
      superseded the same day (user): folded into `simulate()` itself, so all descents share one
      function.
- [x] **One descent function, any span** (2026-12-03): `simulate()` and app.js
      `simulateDrift()`/`simulateDriftPath()` accept phases `(rate, top, bottom[, duration_s])`,
      start at any altitude with `start_vel_ftps`, default 50 ft step, and optionally return exit
      velocity. Real-flight comparison passes one phase per fix interval with its measured
      duration. `ft_to_dlatlon()` gives lat/lon.
- [x] **Vertical timeline from the real flight.** For isolated bands, drive each band with the
      *measured* time spent in it, interpolated from GPS/baro altitude vs time. Rate mismatch then
      can't masquerade as wind error. The full-descent re-sim still uses the auto-calculated,
      density-scaled rates (`implied_ground_rate()`); report rate error per band separately.
      Done 2026-12-04: each fix interval runs as its own phase with its measured duration (per-fix restart).
- [x] **Re-anchored deltas.** Restart the sim from the real GPS position/velocity at the top of each
      band, and measure only that band's error. This separates error that *enters* in a band from
      error inherited from above. That's what points at a specific shear layer or altitude.
      Done 2026-12-04: per-fix re-anchored sims in `flight_analysis.py`, mirrored by `mcRealVsModel`.
- [ ] **Implied wind per band.** Where the vehicle is wind-locked (St ≪ 1, i.e. under main and
      most of the drogue at normal altitudes), track velocity ≈ wind. Back out the real wind
      per band and compare it with each model's wind at that altitude: speed error, direction error,
      and whether a direction change in the real track falls *inside* a model's level gap.
- [x] Feed the real apogee horizontal velocity (from GPS) into the re-simulation (2026-12-04):
      `gps_horizontal_velocity()`, a least-squares slope of position over ±2 s, passed as
      `start_vel_ftps` in `analyze()` and recorded as `apogee.horizontal_velocity_ftps`.
- [ ] Descent-rate check per band: measured vs. the rate the sim used (`check_density_scaling()`
      already does part of this). Rate error also shows up as position error, so separate it out.
- [ ] Data-quality flags per flight and per band: GPS fix gaps, satellite count, sample rate,
      barometric vs GPS altitude disagreement. Exclude or down-weight bad bands instead of
      letting one dropout look like a shear layer. Use GPS positions, never a board's INS-derived
      velocity, unless it's verified against the board's sensor limits (see the retired BlueRaven
      unit in memory).
- [ ] **Per-band wind σ (phase 2).** Deterministic models publish no spread. Two sources:
      (a) **empirical**, from our own History: forecast vs HRRR f00 wind error per model × altitude
      band × lead time, already captured every 6h for every site. It's calibrated to our sites and
      needs no new feed. (b) Ensemble members (GEFS, ECMWF ENS, ICON-EPS, GEM ens) via Open-Meteo's
      ensemble API, if pressure-level winds are on the free tier (unverified). Start with (a).
- [ ] Compute σ in **u/v components**, not speed/direction. Direction σ blows up as wind speed goes to zero,
      and the sim already interpolates in u/v. Convert to speed/direction only for display.
- [ ] **Score each isolated band**: predicted band drift σ ≈ σ_wind × Δt_band. z = |isolated
      delta| / σ_band. Colour bands by z (inside 1σ / 1-2σ / >2σ). In 2D, the 1σ region is an
      ellipse. A 1σ ellipse holds about 39% of outcomes, not 68%; 68% needs about 1.5σ. Label the colour
      classes by what they really contain.
- [x] **Local analysis file** (2026-12-04): `flight_analysis.py` via `analyze_real_flight.py ... --analysis`
      → `site/data/<site>/real_flights/analysis/<stem>_analysis.json` (gitignored). Per-fix re-anchored
      sims, 250 ft bands (gap bands flagged), accumulated deltas, track.
- [x] Flight analysis UI (2026-12-04, branch `flight-analysis`, local only): button in the real-flight
      box (only when the analysis file exists), analysis mode on the main page (collapsible panels:
      summary, by-altitude charts E/N velocity + miss + accumulated, band table with fixes + CSV),
      3D track + per-band arrows (gap bands dashed), weather/accuracy hidden, time set to launch
      rounded to 15 min, linked hover. Generated for Pawhuska, Hearne, J270, J435.
- [x] GPS descent smoothing before deltas (2026-12-04): `descent_smoothing.py`, Raw / Moving avg /
      2-pass avg / Low-pass buttons switching every view. Raw 1 Hz → smoothed 1 Hz → 250 ft bands.
      Per-phase detection relative to HRRR wind (Welch, octave background, Bonferroni, size > 2× GPS
      noise). Pawhuska main: swing ~25–64 s. Hearne drogue: CW circle 6.8 s, band correlation
      −0.45 → +0.2/+0.3. J270/J435 too short to test.
- [x] Delta wording and display (2026-12-04): "miss" → "delta" (Δ); 3D arrows at map scale; click an
      arrow to pin its band across charts and table. Band table reworked as drift speed/bearing,
      real vs sim airgram (radius = mph, feathers on opposite sides), Accum. Δ % of distance
      travelled; E/N components moved to tooltip, fix rows and CSV.
- [x] Shareable links (2026-12-04): `flight=HHMM&analysis=1&track=&band=` restore a flight with its
      analysis open. On the deployed site they need the analysis files published (see the
      publishing decision) to open the analysis.
- [ ] Pick a default track variant once compared (user to choose; raw for now). 2026-12-06 (user): keep all
      smoothing buttons; decide after community feedback.
- [x] ~~GPX vs KML test on Pawhuska (user, 2026-12-04): on hold.~~ Dropped 2026-12-06 (user): sticking with KML.
- [ ] Hutto Fluctus analysis: its raw fixes aren't in the samples the loader returns.
- [x] Re-publish Hearne/J270/J435 summaries with the GPS apogee velocity (published files predate it).
      Done 2026-12-04 (verified 2026-12-06): all three carry `apogee.horizontal_velocity_ftps`.
- [x] NMEA loader (2026-12-03): `load_nmea()` + CLI `nmea`, boost-blackout handling, fallback
      main-deploy detector. Pawhuska runs end to end (output to scratch only).
- [x] Publish Pawhuska's re-run summary (2026-12-04, user OK): from the GPS log, on main after merge.
- [x] Baro apogee from the Eggtimer xlsx when GPS misses apogee (2026-12-04): `load_eggtimer_xlsx()`,
      `nmea --baro-xlsx` → `analyze_partial_gps()`. Apogee velocity only with GPS fixes on both
      sides of apogee.
- [ ] Baro altitudes for GPS flights that *didn't* miss apogee (not wired: the CLI refuses rather than
      guessing). Also relevant to deltas: GPS altitude runs ~4% high vs baro on Pawhuska, which shifts
      which band a fix falls in. Decide whether bands use baro altitude when available.
- [x] Wind hours: analyze() blends fixed 11:00/13:00 profiles, clamped, so a 10:41 launch uses 11:00. Pick
      the bracketing hours from the launch time instead (affects every flight's re-sim).
      Done 2026-12-04: `hrrr_bracket()` picks the bracketing hours from the real time (hourly 8-17).
- [x] Summary output: a per-band delta table in the summary JSON. Publish derived per-band
      deltas only. The raw track stays private, as today.
      Done differently: per-band deltas live in the published analysis file (`analysis/<stem>_analysis.json`), not the summary JSON. ~~The raw track stays private~~: superseded 2026-12-04, the trimmed track is published in the standard KML and the analysis file.
- [x] Visualise: in 3D History, draw the real GPS descent (solid) against the modelled path
      (dashed), with the per-band delta shown where they diverge. In 2D, a small "delta by altitude"
      chart in the real-flight popup or list.
      Done 2026-12-04/05: 3D History draws the GPS track against model paths with per-band Δ arrows; the by-altitude charts sit in the Model analysis panel rather than the popup.
- [x] Re-run all 8 existing flights through it and write up the findings: which bands carry
      the error, whether it lines up with model level gaps or temperature inversions, and how much is
      rate mismatch. That write-up decides what to work on next.
      Done 2026-12-06: `docs/real-flight-findings.md`. 6 flights with tracks (Fluctus band numbers from its KML,
      mostly gap averages), 2 landing-only. Script kept out of the repo (scratchpad); offer to add it.
- [ ] Follow-ups from the write-up (2026-12-06), for the user to prioritise: (1) push flyers to enter
      measured rates (presets cost 36–3,078 ft, > median forecast error on 3 of 6 flights); (2) coast-to-drogue
      transition, first band after sim start worst on J270/J435/J450 (descent-physics plan, drogue CdA/β);
      (3) July/Aug stored wind profiles are coarse (Hearne forecasts: 2 levels, 0 and 2,231 ft), so Model
      analysis forecast paths on those dates are low-res: flag or backfill; (4) σ scoring must include the
      HRRR analysis's own band error (Pawhuska up to 13.7 mph); (5) store temperature per level to test
      inversions; (6) level spacing: no evidence, don't chase.
- [x] Keep it source-format-agnostic: the per-band core works on the existing `FlightSample`
      list, so every current loader (AIM XTRA, BlueRaven, Fluctus, Deluxe) benefits.
      Done via the standard KML (archived flight-kml-standard plan): every loader converts to KML and the analysis runs from that.

## Decisions
- 2026-12-04 (user): smoothing runs on the raw 1 Hz fixes, then bands are cut; never smooth the bands.
  All variants stay switchable in the UI; each must be statistically justified (detection test + size
  test), and a phase without a significant oscillation stays raw in every variant.
- ~~Proposal: smooth at a fixed ~30 s period~~ (superseded 2026-12-04: measured per flight and per
  phase; Pawhuska's swing turned out broad, ~25–64 s, and Hearne's drogue is a 6.8 s circle).
- 2026-12-04 (user): the fix-by-fix delta compares against the **HRRR "actual" only**, not forecasts
  (real flights are analysed after the fact, when the analysis exists), for now. The analysis
  blends the actual between the bracketing hours of the real descent time (10:00/11:00 for Pawhuska).
- 2026-12-04 (user): UI is a "Flight analysis" button on a clicked real flight. It loads the analysis
  onto the main page in collapsible panels, hides day-long weather that no longer applies, and
  sets time to the flight's. The analysis file is separate, loaded only on request, generated
  locally (`--analysis`), and gitignored for now. Arrows: real compared to sim, one per 250 ft band.
  Bands inside a GPS gap still get an arrow, dashed/faded, with the gap-average rate.
- 2026-12-04 (user): when GPS has no clean signal around apogee (common: lost lock under boost),
  baro apogee is valid and used, and there's no apogee velocity (the re-sim starts from rest).
- ~~2026-12-03 (user): GPS tracks and fix-by-fix deltas stay **local only**, never published.~~ — superseded
  2026-12-04 (user): flights are converted to standard KML, trimmed rail → landing with site GPS
  stripped, and published (senders approved). Raw logs stay local. See [flight-kml-standard.md](flight-kml-standard.md).
- 2026-12-03 (user): measure and explain deltas on real flights **before** building any
  probabilistic zone. There isn't enough clean real-flight data yet to calibrate predictions.
- 2026-12-03 (user): a band is the span between consecutive tracker fixes. The model is flexible
  (start alt, end alt, rate or duration in; expected delta out), not tied to the 50 ft sim grid.
- ~~A separate `drift_segment()` function~~: superseded 2026-12-03 (user): there should be no separate
  function. The main descent function (`simulate()`, mirrored in JS) does it, with a 50 ft default.
- 2026-12-03 (user): isolated per-band deltas (sim vs real displacement for each band alone),
  not only accumulated deltas. Shown as a map along the path and as a table, later coloured by σ.
- 2026-12-03: per-band σ is used to **score real-flight deltas**. It does not un-defer
  probabilistic zones. The empirical σ table is a building block that plan can reuse later.
- Each model is compared on its own. Profiles are never blended to find shear (that would muddy
  attribution). The HRRR f00 analysis is compared as a separate "actual" member.
- 2026-12-04 (user): percentages in the band table. Δ ÷ band drift was rejected: it goes past 100%
  in light wind. Speed % / direction-error columns (with a "variable" cutoff for light wind) were
  proposed, then dropped once the real-vs-sim airgram was in: the user feels it "solves the %
  problem" by showing relative speed and direction directly. The only % kept is accumulated Δ ÷
  distance travelled (only grows, so stable when the track doubles back). Pawhuska 2-pass: 4.0% of
  13,721 ft at landing.
- 2026-12-04 (user): a vector "Δ mph" reads as a speed error that isn't there when only the
  direction differs. The table shows Speed Δ (signed mph) and Direction Δ (°, cw/ccw; "light" when
  either drift is under 6 kt, the METAR variable limit). The vector stays as Δ ft (position error)
  and as the colour scale, labelled "speed + direction".
- 2026-12-04 (user): the landing delta has the same problem. It's shown as a split: distance from
  pad (farther/closer) and bearing (cw/ccw), with the points-apart figure kept. The pad (rail) is
  the reference, as on the map.

## Detours
- (none yet)

## Open questions
- ~~Band size: fixed grid or model levels?~~ Answered 2026-12-03 (user): isolated deltas are
  computed per tracker fix interval, whatever its altitude span and rate, via `simulate()` (one phase per fix interval). The
  50 ft step is only the forecast sim's internal resolution. Still open: whether to also show an
  aggregated view (250-500 ft or model level gaps) to see past per-fix GPS noise.
- ~~Which of the 7 flights have clean enough GPS?~~ Triaged and resolved 2026-12-03 (table above). The
  extra hutto CSV is a duplicate export. Pawhuska's main opened just below apogee.
- Should the BALLS-specific backtest ([high-altitude-backtest.md](high-altitude-backtest.md))
  reuse this per-band core? It should. That plan's implied-wind task becomes a special case of this one.

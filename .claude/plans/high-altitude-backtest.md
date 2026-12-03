Status: backlog
Priority: medium
Type: new-feature
Last updated: 2026-12-03

# High-altitude backtest: real BALLS tracks vs. reanalysis winds

## Context
Imported 2026-12-03 from a 2026-09 planning session. Two past BALLS flight tracks
were analysed without splashcast. The drag law and the stopping-distance crossover both
held up against the real data (results in
[research/high-altitude-descent-physics.md](research/high-altitude-descent-physics.md),
"Validation"). What's still missing is the **forecast-vs-actual** half: archived winds for the
flight times, re-simulated through splashcast, compared against the GPS landing points. It
also needs a way to back out implied wind per altitude band from the track. This is how we
find out whether forecast error or physics error dominates the miss distance, and which
items in [descent-physics-upgrade.md](descent-physics-upgrade.md) earn their keep.

The raw tracks are flyers' own data and are **not committed**. The user holds them locally.
Import them through the same gitignored path real-flight files already use.

## Tasks
- [ ] Get a GPS-locked "actual" that reaches above HRRR's ceiling. Start with **GFS/GDAS
      f00** (same Herbie path as `pull_historical.py`). Evaluate **ERA5** (needs a free CDS key,
      hourly) and **MERRA-2** as alternatives.
- [ ] Pull radiosondes from Reno/Elko/Desert Rock as an independent observational check
      (00Z/12Z only, so watch for staleness against the flight time).
- [ ] Fold the session's standalone checks into `analyze_real_flight.py` instead of
      duplicating them. It already has segmentation, `check_density_scaling()` and
      `boost_angle_from_vertical()`. Add: implied β per altitude band, main-opening detection from
      the β collapse, and horizontal velocity + S per band.
- [ ] Track loader for KML (Google Earth) exports, both shapes seen: per-point timestamps, and
      phase-labelled folders with no timestamps. Handle **MSL tracks vs. AGL reports**, and
      trim non-flight logging before and after the flight.
- [ ] Re-simulate each flight with its real apogee state (altitude **and** horizontal velocity)
      and the archived winds. Compare the predicted landing point and descent time series to the track.
- [ ] Implied-wind back-out: differentiate the track and subtract the canopy/free-fall component
      to get the wind the vehicle actually saw per band (valid only where St ≪ 1). Compare that to
      the analysis winds. Adapt the GMD 2024 radiosonde method instead of starting from scratch.
- [ ] Use miss distance and implied-wind error to rank the descent-physics-upgrade tasks.
- [ ] Data ask for future flyers (generic, for whoever is flying): exact launch time, full GPS
      track, drogue/main deploy altitudes, stage separation/ignition times, and **rate-gyro/IMU
      data across separations**. GPS often loses lock under boost, and only a gyro can tell
      separation tip-off from weathercocking.

## Decisions
- Physics validation didn't need splashcast and is done (2026-09-15). This plan covers only
  the forecast-vs-actual comparison and the tooling to repeat it.
- Open-Meteo's archive API doesn't serve pressure levels (it returned nulls), so it isn't a
  backtest source.
- Coriolis isn't something to validate from one flight (200–400 m against kilometres of drift).
  It would take many flights and a systematic eastward residual.

## Detours
- (none yet)

## Open questions
- Do you want to collect more past BALLS tracks (other flyers or years) before building the
  loader, or build against the two you have?
- Where do the private tracks live locally, and should their derived numbers (no raw tracks)
  be allowed into `pipeline/data/` or published History, or stay offline only?

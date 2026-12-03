Status: backlog
Priority: high
Type: new-feature
Last updated: 2026-12-03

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

## Tasks
- [ ] Per-band comparison in `analyze_real_flight.py`: resample the GPS descent to the
      sim's altitude grid (or each model's real levels), and record the real horizontal position
      and velocity per band against the modelled path, for the HRRR-analysis "actual" and each
      forecast model, all driven by the same real apogee, real rates and real launch time.
- [ ] **Re-anchored deltas.** Restart the sim from the real GPS position/velocity at the top of each
      band, and measure only that band's error. This separates error that *enters* in a band from
      error inherited from above. That's what points at a specific shear layer or altitude.
- [ ] **Implied wind per band.** Where the vehicle is wind-locked (St ≪ 1, i.e. under main and
      most of the drogue at normal altitudes), track velocity ≈ wind. Back out the real wind
      per band and compare it with each model's wind at that altitude: speed error, direction error,
      and whether a direction change in the real track falls *inside* a model's level gap.
- [ ] Feed the real apogee horizontal velocity (from GPS) into the re-simulation via
      `apogee_vel_ftps` (follow-up from descent-physics-upgrade, which currently passes zero for
      real flights).
- [ ] Descent-rate check per band: measured vs. the rate the sim used (`check_density_scaling()`
      already does part of this). Rate error also shows up as position error, so separate it out.
- [ ] Data-quality flags per flight and per band: GPS fix gaps, satellite count, sample rate,
      barometric vs GPS altitude disagreement. Exclude or down-weight bad bands instead of
      letting one dropout look like a shear layer. Use GPS positions, never a board's INS-derived
      velocity, unless it's verified against the board's sensor limits (see the retired BlueRaven
      unit in memory).
- [ ] Summary output: a per-band delta table in the summary JSON. Publish derived per-band
      deltas only. The raw track stays private, as today.
- [ ] Visualise: in 3D History, draw the real GPS descent (solid) against the modelled path
      (dashed), with the per-band delta shown where they diverge. In 2D, a small "delta by altitude"
      chart in the real-flight popup or list.
- [ ] Re-run all 7 existing flights through it and write up the findings: which bands carry
      the error, whether it lines up with model level gaps or temperature inversions, and how much is
      rate mismatch. That write-up decides what to work on next.
- [ ] Keep it source-format-agnostic: the per-band core works on the existing `FlightSample`
      list, so every current loader (AIM XTRA, BlueRaven, Fluctus, Deluxe) benefits.

## Decisions
- 2026-12-03 (user): measure and explain deltas on real flights **before** building any
  probabilistic zone. There isn't enough clean real-flight data yet to calibrate predictions.
- Each model is compared on its own. Profiles are never blended to find shear (that would muddy
  attribution). The HRRR f00 analysis is compared as a separate "actual" member.

## Detours
- (none yet)

## Open questions
- Band size: a fixed grid (e.g. 500 ft), or each model's own level boundaries? The latter
  shows directly whether errors cluster inside level gaps.
- Which of the 7 flights have clean enough GPS through the descent to use? Triage needed.
- Should the BALLS-specific backtest ([high-altitude-backtest.md](high-altitude-backtest.md))
  reuse this per-band core? It should. That plan's implied-wind task becomes a special case of this one.

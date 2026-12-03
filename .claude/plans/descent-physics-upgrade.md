Status: backlog
Priority: medium
Type: refinement
Last updated: 2026-12-03

# Descent physics upgrade: vector wind easing, shear, apogee velocity, Coriolis

## Context
Imported 2026-12-03 from a 2026-09 planning session (no repo access at the time).
It started as BALLS-only physics but turned out to apply to **every site**. Today's
`simulate()` (`pipeline/splash_zones.py`) and `simulateDrift()`/`simulateDriftPath()`
(`site/assets/js/app.js`) lock the vehicle to the local wind instantly (`x += u·dt`). They
interpolate wind in polar form (speed and direction separately) and take only an apogee
*altitude*. With a 100 fps drogue, modelling horizontal velocity as *relaxing* toward the
wind moves the landing point 48–53 m on a 10k ft flight and 132–135 m at 40k ft. How the
profile is represented (smoothing shear away) adds 82 m and 204 m on top of that, independently.
Full derivations, tables and the symbol→code naming convention are in
[research/high-altitude-descent-physics.md](research/high-altitude-descent-physics.md).
The reference implementation is in `research/reference-model/descent_model.py`.

Suggested order (from the session, adjusted after the repo check): ~~wind-convention audit
first~~ (already correct, see Decisions) → vector interpolation → relaxation → apogee
velocity vector → Cd/CdA inputs → Coriolis → adaptive stepping → velocity data export.

## Tasks
- [ ] Add a regression test pinning the FROM-direction convention (a 270° wind must drift
      east), in both Python and JS. The convention is already correct today. This test guards it.
- [ ] Interpolate the wind profile in **u/v components**, not speed + circular direction.
      Polar interpolation through a reversal sweeps around at near-full speed. Component
      interpolation passes through ~0, which is physical.
- [ ] Look at vertical wind resolution low down (height-level winds at 80/120/180 m etc. are
      already pulled). Finer resolution low is worth about 10× more than finer resolution high.
- [ ] Horizontal **relaxation** toward the wind, using drag on the relative velocity vector:
      `a = -(rho·|Vrel|/2β)·Vrel`. Apply it at all altitudes. Split on the Stokes number
      (St = S/L, S = 2β/ρ): St ≪ 1 keeps the cheap wind-locked path, St > 1 integrates.
- [ ] Test case: a directional-reversal layer must drive velocity through zero and out the
      other side, not just decay toward it.
- [ ] Accept an **apogee velocity vector** (default zero horizontal), not just an altitude. It's
      the dominant term for lofted flights (vertical drop from 400k: 5.2 mi; with 1,000 m/s horizontal: 93.5 mi). The
      rocketry integration's `ASCENT_RESULTS` already carries per-model ascent paths, so derive the
      vector at apogee from the last path samples where available.
- [ ] Make drogue **CdA** (or β) explicit for high flights. Above the canopy phase, descent rate becomes an output
      rather than an input. Keep today's rate inputs as the UI for normal flights and derive
      β from them (β = v²ρ/(2g)).
- [ ] Cd(Mach) curve, or at least separate subsonic/transonic/supersonic regimes, for the
      free-fall phase. A single Cd is off by 2–4× across Mach 4 → 0.05.
- [ ] Switch regimes based on dynamic pressure (q·CdA/m < 0.001·g), not on an altitude cutoff.
- [ ] Coriolis: the full `-2Ω×v` (not the f-plane `2Ωsinφ` shortcut), using latitude from the site
      record. About 538 m east from 400k ft at Gerlach, about 610 m at a 31°N Texas site, about 1 m at 10k ft.
- [ ] RK4 with adaptive steps. Interpolate deploy/separation crossings within the step rather than
      snapping to a step boundary. This is for speed and cleanliness, **not** accuracy (5 m → 500 m steps moves the landing point by 26 m).
- [ ] Keep the Python and JS ports in lockstep (same <1e-6 parity check as today).
- [ ] Velocity data: log altitude, vx/vy/vz, Mach, q and ρ per step. Add velocity-vs-altitude/time
      charts and CSV/JSON export.
- [ ] Re-run the accuracy table and the existing real-flight comparisons
      (`analyze_real_flight.py`) before and after, and record the deltas in the CHANGELOG.

## Decisions
- 2026-12-03 (user): this goes first, ahead of the Black Rock site. Shear layers and stopping
  distance affect every altitude, and horizontal velocity at apogee (from real flights, and
  from the rocketry sim's tip-over data) has to bleed off through drag instead of being ignored.
- ~~Wind-direction convention audit is the highest-risk item; do it first~~ — superseded
  2026-12-03: checked, `u = -spd·sin(dir)`/`v = -spd·cos(dir)` in both
  `splash_zones.py` and `app.js` is correct for Open-Meteo's FROM convention. Only a
  regression test remains.
- Relaxation applies at all altitudes, not just high up. With fast drogues the error is real at
  10k–40k ft. Below about 50 fps, instant lock is defensible.
- Point-mass 3-DOF only: no attitude, lift, or canopy pendulum. Those are below the wind
  forecast's own noise floor.
- Naming follows the research file's symbol table (SI internally, unit-suffixed
  non-SI names, Greek spelled out).

## Detours
- (none yet)

## Open questions
- Should the more expensive integrator also run server-side in `splash_zones.py` for the
  published zones/History, or only client-side, with Python kept for `analyze_real_flight` parity?
- UI for the apogee velocity vector when no rocketry sim has been run: hidden behind an
  "advanced" control, or only ever coming from the sim?
- Does any of the ascent-side wind coupling (see the research file's Ascent section) belong
  in splashcast, or is it the rocketry simulator's job? Splashcast only consumes the ascent path.

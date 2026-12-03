# High-altitude descent physics — research notes

Imported 2026-12-03 from a planning session held 2026-09-14 → 09-23 on another
machine, without the repo checked out. This is **reference material, not a
feature file** — the actionable work lives in the feature files that link here:

- [black-rock-high-altitude-site.md](../black-rock-high-altitude-site.md)
- [descent-physics-upgrade.md](../descent-physics-upgrade.md)
- [high-altitude-backtest.md](../high-altitude-backtest.md)
- [multi-stage-recovery.md](../multi-stage-recovery.md)

All modelled numbers below come from sensitivity runs on a **synthetic** wind
profile with placeholder drag curves. The ratios and signs hold up; the
absolute values don't. Swap in real Cd curves and real winds before trusting
any absolute number. The scripts that produced them are in
[`reference-model/`](reference-model/) (pure stdlib Python; re-run
2026-12-03 and confirmed to reproduce the tables below).

## Checked against the repo (2026-12-03)

The original session never saw the code. Its assumptions, compared with the code as it is now:

| Session assumption | Actual code | Verdict |
|---|---|---|
| Wind-direction convention might be backwards ("highest-severity bug class") | `splash_zones.py:180` and `app.js:4888` both use `u = -spd·sin(dir)`, `v = -spd·cos(dir)` — correct for meteorological FROM direction | **Already correct.** Keep a regression test; no fix needed |
| Wind applied 1:1, no relaxation | `simulate()`/`simulateDrift()` add `wind × dt` per slice — instant wind lock | Confirmed gap |
| Pressure-level profile linearly interpolated | `interp()` linearly interpolates **speed and direction separately** (circular for direction), not u/v components | Confirmed. Worse than the session thought: polar interpolation through a reversal rotates at near-full speed instead of passing through ~0, which a component interpolation would do |
| Wind above the top data level | `interp()` holds the top level's wind constant above it | Differs from the plan's "zero wind above the data ceiling" default |
| Fixed 50 ft step | `config.DESCENT_STEP_FT = 50.0` | Confirmed (step size is not an accuracy problem, see below) |
| ISA only valid to ~50k ft | Two-layer ICAO model (troposphere + isothermal stratosphere), comment says "NOT valid" past roughly Argonia's 50,000 ft waiver | Confirmed |
| Descent is a terminal-velocity model | `descent_rate_at()` scales a ground rate by `1/sqrt(ρ)` | Confirmed; breaks above ~80k ft where the vehicle runs up to 2× terminal |
| No Coriolis | none | Confirmed |
| (not considered) | Global `config.SITE_TZ = "America/Chicago"`, used by pulls, `splash_zones`, `analyze_real_flight` | **New blocker** for a Pacific-time site |
| (not considered) | The rocketry integration already returns per-model ascent paths and apogee offset | Natural source for an apogee **velocity vector** |

## The central criterion: stopping distance and Stokes number

With β = m/(Cd·A) the ballistic coefficient, the horizontal mismatch between
vehicle and wind decays with relaxation time τ = 2β/(ρ·Vrel). In altitude terms
the **stopping distance** is

    S = 2β / ρ            (independent of descent rate)
    St = S / L            (L = wind-layer thickness)

St ≪ 1: the body is wind-locked and at terminal velocity, so the current
model is right. St > 1: it keeps its own horizontal momentum and needs to be
integrated. With a drogue out from apogee the crossover is around
60,000–80,000 ft. Under a main at the playa, S ≈ 3 m. For a bare airframe at
100k ft, S is 117–409 km.

Drogue from apogee: S ≈ 866 m at 60k ft, 2.5 km at 80k ft, 6.5 km at 100k ft.

Large directional mismatch raises |Vrel| above the descent rate, so
S = (2β/ρ)·(V/|Vrel|). 2β/ρ is a conservative upper bound.

## Symbols → code names

Standard symbols only, no invented notation. SI internally. Any non-SI
variable carries its unit (`altitudeFt`, `descentRateFps`). Greek is spelled
out in lowercase, physical constants are `SCREAMING_SNAKE`, and functions are
named for what they return (`stoppingDistance(beta, rho)`).

| Symbol | Meaning | Units | Code |
|---|---|---|---|
| β | ballistic coefficient m/(CdA) | kg/m² | `beta` |
| τ | relaxation time 2β/(ρV) | s | `tau` |
| S | stopping distance 2β/ρ | m | `stoppingDistance` |
| St | Stokes number S/L | – | `stokesNumber` |
| L | wind-layer thickness | m | `windLayerThickness` |
| ρ | air density | kg/m³ | `rho` |
| Cd | drag coefficient | – | `cd`, `cdAtMach()` |
| A | reference area | m² | `refArea` |
| Ma | Mach number | – | `mach` |
| a | speed of sound | m/s | `speedOfSound` (never bare `a`) |
| q | dynamic pressure ½ρV² | Pa | `dynamicPressure` |
| Vrel | air-relative speed | m/s | `vRel` |
| u, v, w | **wind** E/N/up | m/s | `windU`, `windV`, `windW` |
| Vx, Vy, Vz | **vehicle** velocity E/N/up | m/s | `vx`, `vy`, `vz` |
| Z / H | geometric / geopotential altitude | m | `altitudeM` / `geopotentialM` |
| Lb, Tb, pb | layer lapse / base temp / base pressure | K/m, K, Pa | `lapseBase`, `tempBase`, `pressBase` |
| γ | ratio of specific heats (1.4) | – | `GAMMA` |
| R*, M, g0 | gas constant, molar mass of air, std gravity | | `R_STAR`, `MOLAR_MASS_AIR`, `G0` |
| Ω | Earth rotation rate | rad/s | `OMEGA_EARTH` |
| φ / λ | latitude / longitude | rad | `latRad` / `lonRad` |

Collisions to watch for: M means molar mass and Mach (written Ma for Mach); L means lapse rate
and layer thickness; a means speed of sound and acceleration; u/v/w are reserved
for wind and never used for vehicle velocity. Λ was used in an earlier draft and retired
(invented notation, too close to λ for longitude).

## Equations of motion (3-DOF point mass, ENU at the pad)

    state   = [x, y, z, vx, vy, vz]
    air_rel = (vx - windU(z), vy - windV(z), vz)
    Ma      = |air_rel| / a(z)
    beta    = m / (Cd(Ma) · A)
    a_drag  = -(rho(z) · |air_rel| / (2·beta)) · air_rel
    a_grav  = (0, 0, -G0 · (Re/(Re+z))²)
    a_cor   = -2 · Ω × v,  Ω = OMEGA_EARTH · (0, cosφ, sinφ), OMEGA_EARTH = 7.292115e-5
              a_cor.x = -2(Ωcosφ·vz - Ωsinφ·vy)
              a_cor.y = -2(Ωsinφ·vx)
              a_cor.z = +2(Ωcosφ·vx)

RK4. Adaptive dt = min(Δz_target/|vz|, Δv_target/|a|), clamped. Deploy and
separation events change β discontinuously. Find the crossing by
interpolating within the step and split the step there. Snapping to a step
boundary was the only source of non-monotonic noise in the convergence test.

Go ballistic based on **dynamic pressure**, not altitude: q·CdA/m < 0.001·g.

## Atmosphere: US Standard Atmosphere 1976 (to 86 km)

Convert geometric to geopotential first: h = R·z/(R+z), R = 6,356,766 m.

| Base h (m) | Tb (K) | Lb (K/m) |
|---:|---:|---:|
| 0 | 288.15 | −0.0065 |
| 11,000 | 216.65 | 0 |
| 20,000 | 216.65 | +0.0010 |
| 32,000 | 228.65 | +0.0028 |
| 47,000 | 270.65 | 0 |
| 51,000 | 270.65 | −0.0028 |
| 71,000 | 214.65 | −0.0020 |
| 84,852 | 186.946 | 0 |

    T = Tb + Lb(h - hb)
    p = pb·(Tb/T)^(G0·M/(R*·Lb))        Lb ≠ 0
    p = pb·exp(-G0·M·(h-hb)/(R*·Tb))    Lb = 0
    rho = p·M/(R*·T);  a = sqrt(1.4·287.05·T)
    G0 = 9.80665, M = 0.0289644, R* = 8.31432

Above 86 km an exponential tail with a scale height of about 6 km is enough. Its only job is to avoid NaNs.

## Modelled findings (25 kg, 6 in airframe, 400k ft apogee, drogue at apogee CdA 0.5 m², main 1,500 ft AGL, playa 3,906 ft, lat 40.87°)

- **Horizontal velocity at apogee is the dominant term.** A vertical drop drifts
  5.2 mi. The same drop carrying 1,000 m/s horizontally at apogee drifts 93.5 mi, with
  descent time barely changing (10.5 → 10.7 min). The entry condition has to be a
  velocity vector, not just an altitude. Flights that carry an active vertical-orientation
  system largely remove this term, but stages that separate with a lateral kick don't.
- **Recovery configuration sets the drift, more than the wind model does.** Deploying the drogue at apogee vs.
  coming in ballistic: 10.5 vs 4.0 min, 5.09 vs 0.77 mi. Drogue CdA alone:

  | CdA | β | peak speed | peak q | at | descent | drift |
  |---:|---:|---:|---:|---:|---:|---:|
  | 0.2 m² | 125 | 2,580 mph | 7,660 Pa | 90,500 ft | 7.6 min | 3.32 mi |
  | 0.5 m² | 50 | 2,455 mph | 2,791 Pa | 110,000 ft | 10.5 min | 5.09 mi |
  | 1.0 m² | 25 | 2,358 mph | 1,261 Pa | 125,100 ft | 13.8 min | 6.99 mi |
  | 2.0 m² | 12 | 2,262 mph | 566 Pa | 141,400 ft | 18.6 min | 9.66 mi |

- **Deploying at apogee keeps loads low.** Peak q is 2,791 Pa at 110k ft, vs. about
  200,900 Pa at 31k ft for a ballistic return with a low deploy (72×). The largest
  deceleration is the main opening near the ground (about 24 g, instant-inflation upper bound).
  An early draft assumed a 30k ft drogue deploy. That was wrong. These are Class 3
  flights with committee-reviewed recovery plans, and the drogue comes out at apogee.
- **"No air above 120k ft" only holds for slow bodies.** A bare hypersonic body first
  exceeds 0.01 g of drag at 185–206k ft. With a drogue out from apogee it's 267.7k ft.
- **Wind above the data ceiling.** Still air vs. held wind is worth about 7 m for a bare body and
  about 250 m with a drogue from apogee (23% of the descent is up there). Zero wind is the
  honest default. Show it as a labelled band.
- **Step size is not the problem.** Going from 5 m to 500 m steps moves the landing point by about 26 m,
  against 500–1,000 m from physics assumptions.
- **Cd(Mach) and reference area matter more than the integrator.** A single subsonic Cd is off by
  2–4× across Mach 4 → 0.05. Stable vs. tumbling moves β by 3× and impact speed from
  366 to 760 mph. Get the curves from RASAero, OpenRocket, or measurement.
- **Coriolis:** 538 m east and 6 m north at Gerlach over a 10.5 min descent, and about 1 m for a
  10k ft flight. The dominant term is Ωcosφ acting on **vertical** velocity, not the
  meteorological f = 2Ωsinφ, so the deflection *grows* toward the equator:
  0° → 712 m, 31°N (Texas) → 610 m, 40.87°N → 538 m, 50°N → 456 m, 65°N → 301 m.
  Implement the full −2Ω×v. The f-plane shortcut gets the trend backwards. The textbook
  free-fall formula (⅓Ωcosφ·g·t³) doesn't apply because drag bleeds the deflection off.
- **The terminal-velocity regime.** Above about 200k ft the vehicle is far below terminal speed. Between 150k and 100k ft it
  overshoots to roughly 2× terminal. Below about 80k ft it is quasi-terminal and wind-locked, which is the regime the existing
  model already handles.

## Wind is a vector; shear layers push back

    V_rel  = V_vehicle - W_wind
    a_drag = -(rho·|V_rel| / 2β) · V_rel

- With wind 10 mph toward 060 and the vehicle at 40 mph toward 050, Vrel is 30.2 mph toward 046.7. Drag
  pushes back along 226.7, not along the vehicle's own reciprocal. Within about 30 s the vehicle reaches 10 mph toward 060.
  Under quadratic drag the *direction* of Vrel never rotates, only its magnitude
  shrinks. In velocity space the vehicle's velocity moves along a straight line to the wind vector.
- **An opposing layer adds to Vrel, it doesn't cancel.** 20 mph east into 10 mph west gives Vrel = 30 mph, so the force is 2.25× that
  of calm air. The vehicle has to pass through zero and reverse. Under a 20 fps main that
  takes about 0.6 s (90%). Under a high drogue it takes far longer.
- **Easing error (relaxation vs. instant lock), 100 fps drogue, 20 fps main at 1,500 ft:**

  | Apogee | smooth profile | sharp shear | profile shape alone |
  |---:|---:|---:|---:|
  | 10,000 ft | 53 m | 48 m | 82 m |
  | 40,000 ft | 135 m | 132 m | 204 m |
  | 370,000 ft | 323 m | 383 m | 619 m |

- **The error scales with drogue rate** (40k ft flight, sharp shear): 20 fps → 14 m, 50 → 47,
  75 → 84, 100 → 132, 150 → 216, 200 → 302, 300 fps → 459 m. Below about 50 fps, instant
  lock is defensible.
- **How the profile is represented** (smooth vs. realistic sharp features) is a separate, independent
  error about 1.5× the easing error. Interpolating across widely spaced pressure levels smooths
  away real shear. Finer vertical resolution low down is worth about 10× more than finer resolution high up.

## Ascent: wind coupling on the way up

Drag alone barely couples during boost (S = 313k ft at 60k ft for a sustainer). But
if the body axis is misaligned with the airflow, the fins generate a normal force. With
CNα ≈ 15/rad against Cd ≈ 0.4, that is 38× the coupling:

    du/dt = -(rho·|V_rel|·K / 2m) · u_rel
    K = Cd·A            drag only
    K = (Cd + CNα)·A    with angle of attack

| Altitude | S, drag only | S, with AoA |
|---:|---:|---:|
| 40,000 ft | 120,332 ft | 3,126 ft |
| 60,000 ft | 313,227 ft | 8,136 ft |
| 80,000 ft | 824,499 ft | 21,416 ft |

Attitude determines the sign. With a 120 mph jet at 60k ft, horizontal velocity at apogee is: drag only, 3.9 mph
downwind. Free weathercocking (α→0, thrust tilted into the wind), **3.9 mph upwind**.
Attitude held vertical (persistent α), **21.3 mph downwind**. Held vertical, moving the jet's altitude:
40k → 1.4 mph, 60k → 21.3, 80k → 38.6. Momentum picked up high survives to apogee.

Scale: 20–40 mph, vs. the 140–230 mph that thrust along a tilted axis produced on the
measured flights, so it's second-order unless attitude is held vertical through a strong high jet.
**GPS displacement angle is not attitude.** A track mixes thrust direction, normal
force, drag coupling and wind carry. A rate gyro can tell them apart. GPS can't.
Caveats: rough stage Δv (modelled apogee 91.6k ft), assumed CNα, single Gaussian jet.

## Validation against real flights (no wind data needed)

Two past BALLS flight tracks were analysed. The raw tracks are flyers' own data, held
privately and not committed. Only derived numbers are kept here.

**Flight A: BALLS, 2018-09-21, ~17:25 UTC, two-stage, per-point timestamps.**
Apogee 163,537 ft MSL, 12.0 min descent, landed 2.84 mi at bearing 207°.
(The raw file also contains hours of non-flight logging after recovery. Extract the
flight window before use.)
- Implied β = v²ρ/(2g) from the measured descent rate holds at **34.5 kg/m² ±7%** from 45k ft down
  through the drogue phase, across a 5× change in density. That validates the drag law. It then drops
  4.6× in the 8k–5k ft band, which is the main opening, detected from physics alone. Above 100k ft
  β scatters (13–49) as expected, because the vehicle isn't at terminal velocity.
- **The coupling crossover shows up in the track.** Above 100k ft the vehicle moves 115–158 mph toward about 235° (S = 8–16 km, so this is
  ballistic carry, not wind). Below 60k ft it moves 41–45 mph toward about 080° (S ≤ 347 m, so this is a jet stream).
  It passed through near-zero horizontal speed at about 88k ft. The vehicle went about 6.2 mi SW and was carried about 3.3 mi
  back NE. Total path 10.15 mi, net 2.84 mi. Absorbing the 140 mph took 160 s and about 84k ft
  of altitude.
- **The upper stage added the lateral velocity.** It was under 10 mph before the motor-2 GPS gap (36–76 s,
  48.9k → 145k ft) and a steady 158–165 mph toward about 230° after. Displacement across the gap
  (9,751 ft in 40 s) implies the lateral velocity was established early and stayed flat,
  which rules out a progressive arc from a CG offset. The cause was tilt before ignition or a kick at ignition.
  The fix count dropped to 5 satellites just before dropout, so the receiver lost lock under boost.
- Coriolis isn't detectable from one flight (200–400 m expected, against 4.58 km of drift).

**Flight B: BALLS-28, 2019-09-21, two-stage, phase-labelled track with no timestamps.**
Matched the published flight report on three counts: apogee 142,109 ft AGL (146,058 MSL
− 3,949 pad), main deploy about 2,985 ft AGL (published 3,000), recovery about 9.0 mi (published
9.1). Drogue deployed at apogee.
- The vehicle was tilted **8.47°** during the first coast and flew **7.24°** through the second burn, with
  straightness 1.00. So it was already tilted during the coast, then thrust straight along the tilt
  (first stage weathercocks, then nothing corrects it once it's up high).
- Horizontal velocity at burnout: downrange ÷ coast time gives about 230 mph, which is robust across drag
  assumptions. Tilt trig with the published peak speed of 3,545 ft/s gives about 305 mph. Apogee is probably
  200–280 mph. About 5.4 mi downrange at apogee, plus about 3.6 mi of drogue drift.
- Reports are in **AGL**, while tracks are in **MSL**. That's a unit trap for any import.

**Tilt → lateral velocity** (Δv = 3,000 fps stage): 2° → 71 mph, 5° → 178, 8° → 285,
12° → 425 mph.

## Wind data above 50 hPa

Approximate altitudes: 50 hPa ≈ 68k ft, 10 hPa ≈ 102k ft, 1 hPa ≈ 156k ft, 0.01 hPa ≈ 262k ft.

- HRRR model top is 20 hPa and RAP's is 10 hPa (50 levels). The top levels are a sponge layer, so HRRR is
  trustworthy only well below 68k ft. **GFS** is the operational model that reaches meaningfully higher.
- "Actual" sources beyond HRRR f00, roughly in order of effort:
  - **GFS/GDAS f00 analysis.** Same Herbie path as HRRR, much higher ceiling.
  - **ERA5.** Hourly, 31 km, 37 pressure levels to 1 hPa, 137 model levels to 0.01 hPa. Needs a
    free Copernicus CDS key. This is the standard used in the radiosonde-drift literature.
  - **MERRA-2.** Hourly, 50 km, 42 levels with the finest stratospheric spacing (NASA GES DISC).
  - **Radiosondes** (real observations, 00Z/12Z, to about 100k ft). Nearest stations to Black Rock: Reno,
    Elko, Desert Rock. Mind the time offset: a 12Z sounding is 5.4 h stale for a 17:25Z flight.
- Open-Meteo's archive API returned nulls for pressure levels (checked 2026-09-15). It doesn't
  serve them, so it can't be the backtest source.

## Method sources

- Balloon drift estimation and improved position estimates for radiosondes, GMD 2024 —
  https://gmd.copernicus.org/articles/17/3783/2024/ (ascent-only, assumes 1:1 coupling; useful
  for its layer-integration structure, hypsometric pressure→altitude conversion, and as an error floor: 2.5 km
  RMSE in the troposphere, up to 12 km in the stratosphere, even with perfect coupling).
- AGAS 2000 precision airdrop (CARP/JPADS-style layered wind tables) —
  https://nps.edu/documents/106608270/107784480/AGAS+-+Jorgensen+-+The+AGAS+2000+Precision+Airdrop+System.pdf/2fe82825-994b-4852-96c2-e978ac9516a2
- Parafoil aerodynamic-coefficient identification —
  https://www.tandfonline.com/doi/full/10.1080/00051144.2022.2145697
- US Standard Atmosphere 1976.

## Reference model scripts (`reference-model/`)

- `descent_model.py`: 3-DOF RK4 with USSA76, Cd(Mach) curves (stable, tumbling, canopy), Stokes
  helpers, Coriolis, adaptive dt, event splitting. Uses the symbol naming above, so the port to JS is mechanical.
- `run_apogee_drogue.py`: the corrected drogue-at-apogee scenario (CdA table, loads).
- `shear_sensitivity2.py`: easing vs. profile-shape error, swept across drogue rates.
- `ascent_wind.py`: ascent coupling under drag-only, free-weathercock and held-vertical attitude.

Run from that folder: `python3 run_apogee_drogue.py`. They use only the standard library, with no project imports.

Status: deferred
Priority: low
Type: new-feature
Last updated: 2026-12-03

# Probabilistic landing zones (deferred)

## Context
Discussed 2026-12-03. Today's zone is the convex hull of one landing point per model. That's an
honest "range of outcomes the models gave", but it carries no probability, and one outlier model
stretches it. Professional practice (sounding-rocket dispersion analysis, range safety, military
airdrop, balloon landing predictors) keeps three sources of uncertainty separate and pools the
results into probability contours or 1/2/3-sigma ellipses.

**Deferred** (user, 2026-12-03): there isn't enough clean real-flight data to calibrate a
probability claim. Prerequisite: [real-flight-path-deltas.md](real-flight-path-deltas.md), to
understand where and why the model misses before modelling the uncertainty. Revisit once there
are enough clean GPS flights to test whether a "90%" contour really holds about 90% of landings.

### Evidence gathered (2026-12-03)
How much of the model-to-model disagreement is just level spacing? Test: GFS's own profile resampled
at the other model's altitudes, re-simulated. Last 3 captures × all sites × all hours, 80/20 fps:

| GFS vs. | Apogee | Median gap | Spacing-only | Spacing share |
|---|---|---:|---:|---:|
| ARPEGE | ≤10k | 469 ft | 30 ft | 6% |
| GEM | ≤10k | 565 ft | 34 ft | 7% |
| ICON | ≤10k | 522 ft | 51 ft | 9% |
| ECMWF | ≤10k | 636 ft | 163 ft | 26% |
| ICON | site max | 1,443 ft | 169 ft | 18% |
| ECMWF | site max | 1,502 ft | 254 ft | 23% |

So the spread is mostly genuine model difference (resolution, physics, assimilation, run time),
with level spacing a real secondary term: up to about a quarter for sparse ECMWF.

Band-placement bound: a wind change of Δw inside a band of thickness L, descended at v, moves
the landing point by up to Δw·(L/v) between "change at top" and "change at bottom". For example, 20 mph across
ECMWF's 2,280 ft gap at 80 fps is about 840 ft between extremes (±420 ft around the linear
interpolation); for a 750 ft GFS gap it's about ±140 ft.

## Tasks (when un-deferred)
- [ ] Keep models as separate ensemble members, never blended into one profile.
- [ ] Per-model Monte Carlo over uncertainty that belongs to that member: shear placement
      within each band (bounded as above), descent rate within its range, and the apogee state for big flights.
- [ ] Lead-time spread scaling and optional model weights from measured skill (History
      accuracy table, real-flight deltas). Bayesian model averaging is the formal version.
- [ ] Draw pooled points as density contours (50/90%) or covariance ellipses. Keep each point
      attributable to its model and sample.
- [ ] Check whether Open-Meteo's ensemble API (GEFS, ECMWF ENS, ICON-EPS, GEM ensemble) offers
      pressure-level winds on the free tier. That would replace hand-built perturbations with
      real ensemble members.
- [ ] Calibration check against real flights before labelling anything a "probability". Until
      then, call it "model spread".

## Decisions
- Blending models to locate shear, then perturbing the blend, is rejected: it muddies
  attribution and double-counts. Within-model uncertainty is sampled per model only.
- Live observation feeds (radar wind profiles, aircraft reports, soundings, on-site balloons) are
  out of scope for this project (user, 2026-12-03).

## Detours
- (none yet)

## Open questions
- Is a band-placement uncertainty envelope (two extra runs per model: shear at top/bottom of each
  band) worth shipping on its own earlier, as a "how much do the gaps matter" indicator, without
  any probability claim?

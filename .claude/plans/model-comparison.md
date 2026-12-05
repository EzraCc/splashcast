Status: in-progress
Priority: high
Type: new-feature
Last updated: 2026-12-05

# Model comparison: forecasts (T-x) vs T+1 and vs real flights

## Context
Requested 2026-12-05. Flyers decide from forecasts (T-7..T-0); the HRRR analysis (T+1) only
exists the day after. Today the real-flight comparison and the accuracy table are measured
against T+1, so they show the physics error but never what a flyer actually saw beforehand.
Goal: any two of {real flight, T+1, T-x model} compared with the same treatment the real-flight
analysis already has (direction + distance, per-band deltas, airgrams).

The two comparisons answer different questions and add up:
real − T-x = (real − T+1) [sim/physics error] + (T+1 − T-x) [forecast error].

## Tasks
- [x] 1. Accuracy table (heat map): cells read total miss + "N ft farther/shorter, D° cw/ccw"
      (`landingSplitText()`), measured from the pad, colour still graded on the total miss.
- [x] 2. T+1 as a selectable Forecast age row (after T-0, only when the analysis is published);
      selecting it isolates the HRRR-analysis path/star like any T-x row.
- [x] 3. Client-side comparison calculator:
      - sim vs sim (T-x/T+1 vs T-x/T+1): per-250 ft band delta = difference of the two sims'
        drift across the band;
      - real vs sim: the per-fix restart method, ported from flight_analysis.py's span sim,
        using the analysis file's track/spans;
      - parity check: client real-vs-T+1 must match the pipeline's `actual` member.
- [x] 4. UI: field 1 ("compared to": Real flight | T+1 | T-x, same model as field 2 by default)
      plus field 2 driven by the existing controls (Forecast age row + clicked model path; T+1
      forces the HRRR analysis). Swap button; f1 == f2 not allowed. "Flight analysis" becomes
      "Model analysis, compared to [field 1]". 3D per-band delta arrows hidden until a model
      path is clicked.
- [x] 5. Accuracy table reference column follows field 1 (real flight when chosen): a Compared to
      T+1 | Flight switch while a flight is pinned; forecasts re-simmed from the flight's start.

## Decisions
- The downloadable KML keeps its T+1 sim, built server-side as now (user, 2026-12-05). The
  model comparisons are calculated in the browser.
- Model analysis also opens on dates with no real flight (forecast vs T+1 / forecast vs
  forecast), from the History panel, using the current altitude/rate settings (user, 2026-12-05).
- "Delta markers" = the per-band delta arrows (user, 2026-12-05).
- Per-band x/y delta doesn't depend on where the path is horizontally: one wind grid per model,
  so a band moves the rocket the same distance and direction above the rail or above apogee
  (user, 2026-12-05). So forecasts need no shift to the flight's rail/apogee/sim-start position.
  What does matter: the start altitude (which bands are included) and the descent rate (time
  spent in each band = delta size). With a real flight in the comparison, sims use the flight's
  sim-start altitude and measured rates.
- Field 1 default: Real flight when a GPS-tracked flight is pinned, else T+1; only T-x before
  the analysis is published.

- Analysis files gained span restart velocity (vx, vy) and 0.1 ms durations for parity (2026-12-05).
  Rebuild every analysis on main after merging (feature branches stay out of site/data).
- Analysis opened from a real flight: every sim in it (T+1, forecasts) uses that flight's sim-start
  altitude, measured rates, start velocity and descent time, even when neither field is the flight
  itself. Opened from the History panel (no flight): the current altitude/rate/time settings.

- Model analysis 3D: paths drawn from the analysis's shared start (not the ladder altitude); the
  track-smoothing table stays T+1-based (pipeline output); two-sim landings come from the band run so
  bands and summary agree (2026-12-05).

- Accuracy table vs a real flight: forecasts re-simmed from the flight's own start and rates (as the
  analysis), not its ladder points; T+1 one spanning cell. The switch shows only with a flight pinned,
  since closing an analysis unpins the flight (existing behaviour) (2026-12-05).

## Detours
- 2026-12-05: before starting, merged page-text-specs, burn-ban-popup-flag, hrrr-from-repo to
  main, rebuilt all flight data, fixed test_flight_analysis.py's wind fake, renamed the analysis
  `local_only` note to `privacy: "Published GPS data has been sterilized"` (user).

## Open questions
- (none yet)

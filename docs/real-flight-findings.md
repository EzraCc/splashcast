# Real-flight path deltas: findings across 8 flights

2026-12-06. Where along the descent does the modelled drift go wrong, and why? This answers the
question the path-deltas plan set: which altitude bands carry the error, whether it lines up with
model level gaps or temperature inversions, and how much comes from descent-rate mismatch.

## Short version

- **Forecast wind error is the biggest source of error by a wide margin.** With the after-the-fact
  HRRR analysis wind, the sim lands 114–982 ft from the real landing. With the day-of (T-0) forecasts it
  lands 24–8,025 ft away, and the median forecast is 1.0–5.2× worse than the HRRR analysis. The drift
  physics itself is close.
- **No single shear layer stands out.** Error builds up roughly in proportion to the time spent at
  each altitude. The exception is the **first band after the sim starts**. Coming out of the coast
  is the worst band, or the worst third of the descent, in 3 of 5 GPS flights.
- **Model level gaps don't explain the misses.** ECMWF stores the fewest levels and still ranks
  best on average. Within a flight, bands in wider level gaps are *less* wrong, not more.
  **Temperature inversions can't be tested yet.** Temperature is stored only at the surface (2 m, in
  the forecasts). Nothing is stored aloft, and the HRRR actuals store wind only.
- **Descent rates matter as much as the choice of model.** The flight's own measured rates cost
  15–82 ft (777 ft on the 12-minute Pawhuska descent). A preset (50/15 or 80/20 fps) costs 36–3,078
  ft, and on 3 of 6 flights that's more than the median forecast's wind error.
- **The stored wind profiles for the July and August flights are coarse.** For example, Hearne's
  forecasts were stored with only 2 levels. That limits any forecast comparison on those flights,
  in this write-up and in the site's Model analysis.

## What was run

For each GPS flight, the per-fix restart that the analysis files and Model analysis use: for every
pair of GPS fixes, the sim restarts from the real position and velocity at the upper fix and runs
for the measured time to the next fix. The miss for that interval alone goes into 250 ft altitude
bands. It was run against:

- the HRRR analysis "actual" (blended to the descent time), as published;
- every forecast model in the T-0 and T-1 captures, from the stored wind profiles.

The recomputed HRRR-analysis results match all 5 published analysis files. Each flight was also run
as one **free-running** sim from the descent start, which keeps errors carried down from above:

- with the measured timeline;
- with the flight's mean measured drogue and main rates;
- with the two dual-deploy presets.

All of these use the real main-deploy altitude.

Terms used below:

- **Net Δ**: the sum of the per-interval misses, i.e. error that *entered* during the descent.
- **Free-run Δ**: one sim from the descent start, measured timeline; the distance from the real landing.
- **Displacement**: the straight-line distance from the descent start to the landing.

## The flights

| Flight | Descent | Data used | Fixes | Displacement | Net Δ (HRRR analysis) | Free-run Δ: HRRR analysis / T-0 forecasts |
|---|---|---|---|---|---|---|
| Hearne 07-11 | 10,401 ft, main 630, 171 s | GPS + tracker AGL | 166 | 3,387 ft | 63 ft (1.9%) | 237 / 434–1,756 (median 830) |
| Houston S. 07-25 J270 | 2,478 ft, main 522, 74 s | GPS + baro | 74 | 850 ft | 9 ft (1.1%) | 114 / 24–236 (173) |
| Houston S. 07-25 J435 | 2,582 ft, main 546, 78 s | GPS + baro | 78 | 878 ft | 100 ft (11.4%) | 352 / 263–437 (389) |
| Hutto 08-01 Fluctus | 5,525 ft, main 860, 115 s | sparse GPS + baro; **87% of descent time in GPS gaps** | 44 | 2,033 ft | 811 ft (40%) | 982 / 463–1,573 (943) |
| Pawhuska 09-27 AI | 10,204 ft, main 9,079, 747 s | GPS + baro | 748 | 7,799 ft | 572 ft (7.3%) | 793 / 2,577–8,025 (4,146) |
| Hutto 11-07 J450 | 4,701 ft, main 598, 114 s | GPS (noisy, ~11 ft jitter) + baro | 112 | 596 ft | 169 ft (28%) | 243 / 467–828 (716) |
| Apache Pass 07-04 | 5,721 ft | no GPS track; apogee position back-solved from the landing | — | — | — | landing only |
| Hutto 08-01 H128W | 4,953 ft | no GPS track; apogee position back-solved from the landing | — | — | — | landing only |

Apache Pass and H128W can't be split by altitude, because there is no track to compare against.
Their published forecast landings were 1.4–2.3× the real drift away (Apache Pass) and 0.4–0.7×
(H128W). Those figures mix forecast error with the preset rates and the altitude bucket. The
Fluctus band numbers below are mostly gap averages: only its landing-level numbers mean much.

## 1. Forecast wind is the biggest error

With the HRRR analysis and the measured timeline, the free-running sim lands 114–982 ft from the
real landing. With the T-0 forecasts, the median miss per flight is:

| Flight | HRRR analysis | Median T-0 forecast | Ratio |
|---|---|---|---|
| Pawhuska | 793 ft | 4,146 ft | 5.2× |
| Hearne | 237 ft | 830 ft | 3.5× |
| J450 | 243 ft | 716 ft | 2.9× |
| J270 | 114 ft | 173 ft | 1.5× |
| J435 | 352 ft | 389 ft | 1.1× |
| Fluctus | 982 ft | 943 ft | 1.0× |

The ratio grows with the descent's length and wind. The low, short Houston flights and the gappy
Fluctus are near parity, because there's little drift for any wind to get wrong.

No model is reliably best on 6 flights:

- **Mean rank (1 = best):** ECMWF 2.3, GEM 3.2, HRRR 3.2, ICON 3.5, GFS 4.0, ARPEGE 4.3.
- **Best model per flight:** a different model wins on nearly every flight.
- **T-0 vs T-1:** T-0 beat T-1 in 19 of 35 model pairs, which is no clear edge.
- **ARPEGE** was worst on Pawhuska at both captures, at 82% and 102% of the displacement.

## 2. Where the error enters

Each band's share of the net Δ was compared with its share of the descent time. If no layer
mattered more than another, the two would match.

- **Mostly they do match.** Hearne's drogue carries 84% of the net Δ in 86% of the time. On the
  forecasts, the shares spread over all thirds of the descent. No one 250 ft band dominates any
  flight's forecast miss.
- **The first band after the sim start is the exception:**
  - J435's top band (2,500–2,750 ft, right after a coast with 60 fps of excess speed) is its worst,
    at 18 mph. It carries most of the net Δ: the top third holds 67% of it in 23% of the time.
  - J270's top band is its worst too (3.4 mph).
  - On J450 the top third carries 97% of the net Δ in 28% of the time.
  
  The sim restarts from the real velocity, so the miss is in how fast it bleeds that velocity off
  toward the wind. That is drag on the drogue, the subject of the descent-physics plan's CdA/β item.
- **The HRRR analysis has real layered error that cancels out:**
  - On Pawhuska, single bands miss by up to 11.8–13.7 mph (2,750–5,250 ft). The bands add up to 7,271
    ft of misses that net out to 572 ft.
  - It isn't GPS noise: the median band miss is 191 ft, against 1.7 ft of GPS jitter.
  - It isn't only the canopy swing either. Smoothing the 25.6 s swing removes just 12–17% of the
    total, and the band-to-band correlation *rises* to +0.66–0.74. Layered wind error persists from
    band to band; noise alternates.
- **Some flights are at the noise floor:**
  - J450's median band miss (10.7 ft) is below what its GPS jitter alone would give (about 16 ft),
    so its per-band detail can't be told apart from noise.
  - Hearne's bands alternate (correlation −0.45) because of the 6.8 s drogue circle. Smoothing turns
    that positive (+0.21 to +0.32) and halves the median band miss.
- **Near the ground:** J450's worst bands are 250–750 ft, around main deploy at 598 ft. That's the
  canopy-opening transient, not wind.

## 3. Level gaps and inversions

**Level gaps: no evidence.** Three checks:

- **Across models:** in the descent altitudes, ECMWF stores 2–4 levels (about 2,300–3,800 ft apart)
  and GFS/HRRR store up to 14 (about 700–800 ft apart). ECMWF still has the best mean rank, and on
  Pawhuska it beat GFS (2,542 vs 3,404 ft net).
- **Within a flight:** the rank correlation between a band's level spacing and its wind error is
  negative in most cases. Against the HRRR analysis it is −0.36 on Pawhuska and −0.61 on J450, the
  two flights with dense levels. The tightly spaced low levels are where the error is (boundary-layer
  gusts, canopy opening), so spacing goes with altitude, not with error.
- **Coarse but fine:** the July flights' HRRR analysis has one 2,231–2,497 ft gap that covers the
  whole main descent and the low drogue. J270 still nets 9 ft and Hearne 63 ft.

**Temperature inversions: not testable yet.** What's stored:

- **Forecasts:** temperature, apparent temperature and humidity at 2 m only, with clouds, rain and
  CAPE. Wind at every pressure level, but no temperature at those levels (`pull_live_forecast.py`
  asks for wind only there).
- **HRRR actuals:** wind only, at pressure levels and 10 m (`pull_historical.py` pulls UGRD/VGRD).
  No temperature at any height.

Both sources publish what's needed. Open-Meteo offers `temperature_<level>hPa` and
`geopotential_height_<level>hPa`, also in its historical-forecast archive. The HRRR file we already
download (`wrfprsf00`) carries TMP and HGT at every 25 mb level next to UGRD/VGRD. We just don't
keep them.

This matters beyond inversions. A pressure level's height depends on the temperature of the air
below it. The pipeline places levels with the ICAO standard atmosphere (`std_atm_ft()`), a fixed
temperature profile, rather than the real heights the models publish. Open-Meteo's geopotential
height was pulled until 2026-08 and dropped as unused (spec.md §9 lists switching to it as open). On
a warm day, standard-atmosphere heights run low. As a rough figure, 850 hPa in a Texas summer sits
a few hundred ft above its standard 4,780 ft, so every forecast wind is placed a few percent too
low.

The fix: pull temperature and geopotential height (Open-Meteo) and TMP and HGT (HRRR), use the real
heights for the wind levels, and re-pull past flight dates from the archives.

## 4. Descent-rate mismatch

All free-running, with the HRRR analysis wind and the real main altitude. Each cell is the landing's
distance from the measured-timeline landing.

| Flight | Measured mean rates | Preset 50/15 | Preset 80/20 | Median forecast's wind error, for scale |
|---|---|---|---|---|
| Hearne (60/27 fps) | 40 ft | 914 ft | 617 ft | 830 ft |
| J270 (45/18) | 48 ft | 36 ft | 303 ft | 173 ft |
| J435 (48/15) | 82 ft | 93 ft | 438 ft | 389 ft |
| Fluctus (61/18) | 62 ft | 320 ft | 223 ft | 943 ft |
| Pawhuska (52/12) | 777 ft | 1,843 ft | 3,078 ft | 4,146 ft |
| J450 (45/24) | 15 ft | 306 ft | 316 ft | 716 ft |

- **Measured mean rates are good enough** for typical flights (15–82 ft). The density-scaled sim
  gets each flight's total descent time within ±4% (Pawhuska 744 s against 747 s measured).
- **Pawhuska's 777 ft** comes from *where* its 12 minutes were spent, not from the total time: a
  9,000 ft main descent through layered wind.
- **Presets are costly.** The wrong preset moves the landing 36–3,078 ft. On Hearne, J270 and J435
  that's more than the median forecast's wind error. Elsewhere it's about 25–75% of it.

## 5. Data limitation found along the way

The stored wind profiles (`points_history.json`, `wind_profiles_by_capture` and
`actual_wind_profile`) changed resolution over time:

| Flight date | Forecast levels stored (GFS) | HRRR-analysis levels |
|---|---|---|
| 07-11 (Hearne) | **2** (0 and 2,231 ft, every model) | 7 |
| 07-25 (Houston S.) | 9 | 9 |
| 08-01 (Hutto) | 6 (ECMWF 2) | 6 |
| 09-27 (Pawhuska) | 29 | 30 |
| 11-07 (Hutto) | 14 | 15 |

The published landing markers were computed when each forecast was captured, so they aren't
affected. But **Model analysis rebuilds forecast paths from these stored profiles.** For Hearne it
treats every forecast's wind as constant above 2,231 ft. The Hearne forecast numbers in this
write-up have the same limit.

## 6. Follow-up: altimeters and level heights (2026-12-06)

The first experiment on whether temperature affects the altitudes. Plan:
`.claude/plans/real-level-heights.md`.

- **The baro altimeters read low on warm days.** They assume the standard atmosphere, zeroed at the
  pad. From the HRRR temperatures, the true height is above the reading by 1.0–2.7% (Hutto 11-07),
  3.5–4.7% (Pawhuska 09-27) and 4.8–5.6% (Hearne 07-11). Pawhuska's own log confirms it: GPS altitude
  is 4.75% above the Eggtimer baro in every 2k ft band, against about 4% predicted.
- **The levels sit higher than the pipeline puts them.** Real heights are 0–490 ft above the
  standard-atmosphere placement in the lowest ~10k ft.
- **Landings move only a little:**
  - Fixing the levels and converting the baro apogee to true height together moves landings 21–142 ft
    (slow preset, 2k–10k ft apogees). That's about 1.5–4% of the drift at 10k.
  - It's systematic, but well below the forecast wind and preset-rate errors above.
- **Fix both or neither.** Both errors come from the same standard atmosphere and partly cancel.
  Fixing the levels alone often moves landings more (up to 194 ft).
- **The flights mix altitude frames today.** Hearne's altitudes are GPS (true heights) compared against
  standard-atmosphere levels. The other GPS flights use baro altitudes, which share the levels'
  standard-atmosphere frame.

## What to work on next

In order of expected payoff:

1. **Get flyers to enter their own descent rates.** It's the largest error a flyer controls, and on
   half the flights it's worth more than the choice of model. Two options: make the rate inputs more
   prominent, or show how far the landing moves between the presets.
2. **The coast-to-drogue transition.** It is the one place error enters fastest. This is the
   descent-physics plan's explicit drogue CdA/β item, tested against J435, J270 and J450's top bands.
3. **Flag or backfill the coarse July/August profiles.** At least, mark Model analysis forecasts on
   those dates as low-resolution. A backfill from Open-Meteo's historical-forecast archive may be
   possible (unverified). The repo's own raw captures can't help: the 07-11 Hearne capture holds only
   1 pressure level per model, so the pipeline pulled that little at the time.
4. **Per-band error spread (σ scoring).** Pawhuska shows the HRRR analysis itself is off by up to
   about 14 mph in single bands. Any σ envelope has to include that analysis error, not just
   forecast-vs-analysis.
5. **Store temperature and real height per level** (Open-Meteo temperature/geopotential height, HRRR TMP/HGT):
   this tests inversions and replaces the standard-atmosphere level heights with the models' own.
6. **Don't chase level spacing.** Nothing here points at it.

## Caveats

- 6 flights with tracks, 5 sites, and one flight per day. Model ranks and the T-0/T-1 comparison are
  anecdotes, not statistics.
- The HRRR analysis is itself a model. "Physics error" here means the sim against the HRRR analysis,
  which includes the analysis's own wind error.
- Band shares are unstable when the net Δ is tiny (J270's 9 ft gives shares of over 200% that
  cancel). The table reports the net in feet, and the shares are only quoted where the net is well
  above noise.
- The presets were run with each flight's real main altitude, to isolate the rate. A flyer using a
  preset deploy altitude as well would see more error.

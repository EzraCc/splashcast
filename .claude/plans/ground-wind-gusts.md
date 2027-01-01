Status: in-progress
Priority: high
Type: new-feature
Last updated: 2027-01-01

# Ground wind, gusts and RRFS

## Context
A launch control officer asked about gust *frequency*: "every 10 minutes is flyable, every
10 seconds isn't." No forecast measures how often it gusts; gust factor (gust ÷ sustained) is the
closest stand-in. This plan covers: (a) what near-ground wind each model gives us, with 80 m
treated as ground plus the layer above it; (b) adding RRFS (HRRR's replacement) as a model;
(c) whether the wind bars should become line charts; (1/2) a gust-factor section below Wind whose
threshold changes with time of day. Hourly data only: the 15-minute feed is out of scope.

## Findings (2026-12-07)

### (a) Near-ground wind per model
From our own captures (argonia/hearne 2026-12-07) plus one API probe for 80/100/120 m:

| Model  | 10 m wind+gust (pulled) | 80 m | 100 m | 120 m | 180 m | Lowest pressure level above ground (AGL, median) |
|--------|---------|------|-------|-------|-------|------|
| GFS    | yes     | avail | avail | avail | —     | Argonia 950 mb ≈ 645 ft; Hearne 1000 mb ≈ 315 ft |
| ECMWF  | yes     | avail | avail | avail | —     | Argonia 925 mb ≈ 1,365 ft (no 975/950); Hearne 1000 mb ≈ 350 ft |
| GEM    | yes     | avail | —     | avail | —     | Argonia 950 mb ≈ 695 ft; Hearne 1000 mb ≈ 345 ft |
| ICON   | yes     | avail | avail | avail | avail | Argonia 950 mb ≈ 685 ft; Hearne 1000 mb ≈ 340 ft |
| ARPEGE | yes     | avail | avail | avail | avail | Argonia 950 mb ≈ 730 ft; Hearne 1000 mb ≈ 365 ft |
| HRRR   | yes     | avail | —     | —     | —     | Argonia 975 mb ≈ 175 ft; Hearne 1000 mb ≈ 470 ft |
| NBM    | yes     | **pulled** | — | null | null | no pressure levels |
| NAM    | all null | — | — | — | — | (known: NAM returns nothing from Open-Meteo) |
| RRFS   | (not yet) | avail | avail | avail | — | full 1000–50 mb incl. 975 |

- "avail" = returned real values from the API but we don't request it today. Only NBM's 80 m is
  stored. config.LIVE_NBM_HEIGHTS_M asks for 120/180 m too; both come back null for NBM.
- The gap between 10 m and the first level above ground is 175–1,365 ft depending on model,
  site and weather. 80 m (262 ft) fills it for every model except NAM.
- Open-Meteo may interpolate some height fields (e.g. ECMWF 80/120 m from its native levels);
  not verified.

### (b) RRFS on Open-Meteo
- Model id `ncep_rrfs_conus` on `/v1/gfs`. Free, hourly, ~84 h horizon (91 hours returned from
  00 UTC today).
- Real values for 10 m wind+gust, 80/100/120 m, all 18 pressure levels (1000–50 mb, incl.
  70/50 mb, which HRRR lacks above 70 mb), temperature and geopotential at levels, 2 m temp,
  clouds, CAPE. Null: precipitation_probability, 180 m.

### Gust factor across 308 captures (195,878 model-hours, sustained ≥ 5 mph)
| Model | median | p10 | p90 | gust < sustained (all speeds) |
|-------|--------|-----|-----|-----|
| GEM | 1.35 | 1.00 | 1.62 | 9.7% |
| GFS | 1.58 | 0.99 | 2.58 | 11.4% |
| NBM | 1.74 | 1.53 | 2.02 | 0% |
| ICON | 1.75 | 1.64 | 2.10 | 0% |
| HRRR | 1.79 | 1.17 | 2.43 | 0.6% |
| ARPEGE | 1.82 | 1.58 | 2.24 | 0.7% |
| ECMWF | 1.88 | 1.58 | 2.45 | 0.4% |

Median by local hour band:

| Model | 0-5 | 6-9 | 10-12 | 13-16 | 17-19 | 20-23 |
|-------|-----|-----|-------|-------|-------|-------|
| ARPEGE | 1.74 | 1.77 | 1.97 | 2.10 | 1.94 | 1.73 |
| ECMWF | 1.73 | 1.79 | 1.99 | 2.07 | 1.99 | 1.80 |
| GEM | 1.18 | 1.36 | 1.51 | 1.39 | 1.33 | 1.14 |
| GFS | 2.11 | 1.98 | 1.26 | 1.13 | 1.25 | 1.89 |
| HRRR | 2.17 | 2.04 | 1.40 | 1.21 | 1.36 | 1.98 |
| ICON | 1.72 | 1.71 | 1.75 | 1.76 | 1.83 | 1.75 |
| NBM | 1.86 | 1.77 | 1.67 | 1.65 | 1.68 | 1.79 |

- Each model computes gust its own way. A fixed 1.3 / 1.6 threshold (from the outside chat) would
  flag nearly every ECMWF/ARPEGE/ICON hour and almost no GEM hour.
- NOAA models (GFS/HRRR/NAM) run the opposite way to the "heating makes it gusty" story: highest
  ratio overnight and morning, lowest mid-afternoon. Likely because their gust is the wind mixed
  down from the boundary layer top: at night sustained is low and the ratio blows up. ECMWF/ARPEGE
  follow the heating pattern. ICON/NBM barely change.
- So a raw ratio is not comparable between models or hours. Comparing each model to its own
  normal for that hour band (anomaly) is the defensible version.

### Is there enough data for an "own normal"? Does it drift through the year? (2026-12-07)
- Captures cover valid times 2026-08-07 to 2026-12-14 only (~4 months, 114 distinct days, 10 sites).
  Unique site-hours per model per month: ~1,150-1,750 (Dec partial). Launch hours (8-17) with
  sustained >= 5 mph: 300-1,000 per model per hour band. Enough for model x hour band.
  Not enough for model x band x month x site, and Jan-Jul has never been seen.
- Median gust factor, launch hours, by month:

| Model | Aug | Sep | Oct | Nov | Dec |
|-------|-----|-----|-----|-----|-----|
| ARPEGE | 2.13 | 2.14 | 1.91 | 1.82 | 1.76 |
| ECMWF | 2.03 | 2.11 | 2.01 | 1.96 | 2.08 |
| GEM | 1.44 | 1.40 | 1.46 | 1.47 | 1.46 |
| GFS | 1.11 | 1.15 | 1.28 | 1.44 | 1.53 |
| HRRR | 1.25 | 1.28 | 1.34 | 1.51 | 1.75 |
| ICON | 1.78 | 1.77 | 1.74 | 1.76 | 1.78 |
| NBM | 1.63 | 1.71 | 1.72 | 1.74 | 1.74 |

- Drifts with season for GFS, HRRR, ARPEGE (up to ~40%); flat for ECMWF, GEM, ICON, NBM.
  Site matters a little (coastal Tripoli Houston South runs low: GFS 0.86, GEM 1.06).
- Implication: a fixed table would go stale; a rolling baseline (e.g. the last 60 days of
  captures, per model x hour band) follows the season on its own.

### Dec 5 at Hutto: test case for the warning light (2026-12-07)
Group: Hutto + Apache Pass + Hearne, launch hours 8-17, shortest-lead capture per hour (Dec 5 =
the morning-of capture), valid dates up to 12-07 only (Hearne's December rows are forecasts for
12-12, left out). Baseline = Aug-Nov site-days (79-92 per model).

| Model | Dec 5 median GF | GF pct | peak gust (pct) | median gust-sustained gap (pct) | median sustained (pct) |
|-------|------|----|----|----|----|
| ARPEGE | 1.73 | 4 | 27 (95) | 10.6 (72) | 13.6 (97) |
| ECMWF | 1.76 | 1 | 32 (97) | 11.9 (88) | 15.9 (97) |
| GEM | 1.51 | 74 | 31 (97) | 9.0 (98) | 16.6 (97) |
| GFS | 1.59 | 99 | 28 (93) | 9.9 (99) | 17.3 (98) |
| HRRR | 1.81 | 97 | 32 (95) | 12.3 (100) | 14.4 (96) |
| ICON | 1.98 | 87 | 34 (98) | 12.5 (98) | 15.4 (97) |
| NBM | 1.71 | 22 | 30 (97) | 11.5 (97) | 16.0 (98) |

- Observed (IEM ASOS, hourly METARs 8:55-17:55): Georgetown GTU sustained 8-18 mph, gusts 18-26;
  Taylor T74 10-21, gusts 18-29; Austin AUS 9-21, gusts 24-29. Models were close, a bit high on gusts
  (ASOS gust = 5 s peak in the last 10 min; model gust = hourly max, so not like for like).
- **Gust factor alone would have MISSED Dec 5**: only 3 of 7 models above their 80th percentile.
  Strong sustained wind pulls the ratio down. The gap (6 of 7 above the 80th percentile) and peak
  gust (7 of 7) both caught it.
- December so far (group, past dates = Hutto only): GFS 1.38 and HRRR 1.79 vs Aug-Nov 1.01-1.26 and
  1.19-1.50; ECMWF/ARPEGE lower than Aug-Sep. Same seasonal drift as the all-site numbers.

### Warning-light backtest, all sites (2026-12-07)
Script: originally scratchpad gustlight/backtest2.py (lost); rebuilt as pipeline/gust_analysis/backtest.py. 10 sites, 243 site-days, 2,368 rated
launch-hour site-hours (8-17), Aug-Dec 7, shortest-lead capture per hour. Baseline per model x hour
band (8-9 / 10-12 / 13-15 / 16-17), pooled across all sites, rolling 60 days before the date,
sustained >= 5 mph, at least 60 samples (10.6% of hours unrated in the first weeks). 37 launch days.

| Rule | hours lit | days lit | launch days lit | Hutto 12-05 |
|------|----|----|----|----|
| gap > own p80 in >= half the models, median sustained >= 8 | 18.4% | 35% | 14/37 | 11am-5pm |
| same, day needs >= 3 lit hours | 18.4% | 25% | 12/37 | 11am-5pm |
| gap > p80 in >= 2/3 of models, sustained >= 10 | 8.9% | 18% | 7/37 | 11am-5pm |
| gap > own p90 in >= half, sustained >= 8 | 9.9% | 20% | 9/37 | 1pm, 5pm |
| same, day needs >= 2 lit hours | 9.9% | 15% | 8/37 | 1pm, 5pm |

- Lit hours are nearly all windy anyway: with the first rule 96% have median sustained >= 10 mph,
  42% >= 15. The light mostly lands on days the bars already show yellow/orange; about half its
  hours are 10-14 mph "breezy" hours where it adds something.
- Pooling across sites is biased: SD Rocket Jockies lights on 35-59% of days, Tripoli Houston
  South (coastal, 9 days) never. Per-site baselines need more data; a plains/coastal split may do.
- Launch days lit under every rule: Argonia 08-30, 10-10, 10-11; Leonard 10-11; SD 10-03;
  Hutto 12-05.
- Not yet checked against what actually happened on those days.

### Hutto 12-05 against the nearest station (2026-12-07)
- Nearest: Taylor T74, 4.3 mi (IEM TX_ASOS list; then Georgetown GTU 11.6 mi, Austin Executive EDC
  15.8 mi). T74 and GTU are automated airport stations with no 1-minute archive. Only Austin
  Bergstrom (AUS) nearby has 1-minute data on IEM, and it currently ends around 2026-11-22 to 11-28
  (archive lag), so Dec 5 isn't there yet.
- T74 reports every 20 min. A gust appears in a report only when the wind swung about 10 kt
  (11.5 mph) or more in the 10 minutes before it. 08:15-09:55: 0 of 6 reports gusty.
  10:15-17:55: 16 of 24 gusty. Sustained 12-19 kt (14-22 mph), gusts 18-25 kt (21-29 mph).
- Matches the forecast light (gap rules lit 11am-5pm): calm morning, big swings in most 10-minute
  windows from 10am on. It can't separate "every 10 s" from "a few times per 10 min"; only
  1-minute (or faster) data can.

### Observed gust frequency (ASOS 1-minute) vs the warning-light rules (2026-12-08)
- IEM's 1-minute archive now runs to 2026-12-07, a few days behind real time, with gaps (AUS has
  nothing from 11-23 to 12-02). The 2026-12-07 probe that found nothing was just before Dec 5 loaded.
- Nearest station WITH 1-minute data per site (the closest airport often has none): Hutto and
  Apache Pass use ATT Camp Mabry (25.6 / 44.3 mi), Hearne CLL (24.3), Tripoli Houston South GLS
  (14.6), Argonia ICT (37.4), Gunter TKI (21.7), SD ATY (31.2), Leonard RVS (13.3), Pawhuska BVO
  (22.7), Eggemeyer SJT (12.2), Seymour SPS (58.8). Aug 1-Dec 7, 1.52 M minutes.
- Observed measure per hour (+/- 30 min): share of minutes whose 5 s peak beat the 2-min average by
  8+ mph. Across 1,979 joined site-hours: median 0%, p90 30%. Label "choppy" = 30% or more (10.3%
  of hours). That threshold is our choice, not an LCO's; check with them.
- Dec 5, Camp Mabry: 0% at 8am, 23-32% at 9-10am, 55-79% from 11am-5pm (top of the whole
  dataset). Sustained there was only 9-11 mph (sheltered urban site), gusts to 31 mph.
- Spearman with observed choppiness: forecast median sustained 0.75, gust 0.72, a80 vote 0.58.

| Rule | lit | precision | recall | false pos |
|------|----|----|----|----|
| A: a80 >= 0.5 & sus >= 8 | 18% | 0.45 | 0.76 | 192 |
| C: a80 >= 0.67 & sus >= 10 | 9% | 0.66 | 0.57 | 60 |
| **NEW: a80 >= 0.5 & sus >= 14** | 11% | 0.64 | 0.70 | 80 |
| a80 >= 0.67 & sus >= 14 | 8% | 0.72 | 0.55 | 44 |
| speed only: sus >= 16 | 6% | 0.70 | 0.44 | 38 |
| speed only: gust >= 25 | 8% | 0.68 | 0.51 | 50 |

(a80 = share of models whose gust-sustained gap is above their own 60-day 80th percentile for
that hour band; sus/gust = model-median forecast mph.)
- Time split holds: NEW rule Aug-Oct prec 0.62 / rec 0.65, Nov-Dec 0.67 / 0.79.
- Day level (>= 2 hours): 38 days lit, 27 truly choppy, 11 lit but calm, 7 missed. 6 of the 11
  calm-but-lit days are Gunter; McKinney TKI almost never shows choppy minutes (2% of hours) and
  holds 24 of the 80 false-positive hours. Station siting drives a lot of this: Camp Mabry (Hutto,
  Apache Pass) runs 26% choppy hours, CLL/GLS/ATY about 0-1%.
- Hutto 12-05: NEW rule lit 11am-5pm; observed choppy 10am-5pm.

### 80 m / first-level shear and hour-to-hour change vs observed choppiness (2026-12-08)
Same 1,979 joined site-hours (script gustlight/shear.py, rebuilt as pipeline/gust_analysis/shear.py). Shear = upper wind minus 10 m wind, mph.
80 m exists only for NBM in our captures; "first level" = lowest pressure level 300-2,500 ft
above ground, per model, median ~770 ft (std_atm_ft placement). Hour-to-hour = |change in 10 m
sustained from the previous hour|, median across models.

| Signal | Spearman with observed choppiness | within speed buckets (0-8 / 8-12 / 12-16 / 16+ mph) |
|----|----|----|
| forecast sustained | 0.75 | - |
| NBM 80 m minus 10 m | 0.73 | 0.30 / 0.21 / 0.36 / 0.55 |
| gap-anomaly vote (a80) | 0.58 | 0.14 / 0.05 / 0.34 / 0.44 |
| first level minus 10 m | 0.31 | -0.08 / -0.18 / 0.09 / 0.46 |
| hour-to-hour change | -0.08 | 0.03 / -0.16 / -0.04 / 0.15 |

- 80 m shear mostly restates wind speed. On top of the NEW rule it only trades catch rate for
  precision: requiring the top half of 80 m shear takes precision 0.64 -> 0.75 but catch rate
  0.70 -> 0.42 (raising the vote to 2/3 does about the same: 0.72 / 0.55). Not a free win.
- First pressure level: weak, and it doesn't separate hits from false alarms. Drop it.
- Hour-to-hour change: no signal. Choppy afternoons are steady strong-wind hours; hourly means
  can't see minute-scale gusts.
- Morning precursor: 8-9am NBM 80 m shear vs afternoon peak choppiness 0.62, same as 8-9am
  sustained alone (0.61) and below the afternoon's own forecast sustained (0.79). The afternoon
  forecast already beats any morning hint.
- Not tested: 80 m from the other models (not pulled), and shear as a ratio instead of a difference.

### Distance test: forecast at the station vs at the site (2027-01-01)
Script: pipeline/gust_analysis/station_vs_site.py, results/station_vs_site.md. Open-Meteo
historical-forecast archive (same 7 models) pulled at each launch site AND at its 1-minute
station, 2026-08-01 to 12-29, launch hours 8-17, every day (13,583 paired site-hours), both scored
against the station's observed choppiness. The archive is near-analysis (first hours of each run),
so it's more skilful than a day-ahead forecast; fine for comparing A with B.

| Forecast | rho sustained | rho gust | rho a80 | sustained error vs station (mph) |
|----|----|----|----|----|
| A: at site | 0.67 | 0.67 | 0.57 | 2.15 |
| B: at station | 0.63 | 0.69 | 0.60 | 1.63 |
| C: our captures at site (2,175 h) | 0.73 | 0.72 | 0.57 | 2.19 |

- **Distance is a small factor, not the main one.** Moving the forecast onto the station matches the
  station's sustained wind better (error 2.15 -> 1.63 mph), but barely improves how well it ranks
  choppy hours: per site the rank-correlation gain is 0.00-0.07. Seymour, the farthest at 59 mi, gains
  the most (+0.07), and Leonard and Eggemeyer (12-13 mi) gain almost nothing. Distance vs gain across
  11 sites: 0.31, weak.
- Station exposure matters more than distance: Camp Mabry (ATT) runs 16% choppy hours, College
  Station (CLL) 1.5% and Galveston 3%, whatever the forecast says. A closer station with different
  exposure would still not be the field.
- Fixed mph cutoffs travel badly between locations: at Camp Mabry the station-point forecast runs
  lower, so "sustained >= 14" almost never trips (catch rate 0.46 -> 0.09) while the rank
  correlation goes UP (0.80 -> 0.84). Any threshold tuned on station data is tuned to that station.
- C vs A: our day-ahead captures rank about as well as the near-analysis archive (0.73 vs 0.72
  sustained on the same hours), so the forecast side isn't what limits the rule.
- What would settle it: wind measured AT the field (a club anemometer or logger on a launch day),
  not a closer airport.

### First real use: Hutto 2027-01-02 outlook (run 2027-01-01)
Script: pipeline/gust_analysis/day_outlook.py hutto 2027-01-02 (results/outlook_hutto_2027-01-02.md).
Asked for by the club: will gust frequency make the day unflyable?
- Forecast (live pull 08:48 and the 01-01 capture agree): 8am 13 mph sustained / 22 gust, 10am-5pm
  17-19.5 median sustained (range 15-22), gusts 28-32 (max 36). 1-3 of 7 models at or over the
  20 mph sustained limit from noon on. Captures steady since 12-28 (the 12-26/27 ones were windier).
- Warning light: lit 9am-5pm under the proposed rule (a80 0.6-1.0).
- Similar forecast hours at Camp Mabry (Hutto's own station, archive, 8 past days, 10am-5pm): median
  70% of minutes had an 8+ mph spike, every one of those hours >= 30%, 91-100% >= 50%. All sites
  pooled is lower (median ~32%), because Camp Mabry reads choppier than most stations.
- Dec 5 (observed 55-79% from 11am) had a weaker forecast (15-18 / 26-30) than this one.

## Resume here (updated 2027-01-01, second context clear)
- **Proposed warning-light rule** (best tested; "NEW" in the findings): light an hour when >= half
  the models have a gust-minus-sustained gap above their own 80th percentile (rolling 60 days,
  per model x hour band 8-9 / 10-12 / 13-15 / 16-17, pooled across sites, sustained >= 5 mph,
  >= 60 samples) AND the model-median forecast sustained is >= 14 mph. Off state reads
  "Gusts: normal" / "not enough data"; on state is an amber chip naming the hours, opening a detail
  chart. Not red: not a safety-code limit.
- **Rejected as inputs:** gust factor (missed Dec 5), 80 m shear (only trades catch rate for
  precision), first-pressure-level shear (weak), hour-to-hour change (no signal).
- **Drafted, not sent by us:** an email-thread summary of the proposal for the LCO, asking (1) whether
  "30% of minutes with an 8+ mph spike" matches unflyable and (2) how these days felt: Argonia
  08-30, 10-10, 10-11; Leonard 10-11; SD Rocket Jockies 10-03; Gunter 11-21/22. Waiting on answers.
- **Committed 2027-01-01 (on main, not pushed):** pipeline/gust_analysis/ scripts + results/, the
  .gitignore line for its cache/, this plan file, its index line, and the CHANGELOG 2027-01-01
  section + 2026-12-07 investigation entry.
- **Still uncommitted:** line-chart preview (site/assets/js/app.js addWindLineRow / drawWindLines /
  windTooltipHTML, site/assets/css/app.css .wl-*) and its CHANGELOG 2026-12-07 entry ("Wind
  line-chart preview"), held back until bars vs lines is decided.
- **Current numbers** (results/ regenerated with captures through 2026-12-29, 2,467 site-hours):
  NEW rule precision 0.61 / catch rate 0.64. Re-run the scripts after `git pull` for fresh ones.
- **One-date outlook:** `python pipeline/gust_analysis/day_outlook.py <site> <date>` (run
  backtest.py and station_vs_site.py first for their caches). Used for Hutto 2027-01-02.
- ~~Analysis scripts are lost~~ rebuilt 2027-01-01 in pipeline/gust_analysis/ (README there).
  Reproduced: NEW rule precision 0.64 / catch rate 0.63 (was 0.70: capture selection re-done,
  see README), Hutto 12-05 lit 11am-5pm vs choppy from 10am, 80 m shear trade-off 0.77 / 0.38.
- **Waiting on the user:** bars vs lines after the side-by-side look; go-ahead to build the
  warning light; then the 80 m pull for all models and RRFS as a model.

## Tasks
- [x] (a) Inventory near-ground wind per model from captures + API probe
- [x] (b) Confirm RRFS is reachable on the free API and what it returns
- [x] Gust factor distribution per model and hour band from stored captures
- [x] Threshold design researched: gap vs own normal + sustained >= 14 (see Resume here); user sign-off pending
- [x] Line-chart preview under the bars, local only (2026-12-07)
- [x] Preview reworked to mean ± 1 SD whiskers + dashed mean gust; per-model lines were too many (user, 2027-01-01)
- [x] Rebuild analysis scripts in the repo (pipeline/gust_analysis/), not the scratchpad (user, 2027-01-01)
- [x] Distance test: forecast at the airport vs forecast at the site, both against the airport's
      1-minute observations (user idea, 2027-01-01). Does station distance limit the rule's skill?
      Result: only slightly (see findings, 2027-01-01).
- [x] Day outlook script for a club's question about a specific date (day_outlook.py, 2027-01-01)
- [ ] Decide bars vs lines for Wind after side-by-side look
- [ ] Pull 80 m wind for every model that has it (pipeline + publish)
- [ ] Add RRFS as a profile model (config, pullers, color slot validated, legend, specs)
- [ ] Warning light in the Wind section (rule in Resume here)
- [ ] specs.json "How it works" entry for gust factor; CHANGELOG; README

## Decisions
- Bars stay in place; a line version sits under them for comparison (user, 2026-12-07).
- ~~Line version = one sustained line per model + min-max gust band~~ — superseded 2027-01-01: too many lines to be useful (user).
- ~~Line version = mean of the selected models ± 1 sample SD whiskers, mean gust dashed without whiskers; per-model values on hover (user, 2027-01-01).~~ — superseded 2027-01-01: user wants gust whiskers too.
- Line version = mean ± 1 sample SD whiskers for both sustained (solid, filled dots) and gust (dashed, hollow dots, fainter whiskers); per-model values on hover (user, 2027-01-01).
- Gust factor stays hidden unless models broadly run above their own normal: a check-engine-light
  approach (user idea, 2026-12-07).
- ~~Flag on gust factor (gust/sustained)~~ superseded 2026-12-08: it missed Dec 5; use the
  gust-minus-sustained gap vs each model's own normal.
- Hourly feed only; the 15-minute feed is out of scope (user, 2026-12-07).
- 80 m counts as ground-level wind and the layer above it (user, 2026-12-07).
- The 20 mph limit stays on SUSTAINED wind (USC 9-3, config.WIND_SPEED_NOGO_MPH); the outside chat
  claimed it applies to gusts, which is wrong.

## Detours
- 2027-01-01: scratchpad scripts were lost; rebuilding them under pipeline/gust_analysis/ with a
  README. Analysis scripts live in the repo from now on, even work in progress (user).

## Open questions
- Wind display: keep bars or move to line charts? (preview built, user to compare)
- Sign-off on the proposed rule, and the LCO's answers on the 'choppy' cutoff and the listed days.

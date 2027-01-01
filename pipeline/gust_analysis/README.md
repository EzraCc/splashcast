# Ground-wind / gust analysis (work in progress)

Analysis behind `.claude/plans/ground-wind-gusts.md`: can the forecast tell an LCO when
gusts will be *frequent* ("every 10 seconds" vs "every 10 minutes")? Nothing here feeds
the site yet. The plan file holds the findings and decisions; this folder holds the code
that produced them, so they can be re-run as captures and observations accumulate.

Rebuilt 2027-01-01 from the plan's written method after the original scratchpad scripts
were lost. Analysis code lives here from now on, even when rough.

## Run (project venv, from the repo root)

```
source /home/ezrac/.venv/bin/activate
python pipeline/gust_analysis/fetch_asos1min.py --start 2026-08-01   # IEM 1-minute obs -> cache/
python pipeline/gust_analysis/gust_factor_stats.py                   # forecast-only tables
python pipeline/gust_analysis/backtest.py                            # rules vs observed choppiness
python pipeline/gust_analysis/shear.py                               # 80 m / first-level / hour-change
python pipeline/gust_analysis/station_vs_site.py                     # distance test (site vs station forecast)
python pipeline/gust_analysis/day_outlook.py hutto 2027-01-02         # one site/date: will gusts be frequent?
```

Each writes a markdown table to `results/`. Run `git pull` first: the cron commits new captures to GitHub, not to this copy. `cache/` (downloads, derived parquet) is
gitignored and rebuilt on demand.

## Files

| File | What |
|---|---|
| `common.py` | Capture loader (shortest non-negative lead per valid hour; same-day `_morning` snapshot wins, as in `splash_zones.py`), rolling per-model baselines, observed choppiness, site-to-station map |
| `fetch_asos1min.py` | IEM ASOS 1-minute `sknt` (2-min mean) and `gust_sknt` (5 s peak), one CSV per station-month |
| `gust_factor_stats.py` | Gust factor / gap by model, hour band, and month |
| `backtest.py` | Warning-light rules: precision, catch rate, time split, day level, per site |
| `shear.py` | Whether 80 m shear, first-pressure-level shear, or hour-to-hour change add anything |
| `station_vs_site.py` | Open-Meteo historical forecasts at the site and at the station, both scored against the station |
| `day_outlook.py` | For a club's question about one date: forecast per launch hour, the warning light, and how choppy the station was in past hours with a similar forecast (all stations, the site's own station, our captures). Needs `backtest.py` and `station_vs_site.py` run first (their caches) |

## Definitions

- **gap** = 10 m gust minus 10 m sustained (mph). **gust factor** = gust / sustained.
- **a80** = share of models whose gap is above their own 80th percentile for that hour band
  (8-9 / 10-12 / 13-15 / 16-17), over the 60 days before the date, pooled across sites,
  sustained >= 5 mph, at least 60 samples.
- **choppy** (observed) = 30% or more of the minutes within +/- 30 min of the hour have a
  5 s peak at least 8 mph above the 2-minute mean. Our cutoff, not yet confirmed by an LCO.
- **Proposed rule ("NEW")**: a80 >= 0.5 and model-median sustained >= 14 mph.

## Known differences from the 2026-12 numbers

- The original gust-factor tables pooled every capture (195,878 model-hours). These scripts keep only
  the shortest-lead capture per hour, so the counts are smaller; the medians come out about the same.
- The minimum minutes per observed hour (30) and the duplicate handling had to be chosen again when the
  scripts were rebuilt.

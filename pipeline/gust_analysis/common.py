"""Shared loaders for the ground-wind / gust analysis (plan: .claude/plans/ground-wind-gusts.md).

Work in progress. Rebuilt 2027-01-01 from the plan's written method after the
original scratchpad scripts were lost; numbers may differ slightly from the
2026-12-07/08 findings because captures have kept arriving and small choices
(minimum minutes per hour, duplicate handling) had to be re-made.

Forecast side: pipeline/data/<site>/live/<target>/captured_<date>[_morning].parquet
(long format: model, valid_time_local, variable, level_type, level_value, value).
For each (site, model, valid hour) keep the capture with the shortest non-negative
lead (latest capture_date on or before the valid date). A same-day capture uses its
_morning snapshot when one exists, the same rule splash_zones.py uses for History,
because the plain same-day file can be overwritten after flying is over.

Observed side: IEM ASOS 1-minute archive (fetch_asos1min.py), sknt = 2-minute mean,
gust_sknt = 5-second peak, both knots, valid times UTC.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
PIPELINE = HERE.parent
DATA = PIPELINE / "data"
CACHE = HERE / "cache"          # gitignored: re-downloadable / re-derivable
RESULTS = HERE / "results"      # committed: small tables the plan cites

sys.path.insert(0, str(PIPELINE))
import config  # noqa: E402

LOCAL_TZ = "America/Chicago"    # every site in config.SITES is on Central time
KT_TO_MPH = 1.15078
MODELS = ["gfs", "ecmwf", "gem", "icon", "arpege", "hrrr", "nbm"]  # NAM: all null from Open-Meteo

# Nearest ASOS station that HAS 1-minute data on IEM (the closest airport often
# doesn't). Distances from the 2026-12-08 findings.
SITE_STATION = {
    "hutto": "ATT",                  # Camp Mabry, 25.6 mi (Taylor T74 is closer but has no 1-min archive)
    "apache_pass": "ATT",            # 44.3 mi
    "hearne": "CLL",                 # 24.3 mi
    "tripoli_houston_south": "GLS",  # 14.6 mi
    "argonia": "ICT",                # 37.4 mi
    "gunter": "TKI",                 # 21.7 mi
    "sd_rocket_jockies": "ATY",      # 31.2 mi
    "leonard": "RVS",                # 13.3 mi
    "pawhuska": "BVO",               # 22.7 mi
    "eggemeyer": "SJT",              # 12.2 mi
    "seymour": "SPS",                # 58.8 mi
}

LAUNCH_HOURS = range(8, 18)  # 8am-5pm local, inclusive
HOUR_BANDS = [(8, 9, "8-9"), (10, 12, "10-12"), (13, 15, "13-15"), (16, 17, "16-17")]
DAY_BANDS = [(0, 5, "0-5"), (6, 9, "6-9"), (10, 12, "10-12"), (13, 16, "13-16"), (17, 19, "17-19"), (20, 23, "20-23")]

_CAP_RE = re.compile(r"captured_(\d{4}-\d{2}-\d{2})(_morning)?\.parquet$")


def band_of(hour: int, bands=HOUR_BANDS) -> str | None:
    for lo, hi, name in bands:
        if lo <= hour <= hi:
            return name
    return None


def _capture_files(site: str):
    """Yield (path, capture_date, is_morning, target_date) for one site."""
    for p in sorted((DATA / site / "live").glob("*/captured_*.parquet")):
        m = _CAP_RE.search(p.name)
        if not m:
            continue
        yield p, m.group(1), bool(m.group(2)), p.parent.name


def load_forecasts(sites=None, variables=("wind_speed", "wind_gusts"),
                   heights=(10.0,), pressure=False, use_cache=True) -> pd.DataFrame:
    """Long table: site, model, valid (naive local), capture_date, lead_days,
    variable, level_type, level_value, value. One row per (site, model, valid,
    variable, level) from the shortest-lead capture."""
    sites = list(sites or config.SITES)
    key = f"fc_{'-'.join(variables)}_{'-'.join(str(int(h)) for h in heights)}_{int(pressure)}_{len(sites)}.parquet"
    cpath = CACHE / key
    if use_cache and cpath.exists():
        newest = max(p.stat().st_mtime for s in sites for p, *_ in _capture_files(s))
        if cpath.stat().st_mtime > newest:
            return pd.read_parquet(cpath)

    frames = []
    for site in sites:
        files = list(_capture_files(site))
        # A same-day capture with a _morning twin: use the morning one only.
        morning = {(t, c) for _, c, is_m, t in files if is_m}
        for p, cap, is_m, tgt in files:
            if not is_m and cap == tgt and (tgt, cap) in morning:
                continue
            if is_m and cap != tgt:
                continue
            df = pd.read_parquet(p, columns=["model", "valid_time_local", "variable",
                                             "level_type", "level_value", "value"])
            keep = df["variable"].isin(variables) & (
                ((df["level_type"] == "height") & df["level_value"].isin(heights))
                | ((df["level_type"] == "pressure") & pressure))
            df = df[keep & df["model"].isin(MODELS)]
            if df.empty:
                continue
            df = df.assign(site=site, capture_date=cap, is_morning=is_m)
            frames.append(df)
    fc = pd.concat(frames, ignore_index=True)
    fc = fc.rename(columns={"valid_time_local": "valid"})
    fc["valid"] = pd.to_datetime(fc["valid"])
    vdate = fc["valid"].dt.normalize()
    fc["lead_days"] = (vdate - pd.to_datetime(fc["capture_date"])).dt.days
    fc = fc[(fc["lead_days"] >= 0) & fc["value"].notna()]
    # Shortest lead wins; morning beats a plain file of the same date. Two launch
    # folders can hold the same capture date (overlapping windows): identical
    # rows, so drop_duplicates after the sort just keeps one.
    fc = fc.sort_values(["lead_days", "is_morning"], ascending=[True, False])
    fc = fc.drop_duplicates(["site", "model", "valid", "variable", "level_type", "level_value"])
    fc = fc.drop(columns="is_morning").sort_values(["site", "model", "valid"]).reset_index(drop=True)
    CACHE.mkdir(parents=True, exist_ok=True)
    fc.to_parquet(cpath)
    return fc


def surface_wide(fc: pd.DataFrame | None = None, sites=None) -> pd.DataFrame:
    """One row per (site, model, valid): sus, gust (10 m, mph), gap, gf, hour, band."""
    if fc is None:
        fc = load_forecasts(sites)
    s = fc[(fc["level_type"] == "height") & (fc["level_value"] == 10.0)]
    w = s.pivot_table(index=["site", "model", "valid", "lead_days"], columns="variable",
                      values="value", aggfunc="first").reset_index()
    w = w.rename(columns={"wind_speed": "sus", "wind_gusts": "gust"}).dropna(subset=["sus", "gust"])
    w["gap"] = w["gust"] - w["sus"]
    w["gf"] = np.where(w["sus"] > 0, w["gust"] / w["sus"].where(w["sus"] > 0), np.nan)
    w["hour"] = w["valid"].dt.hour
    w["date"] = w["valid"].dt.normalize()
    w["band"] = w["hour"].map(band_of)
    return w


def rolling_p(w: pd.DataFrame, col="gap", q=0.8, window_days=60, min_sus=5.0,
              min_n=60) -> pd.DataFrame:
    """For each (model, band, date) the q-quantile of `col` over the window_days
    BEFORE that date, pooled across sites, hours with sus >= min_sus. NaN when
    fewer than min_n samples. Returns model, band, date, thr, n."""
    base = w[w["band"].notna() & (w["sus"] >= min_sus)]
    out = []
    dates = sorted(w["date"].unique())
    for (m, b), g in base.groupby(["model", "band"]):
        g = g.sort_values("date")
        gd = g["date"].values
        gv = g[col].values
        for d in dates:
            d = np.datetime64(d)
            lo, hi = np.searchsorted(gd, d - np.timedelta64(window_days, "D")), np.searchsorted(gd, d)
            n = hi - lo
            thr = np.quantile(gv[lo:hi], q) if n >= min_n else np.nan
            out.append((m, b, pd.Timestamp(d), thr, n))
    return pd.DataFrame(out, columns=["model", "band", "date", "thr", "n"])


def hourly_votes(w: pd.DataFrame, q=0.8, **kw) -> pd.DataFrame:
    """Launch-hour site-hours with: a_vote (share of rated models whose gap beats
    their own rolling q-quantile), n_rated, sus_med, gust_med (model medians)."""
    lw = w[w["hour"].isin(LAUNCH_HOURS)].copy()
    thr = rolling_p(w, q=q, **kw)
    lw = lw.merge(thr, on=["model", "band", "date"], how="left")
    lw["above"] = np.where(lw["thr"].notna(), (lw["gap"] > lw["thr"]).astype(float), np.nan)
    g = lw.groupby(["site", "valid"])
    h = pd.DataFrame({
        "a_vote": g["above"].mean(),          # mean ignores NaN = unrated models
        "n_rated": g["above"].count(),
        "n_models": g["model"].nunique(),
        "sus_med": g["sus"].median(),
        "gust_med": g["gust"].median(),
        "gap_med": g["gap"].median(),
    }).reset_index()
    h["hour"] = h["valid"].dt.hour
    h["date"] = h["valid"].dt.normalize()
    return h


def load_asos1min(stations=None) -> pd.DataFrame:
    """All cached 1-minute rows: station, valid (naive local), sknt, gust_sknt."""
    root = CACHE / "asos1min"
    files = sorted(root.glob("*.csv")) if stations is None else \
        sorted(p for s in stations for p in root.glob(f"{s}_*.csv"))
    frames = [pd.read_csv(p) for p in files if p.stat().st_size > 0]
    if not frames:
        raise SystemExit("no 1-minute data cached: run fetch_asos1min.py first")
    a = pd.concat(frames, ignore_index=True).rename(columns={"valid(UTC)": "valid_utc"})
    a["sknt"] = pd.to_numeric(a["sknt"], errors="coerce")
    a["gust_sknt"] = pd.to_numeric(a["gust_sknt"], errors="coerce")
    a = a.dropna(subset=["sknt", "gust_sknt"]).drop_duplicates(["station", "valid_utc"])
    t = pd.to_datetime(a["valid_utc"]).dt.tz_localize("UTC").dt.tz_convert(LOCAL_TZ)
    a["valid"] = t.dt.tz_localize(None)
    return a[["station", "valid", "sknt", "gust_sknt"]]


def observed_choppiness(spike_mph=8.0, min_minutes=30) -> pd.DataFrame:
    """Per (station, local hour): share of minutes in [hour-30min, hour+30min)
    whose 5 s peak beats the 2-min mean by >= spike_mph. Also obs sustained/gust."""
    a = load_asos1min()
    a["spike"] = (a["gust_sknt"] - a["sknt"]) * KT_TO_MPH >= spike_mph
    a["hour_valid"] = (a["valid"] + pd.Timedelta(minutes=30)).dt.floor("h")
    g = a.groupby(["station", "hour_valid"])
    o = pd.DataFrame({
        "chop": g["spike"].mean(),
        "minutes": g["spike"].size(),
        "obs_sus": g["sknt"].mean() * KT_TO_MPH,
        "obs_gust_max": g["gust_sknt"].max() * KT_TO_MPH,
    }).reset_index().rename(columns={"hour_valid": "valid"})
    return o[o["minutes"] >= min_minutes]


def joined(q=0.8, **kw) -> pd.DataFrame:
    """Forecast launch-hour votes joined to observed choppiness at each site's station."""
    h = hourly_votes(surface_wide(), q=q, **kw)
    h["station"] = h["site"].map(SITE_STATION)
    o = observed_choppiness()
    return h.merge(o, on=["station", "valid"], how="inner")


def write_result(name: str, text: str):
    RESULTS.mkdir(parents=True, exist_ok=True)
    (RESULTS / name).write_text(text)
    print(f"wrote {RESULTS / name}")


def md_table(df: pd.DataFrame, floatfmt="{:.2f}") -> str:
    cols = [str(c) for c in df.columns]
    lines = ["| " + " | ".join(cols) + " |", "|" + "|".join("---" for _ in cols) + "|"]
    for row in df.itertuples(index=False):
        cells = []
        for v in row:
            if isinstance(v, float):
                cells.append("" if np.isnan(v) else floatfmt.format(v))
            else:
                cells.append(str(v))
        lines.append("| " + " | ".join(cells) + " |")
    return "\n".join(lines) + "\n"

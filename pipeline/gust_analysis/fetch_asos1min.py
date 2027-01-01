"""Download IEM ASOS 1-minute wind (sknt, gust_sknt) for the stations in
common.SITE_STATION, one CSV per station per month, into cache/asos1min/.

Work in progress (plan: .claude/plans/ground-wind-gusts.md).

Months already cached are skipped unless they are the current or previous month
(IEM's 1-minute archive lags real time by days and fills gaps late), or --refresh.

    python pipeline/gust_analysis/fetch_asos1min.py --start 2026-08-01 --end 2026-12-31
"""

import argparse
import time
from datetime import date

import pandas as pd
import requests

from common import CACHE, SITE_STATION

URL = "https://mesonet.agron.iastate.edu/cgi-bin/request/asos1min.py"


def months(start: date, end: date):
    p = pd.Period(start, "M")
    while p <= pd.Period(end, "M"):
        yield p
        p += 1


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", default="2026-08-01")
    ap.add_argument("--end", default=str(date.today()))
    ap.add_argument("--stations", nargs="*", default=sorted(set(SITE_STATION.values())))
    ap.add_argument("--refresh", action="store_true")
    a = ap.parse_args()
    out = CACHE / "asos1min"
    out.mkdir(parents=True, exist_ok=True)
    recent = {pd.Period(date.today(), "M"), pd.Period(date.today(), "M") - 1}
    start, end = date.fromisoformat(a.start), date.fromisoformat(a.end)
    for st in a.stations:
        for p in months(start, end):
            f = out / f"{st}_{p}.csv"
            if f.exists() and not a.refresh and p not in recent:
                continue
            sts = p.start_time.strftime("%Y-%m-%dT00:00Z")
            ets = (p.end_time + pd.Timedelta(seconds=1)).strftime("%Y-%m-%dT00:00Z")
            r = requests.get(URL, params={
                "station": st, "vars": ["sknt", "gust_sknt"], "sts": sts, "ets": ets,
                "sample": "1min", "what": "download", "delim": "comma", "tz": "UTC",
            }, timeout=300)
            r.raise_for_status()
            f.write_text(r.text)
            n = max(r.text.count("\n") - 1, 0)
            print(f"{st} {p}: {n} rows")
            time.sleep(1)  # be polite to IEM


if __name__ == "__main__":
    main()

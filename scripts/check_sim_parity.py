"""Check that app.js's descent sim and splash_zones.simulate() agree.

The browser runs the drift integration live (simulateDrift(), app.js); the
pipeline runs the same physics for History/actuals and real-flight analysis
(simulate(), splash_zones.py). They're hand-maintained ports, so this runs
both on the same inputs and fails if any landing point differs by more than
a hair. Needs Playwright (already in the project venv) and the site served
locally:

    cd site && python -m http.server 8000      # in another terminal
    python scripts/check_sim_parity.py          # from the repo root

Cases cover the wind-locked limit, a fast drogue through a sharp reversal,
start (apogee) horizontal velocity, single deploy, several latitudes
(Coriolis), tracker-style spans with measured durations (phase 4th value),
and the returned exit velocity, plus real published wind profiles for every
site that has one.
"""

import json
import math
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "pipeline"))
import splash_zones as sz  # noqa: E402

URL = "http://localhost:8000/"
TOL_FT = 0.01

SHEAR = [[0, 10, 90], [4900, 10, 90], [5100, 30, 270], [12000, 30, 270], [50000, 60, 250]]
VEER = [[0, 8, 180], [3000, 25, 220], [9000, 45, 260], [20000, 70, 280], [40000, 40, 300]]


def synthetic_cases():
    out = []
    for name, prof in (("shear", SHEAR), ("veer", VEER)):
        for lat in (0.0, 31.0, 45.0):
            out.append((f"{name} dual lat{lat:g}", prof, 10000.0, [[100.0, 10000.0, 1500.0], [20.0, 1500.0, 0]], 400.0, [0, 0], lat))
        out.append((f"{name} single", prof, 3000.0, [[20.0, 3000.0, 0]], 400.0, [0, 0], 31.0))
        out.append((f"{name} apogee-vel", prof, 30000.0, [[90.0, 30000.0, 1000.0], [22.0, 1000.0, 0]], 1300.0, [150.0, -60.0], 37.0))
        # 1 Hz tracker-style spans: ~95 ft under drogue, ~19 ft under main, measured seconds.
        spans, alt = [], 6000.0
        while alt > 0:
            dz = 95.0 if alt > 1200 else 19.0
            bottom = max(0.0, alt - dz)
            spans.append([None, alt, bottom, 1.0 + 0.1 * (len(spans) % 3)])
            alt = bottom
        out.append((f"{name} fix spans", prof, 6000.0, spans, 400.0, [40.0, 10.0], 31.0))
    return out


def real_cases():
    """One published live profile per site: its highest-altitude model at the
    first hour, flown to the site's tallest published apogee."""
    out = []
    for site_dir in sorted((ROOT / "site" / "data").iterdir()):
        files = sorted(site_dir.glob("live/*/splash_zones_captured_*.json"))
        if not files:
            continue
        d = json.loads(files[-1].read_text())
        profiles, dp = d.get("wind_profiles"), d.get("descent_params")
        if not profiles or not dp:
            continue
        hour = sorted(profiles, key=int)[0]
        model, prof = max(profiles[hour].items(), key=lambda kv: kv[1][-1][0])
        apogee = float(max(d["altitudes"]))
        main = float(dp["main_deploy_altitude_ft"])
        lat = (d.get("site_geometry") or {}).get("site_lat", 35.0)
        out.append((f"real {site_dir.name} {model}", prof, apogee, [[90.0, apogee, main], [20.0, main, 0]], float(dp["site_elev_ft"]), [0, 0], lat))
    return out


def main():
    cases = synthetic_cases() + real_cases()
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page()
        page.goto(URL)
        page.wait_for_function("typeof simulateDrift === 'function' && typeof SITE_GEOMETRY !== 'undefined'")
        worst = 0.0
        failed = 0
        for name, prof, apogee, phases, elev, vel, lat in cases:
            js = page.evaluate(
                "([prof, apogee, phases, elev, vel, lat]) => ({"
                " end: simulateDrift(prof, apogee, phases, elev, undefined, vel, lat, true),"
                " path: simulateDriftPath(prof, apogee, phases, elev, undefined, vel, lat).at(-1) })",
                [prof, apogee, phases, elev, vel, lat],
            )
            py = sz.simulate([tuple(r) for r in prof], apogee, [tuple(ph) for ph in phases], elev,
                             start_vel_ftps=tuple(vel), lat_deg=lat, return_velocity=True)
            d_end = math.hypot(js["end"][0] - py[0], js["end"][1] - py[1])
            d_vel = math.hypot(js["end"][2] - py[2], js["end"][3] - py[3])
            d_path = math.hypot(js["path"]["x_ft"] - js["end"][0], js["path"]["y_ft"] - js["end"][1])
            worst = max(worst, d_end)
            # simulateDriftPath() adds a stop at every reported wind level, so it
            # samples wind differently from simulateDrift(). On a 50 ft grid that's
            # < 1 ft; with ~95 ft tracker spans across the synthetic 200 ft reversal
            # it's a few ft. JS-vs-Python (d_end, d_vel) stays exact either way.
            path_tol = 5.0 if "fix spans" in name else 1.0
            ok = d_end <= TOL_FT and d_vel <= TOL_FT and d_path < path_tol
            failed += not ok
            print(f"{'ok ' if ok else 'BAD'} {name:<34} py=({py[0]:9.1f},{py[1]:9.1f})  js-py={d_end:.2e} ft  vel={d_vel:.1e}  path-end={d_path:.3f} ft")
        browser.close()
    print(f"{len(cases) - failed}/{len(cases)} agree; worst JS-vs-Python {worst:.2e} ft")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()

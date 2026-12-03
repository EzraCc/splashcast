Status: backlog
Priority: medium
Type: new-feature
Last updated: 2026-12-03

# Black Rock (BALLS) site + ultra-high-altitude ceiling

## Context
Imported 2026-12-03 from a planning session held 2026-09-14 → 09-23 on another
machine (no repo access at the time). The goal was supporting BALLS at Black Rock
Desert near Gerlach, NV, where waivers run to about 400,000 ft (historically about 500k),
against today's tallest site, Argonia at 50,000 ft. BALLS 34 (2026-09-25 → 27) passed
before any of this was built. The session's "before the event" and "flyer briefing" items
are expired, so the realistic target is **BALLS 2027 (late September)**.

The main point is that above about 50k ft this is a different regime, not more of the same.
Real wind data runs out (the top usable level varies by model), the atmosphere model in
`splash_zones.py` is explicitly "NOT valid" past roughly 50k ft, and the descent stops being
quasi-terminal. Physics and numbers are in
[research/high-altitude-descent-physics.md](research/high-altitude-descent-physics.md).
The descent-model changes themselves live in
[descent-physics-upgrade.md](descent-physics-upgrade.md). This file covers the site, the
data, and the regime split.

## Tasks
- [ ] **Per-site local timezone.** `config.SITE_TZ = "America/Chicago"` is global and used
      by the pulls, `splash_zones._SITE_TZ` and `analyze_real_flight.py`. Black Rock is
      `America/Los_Angeles`. Every displayed time and the launch window are site-local
      (window opens 09:00 local), with UTC kept internal only. Also check the far-tier cron's
      `--assume-utc-offset` slots (they target Chicago-local 06:00/18:00),
      `cron_cutoff_hour_utc`, and `MORNING_SNAPSHOT_HOUR_LOCAL`. This blocks everything else here.
- [ ] Add the site entry: Black Rock Desert (Gerlach, NV), approx lat 40.8707, lon −119.1070
      (from N40°52.241′ W119°06.417′, a placeholder that isn't survey data), elevation **3,906 ft MSL**
      (USGS point query at those coords; Gerlach town is 3,944 ft; the playa is flat enough that
      ~100 ft doesn't matter). Waiver: no published number was found (searched
      2026-12-03), so use a placeholder until the user supplies it. The display cap below makes it
      mostly moot.
- [ ] Confirm pad coordinates against the organizer's posted waypoint for the year. The pad
      moves with playa conditions.
- [ ] Burn-ban: Nevada has no TX-style feed. Mark it unsupported the same way the KS/SD sites are.
- [ ] Add the BALLS rule to `launch_calendar.json` (late-September multi-day event) via the
      `launch_schedule.py` helpers.
- [ ] Run `fetch_site_maps.py` for the site. Check that the zoom and extent make sense for a
      multi-mile drift radius.
- [ ] Replace the two-layer ICAO density model with **US Standard Atmosphere 1976** (7 layers to
      86 km plus an exponential tail) in both `splash_zones.py` and `app.js`. Keep the Python and JS
      ports matching to <1e-6, the same standard the existing ports were held to.
- [ ] Record **per-model wind-data ceilings** explicitly (HRRR is trustworthy well below
      50 hPa / 68k ft; GFS goes higher; the top levels are sponge layer). Split
      `modelCeilingFt` (top of real wind data, per model) from the sim ceiling (site waiver).
- [ ] Above a model's ceiling, use **zero wind** by default instead of today's `interp()`
      behaviour, which holds the top level's wind constant. With a drogue from apogee, that choice
      is worth about 250 m. Show it as a labelled uncertainty band.
- [ ] UI: visually mark the altitude band where a prediction is no longer forecast-driven, so a
      forecast zone and an extrapolated zone can't be confused.
- [ ] Check what pressure levels Open-Meteo actually serves per model at this site (GFS
      may reach 10 hPa or above). Extend `levels_mb_for_site()` to the site's ceiling.
- [ ] **Display cap at the wind-data ceiling (~105k ft), all sites.** Presets/slider and
      the drawn profile stop at min(site waiver, ~105k ft). The user can still *type* a higher
      apogee. The sim then carries the vehicle's horizontal velocity with zero wind above the
      data ceiling and back down (see descent-physics-upgrade).
- [ ] **Hidden over-waiver unlock, all sites: `?isWaiverUnlocked=1`.** Lets the typed apogee exceed
      the site's waiver (for building splash data for FAA waiver-increase applications). Only ever
      entered by hand in the URL, with no GUI control or link anywhere. Once seen, persist it
      (localStorage) so it survives reloads and the param can be dropped. Decide how to clear it
      (e.g. `?isWaiverUnlocked=0`). Keep it out of generated permalinks. Use the same name for
      the internal flag and the localStorage key.
- [ ] README and `docs/adding-a-site.md`: document the new regime and the timezone field.

## Decisions
- Split the model where real wind data runs out. Never extrapolate the last real level
  upward without saying so. (Session, 2026-09-14.)
- Zero wind above the data ceiling is the honest default, with the band labelled rather than hidden.
- The site's coordinates and elevation are placeholders until the year's waypoint is posted.
  Elevation doesn't need rechecking.

- 2026-12-03 (user): Splashcast shows only up to about 105k ft, where the wind models stop, but
  accepts typed apogees above that. Above the data there is no wind; horizontal velocity
  is carried through and bled off by drag on the way down.
- 2026-12-03 (user): exceeding a site's waiver is allowed at every site, but only via a
  hand-entered hidden URL param, stored behind the scenes. Use case: FAA waiver-increase
  applications.
- ~~Param name `?breakWaiverP=1`~~ — superseded 2026-12-03: renamed to `?isWaiverUnlocked=1`
  (user's choice), matching the codebase's `is`/`has` boolean prefix style rather than a
  Lisp-style `P` suffix.
- Param, internal flag and localStorage key are all named `isWaiverUnlocked`.
- 2026-12-03 (user): times are site-local everywhere a user sees them. Launch window opens 09:00
  local. UTC is internal normalization only.

## Detours
- (none yet)

## Open questions
- Actual BALLS waiver ceiling and radius (not found publicly; user to supply).
- Confirm the exact 105k ft cap number per model. GFS may reach a bit higher, HRRR far less.
  A fixed 105k vs. per-model cap is still open.
- Should a 400k ft site run the full descent integrator for every model/hour in the cron, or
  only client-side? This depends on how heavy the integrator ends up.

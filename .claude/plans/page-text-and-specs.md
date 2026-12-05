Status: in-progress
Priority: medium
Type: refinement
Last updated: 2026-12-04

# Page text pass + "How it works" specs

## Context
User (2026-12-04): the app page's descriptive text is too verbose, like the KML text was. Keep on-page text
short and readable by any flyer, and move the technical detail (sim method, sources, caveats) into a separate
JSON file. A button placed after the plain text loads that detail into the page when someone wants it. A
companion page lays out the whole JSON as a readable reference (the UX for the file).

## Design
- `site/assets/specs.json`: `{format, updated, sections: [{id, title, summary, body}]}`. `body` is a list of
  blocks: a string (paragraph), `{"list": [...]}`, or `{"terms": [[term, definition], ...]}`. Plain text,
  `**bold**` only. Static methodology only: per-flight numbers stay on the page.
- On the page: a short hint, then a `How it works` button (`.spec-btn`, `data-spec=<id>`). The first click
  fetches specs.json once; the section opens inline under the hint, ending with a link to the full page.
- Hints that the JS rewrites (mode changes) go through `setHint(id, text, specId)`, so the button survives.
- `site/specs.html` + `assets/js/specs.js`: contents list, search filter, one card per section with
  anchors (`specs.html#rates`), a link back to the app, and a JSON download. Uses app.css theme variables.

## Tasks
- [x] specs.json: every technical passage moved there, nothing dropped
- [x] Short text in index.html (rates, rail angle, altitudes, models, time/history, 3D, accuracy, footnote)
- [x] Short text in app.js (mode hints, rate hint, real-flight hint, apogee notes, dial-disabled title)
- [x] Short text in flight-analysis.js (summary note, smoothing note and hint)
- [x] `How it works` button + inline panel + CSS
- [x] specs.html companion page
- [x] Check in headless Chromium (light/dark, no console errors), changelog, README
- [x] Download KML in the analysis header (`track_kml` in summaries; data rebuilt on main after merge)
- [x] Fix: switching flights closes the analysis; box X works over an analysis
- [x] Real-flight box: sim labelled descent-only, landings measured from apogee (`sim` in summaries)
- [x] Landing comparison leads with the split; stray 3D markers after unpin fixed
- [x] 2D landing markers removed (pick from the list); 3D configured-pad points no longer shifted by the pad move
- [x] Box and analysis reframed: prediction, then flight ("flight went … shorter/farther"); Ascent note
- [ ] Merge to main and push (awaiting user OK)

## Decisions
- Post-apogee coast handling is for real flights only (user, 2026-12-04). Forecast sims keep starting at apogee with the drogue out; a forecast coast would need a per-rocket coast time.
- Button label: "How it works" (user: "Get specs" can be labeled something else).
- Safety/legal text (disclaimer, burn ban, heat/cold warnings, 35 fps cap) stays on the page: it's for
  everyone, not technical detail.

## Detours
- 2026-12-04: specs.json first went in site/data/; moved to site/assets/ (feature branches stay out of
  site/data, cron rule).
- 2026-12-04: analysis-panel buttons did nothing: those panels stop click bubbling. Listener moved to the
  capture phase.

- 2026-12-04: user testing found the real-flight box X dead over an open analysis and the analysis not
  following a flight switch. Fixed here (same files as this feature).
- 2026-12-04: Hutto 2026-11-07 NMEA conversion (branch `hrrr-from-repo`): NMEA path had no KML, GPS altitude jumps broke liftoff/main/landing; fixed with the log's Eggtimer baro telemetry. HRRR actuals now read from the repo and bracket the apogee time (was fixed 11/13). Published data for it still to be generated on main.
- 2026-12-04: real-flight sim starts after a post-apogee coast (find_sim_start), from the Hutto 11-07 review; apogee velocity from post-blackout fixes. On `hrrr-from-repo`.

## Open questions
- (none)

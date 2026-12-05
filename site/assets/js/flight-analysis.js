// Model analysis (was "Flight analysis"; .claude/plans/model-comparison.md):
// per-250 ft band deltas between two fields --
//   field 2: the forecast being judged, a capture (T-7..T-0, or T+1, the
//            HRRR analysis) and a model; kept in step with the Forecast age
//            legend (state.pinnedCapture) and with clicking a model path in 3D;
//   field 1: what it's compared to -- the real flight (opened from one), T+1,
//            or another T-x model.
// Real flight vs a model: the per-fix restart (model-compare.js
// mcRealVsModel(), a port of pipeline/flight_analysis.py) over the flight's
// analysis file (built with `analyze_real_flight.py kml ... --analysis`,
// fetched only when asked for). Two sims: mcSimVsSim() band by band.
//
// Every sim in one analysis shares a start (faCtx()): opened from a real
// flight, that flight's sim start (apogee, or past a coast), measured rates,
// start velocity and descent time, whichever fields are picked; opened from
// the History panel, the current altitude, rate, deploy and time.
//
// While open: the page switches to the 3D view, the day-long weather panel
// and forecast accuracy table hide, and this section shows collapsible
// panels in their place. descent3d.js draws the comparison's paths (and the
// GPS track) and the per-band arrows from FLIGHT_ANALYSIS. Close returns
// everything to normal.
//
// Globals from app.js: REAL_FLIGHTS, pinnedRealFlightIndex, render(),
// REAL_FLIGHT_COLOR, realFlightBox, HISTORY, state, MODEL_LABELS,
// MODEL_COLORS_HEX, MODEL_LEGEND_ORDER, ACTUAL_CAPTURE, leadDaysLabel(),
// landingCompare(); from model-compare.js: mcProfileFor(), mcRealVsModel(),
// mcSimVsSim(), mcAnalysisMinutes(); from descent3d.js: renderDescent3D().

// { flightIdx (null without a flight), data (the analysis file, null
//   without a flight), f1, f2, variant, hoverBand, pinBand, showDeltas,
//   cache } while open
let FLIGHT_ANALYSIS = null;
const faAvailability = new Map(); // analysis path -> Promise<boolean>

const FA_MPH_PER_FTPS = 3600 / 5280;
// Error-size classes (mph of wind error across a band) and their ramp: one
// hue, light -> dark on the light surface, dark -> light on the dark surface,
// both validated with the dataviz skill's validator (--ordinal).
const FA_ERR_BREAKS = [2, 5, 8, 12];
const FA_ERR_LABELS = ['< 2', '2-5', '5-8', '8-12', '12+'];
const FA_RAMP_LIGHT = ['#84b9f3', '#519ced', '#2370cd', '#1757ac', '#0e3d7e'];
const FA_RAMP_DARK = ['#1757ac', '#2370cd', '#338ced', '#6aabf1', '#b6d5f8'];
// T+1 on the panels: the map's own lime (app.js PROJECTION_MARKER_COLOR),
// outlined (seriesOutlineStyle()/seriesSwatchStyle()) for contrast.

// --- fields ------------------------------------------------------------------
// A field is {kind: 'real'} | {kind: 'actual'} | {kind: 'forecast', capture, model}.
function faFieldKey(f) {
  return !f ? '' : f.kind === 'forecast' ? `${f.capture}:${f.model}` : f.kind;
}
function faParseField(str) {
  if (!str) return null;
  if (str === 'real' || str === 'actual') return { kind: str };
  const [capture, model] = str.split(':');
  return capture && model ? { kind: 'forecast', capture, model } : null;
}
function faSameField(a, b) { return faFieldKey(a) === faFieldKey(b); }
// Models with wind profiles in a capture, in Model-legend order.
function faCaptureModels(capture) {
  const byHour = HISTORY?.wind_profiles_by_capture?.[capture];
  if (!byHour) return [];
  const have = new Set(Object.values(byHour).flatMap(h => Object.keys(h)));
  return MODEL_LEGEND_ORDER.filter(m => have.has(m));
}
function faFieldLabel(f) {
  if (!f) return '';
  if (f.kind === 'real') return 'Flight';
  if (f.kind === 'actual') return 'T+1';
  return `${MODEL_LABELS[f.model] || f.model.toUpperCase()} ${leadDaysLabel(f.capture, HISTORY.target_date)}`;
}
// Longer form for headings: what the field is.
function faFieldLongLabel(f) {
  if (!f) return '';
  if (f.kind === 'real') return 'the real flight (GPS)';
  if (f.kind === 'actual') return 'T+1, the HRRR analysis';
  return `${faFieldLabel(f)} (captured ${f.capture})`;
}
// Line colour: the flight's pink, the HRRR-analysis gold, or the model's own.
function faFieldColor(f) {
  if (!f) return '#888';
  if (f.kind === 'real') return REAL_FLIGHT_COLOR;
  if (f.kind === 'actual') return faSimColor();
  return MODEL_COLORS_HEX[f.model] || '#888';
}
function faHasReal() { return !!(FLIGHT_ANALYSIS && FLIGHT_ANALYSIS.data && FLIGHT_ANALYSIS.f1.kind === 'real'); }
function faFlight() { return FLIGHT_ANALYSIS && FLIGHT_ANALYSIS.flightIdx !== null ? REAL_FLIGHTS[FLIGHT_ANALYSIS.flightIdx] : null; }

// The shared start every sim in this analysis runs from (see the header).
// origin: where the sims start, ft from the CONFIGURED pad (descent3d.js
// draws it with toScreenAbs()). velFor(profile): start velocity.
function faCtx() {
  const fa = FLIGHT_ANALYSIS;
  const flight = faFlight();
  const elev = DATA.descent_params.site_elev_ft;
  const fc = flight && fa.data ? mcFlightCtx(flight, fa.data) : null;
  if (fc) return Object.assign(fc, { sig: `flight${fa.flightIdx}` });
  const altFt = resolveMapAltFt();
  const r = groundEquivalentRateFps(state.rateFps, elev);
  const mainFt = DATA.descent_params.main_deploy_altitude_ft;
  const phases = state.deploy === 'dual' ? [[r.drogue, altFt, mainFt], [r.main, mainFt, 0]] : [[r.main, altFt, 0]];
  const shift = railShiftFt(altFt);
  return { startFt: altFt, origin: { x: shift.x + padOffsetFt.x, y: shift.y + padOffsetFt.y }, phases, velFor: () => [0, 0],
           timeMinutes: state.timeMinutes, from: 'apogee',
           sig: `none|${altFt}|${state.rateFps.drogue}|${state.rateFps.main}|${state.deploy}|${state.timeMinutes}|${shift.x}|${shift.y}|${padOffsetFt.x}|${padOffsetFt.y}` };
}
function faProfile(f, ctx) { return f.kind === 'real' ? null : mcProfileFor(f, ctx.timeMinutes); }

// One view per track variant (real flight) or one 'sim' view (two sims):
// the variant's own track data plus the calculator's bands for the current
// fields. Cached on the fields + start; recomputed when either changes.
function faViews() {
  const fa = FLIGHT_ANALYSIS;
  if (!fa) return null;
  const ctx = faCtx();
  const sig = `${faFieldKey(fa.f1)}|${faFieldKey(fa.f2)}|${ctx.sig}`;
  if (fa.cache && fa.cache.sig === sig) return fa.cache.views;
  const p2 = faProfile(fa.f2, ctx);
  let views = null;
  if (p2 && fa.f1.kind === 'real' && fa.data) {
    views = {};
    for (const [key, v] of Object.entries(fa.data.variants)) {
      const r = mcRealVsModel(fa.data, key, p2);
      views[key] = Object.assign({}, v, { bands: r.bands, fixes_sim: r.fixes_sim, totals: r.totals });
    }
  } else if (p2) {
    const p1 = faProfile(fa.f1, ctx);
    if (p1) {
      // Each sim starts at its own wind (past a coast) or the shared velocity.
      const r = mcSimVsSim(p1, p2, { startFt: ctx.startFt, phases: ctx.phases, startVel: ctx.velFor(p1), startVelCmp: ctx.velFor(p2), origin: ctx.origin });
      views = { sim: { key: 'sim', label: 'Sims', description: '', phases: [], spans: [], bands: r.bands, totals: r.totals, landing: r.landing } };
    }
  }
  // Landing of field 2's sim (and field 1's when it's a sim), from the start.
  const land = prof => prof ? mcLandingFrom(ctx, prof) : null;
  // Two sims: the landings from the band run itself, so the band deltas add
  // up to the gap exactly (a separate full sim slices the descent a little
  // differently). Real flight: field 2's full sim from the start.
  const simLand = views && views.sim ? views.sim.landing : null;
  fa.cache = { sig, views, ctx, landing2: simLand ? simLand.cmp : land(p2), landing1: fa.f1.kind === 'real' ? null : simLand ? simLand.ref : null };
  return views;
}
// The selected view: the chosen track variant (real flight) or the sim view.
// Every display reads bands/spans/sims through this, so switching fields or
// the Track buttons changes all of them together.
function faVariant() {
  const views = faViews();
  if (!views) return null;
  return views[FLIGHT_ANALYSIS.variant] || views.sim || null;
}
function faAllViews() { const v = faViews(); return v ? Object.values(v) : []; }
// (x, y) of track fix k in the selected variant (raw x/y when unsmoothed).
function faXY(k) {
  const v = faVariant(), tr = FLIGHT_ANALYSIS.data.track[k];
  return v && v.xy ? v.xy[k] : [tr[2], tr[3]];
}
function faSetVariant(key) {
  if (!FLIGHT_ANALYSIS || !FLIGHT_ANALYSIS.data || FLIGHT_ANALYSIS.variant === key || !FLIGHT_ANALYSIS.data.variants[key]) return;
  FLIGHT_ANALYSIS.variant = key;
  FLIGHT_ANALYSIS.hoverBand = null;
  faRenderPanels();
  if (typeof renderDescent3D === 'function') renderDescent3D();
  if (typeof syncUrl === 'function') syncUrl();
}
function faPFmt(p) { return p < 1e-6 ? '< 10\u207b\u2076' : p < 0.001 ? p.toExponential(0) : p.toFixed(3); }

function faIsDark() {
  const t = document.documentElement.dataset.theme;
  if (t === 'dark') return true;
  if (t === 'light') return false;
  return !!(window.matchMedia && window.matchMedia('(prefers-color-scheme: dark)').matches);
}
function faCss(name, fallback) {
  const root = document.querySelector('.viz-root') || document.documentElement;
  return getComputedStyle(root).getPropertyValue(name).trim() || fallback;
}
function faRamp() { return faIsDark() ? FA_RAMP_DARK : FA_RAMP_LIGHT; }
function faSimColor() { return PROJECTION_MARKER_COLOR; }
// style="" attribute for an SVG mark in a field colour (outline for lime).
// A legend's line sample. Lime gets a drawn casing: a drop-shadow filter is
// clipped to a horizontal line's zero-height box.
function faLegendLine(col, dash) {
  const d = dash ? ` stroke-dasharray="${dash}"` : '';
  const cas = col === PROJECTION_MARKER_COLOR ? `<line x1="0.5" y1="5" x2="25.5" y2="5" stroke="${PROJECTION_MARKER_STROKE}" stroke-width="4"${d}/>` : '';
  return `${cas}<line x1="1" y1="5" x2="25" y2="5" stroke="${col}" stroke-width="2"${d}/>`;
}
function faOutlineAttr(col) { const st = seriesOutlineStyle(col); return st ? ` style="${st}"` : ''; }
function faErrClass(mph) {
  let k = 0;
  while (k < FA_ERR_BREAKS.length && mph >= FA_ERR_BREAKS[k]) k++;
  return k;
}
function faErrColor(mph) { return faRamp()[faErrClass(mph)]; }

// data/<site>/real_flights/<stem>_summary.json -> .../analysis/<stem>_analysis.json
function faAnalysisPath(flight) {
  const p = flight && flight._path;
  if (!p) return null;
  const i = p.lastIndexOf('/');
  return p.slice(0, i) + '/analysis/' + p.slice(i + 1).replace('_summary.json', '_analysis.json');
}

function faCheckAvailable(flight) {
  const path = faAnalysisPath(flight);
  if (!path) return Promise.resolve(false);
  if (!faAvailability.has(path)) {
    faAvailability.set(path, fetch(path, { method: 'HEAD', cache: 'no-cache' }).then(r => r.ok).catch(() => false));
  }
  return faAvailability.get(path);
}

// The flight's standard KML (summary's track_kml, relative to the summary's
// folder: tracks/<date>/<HHMM>_<rocket>_<motor>.kml), or null.
function faKmlPath(flight) {
  const p = flight && flight._path;
  if (!p || !flight.track_kml) return null;
  return p.slice(0, p.lastIndexOf('/') + 1) + flight.track_kml;
}

// Called after the real-flight box renders: adds the button when this
// flight has a local analysis file.
function faDecorateRealFlightBox() {
  const idx = pinnedRealFlightIndex;
  if (idx === null || FLIGHT_ANALYSIS) return;
  const flight = REAL_FLIGHTS[idx];
  faCheckAvailable(flight).then(ok => {
    if (!ok || pinnedRealFlightIndex !== idx || realFlightBox.style.display !== 'block') return;
    if (realFlightBox.querySelector('.fa-open-btn')) return;
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'fa-open-btn';
    btn.textContent = 'Model analysis';
    btn.title = 'Where along the descent a forecast or the HRRR analysis differed from this flight, band by band';
    btn.addEventListener('click', evt => { evt.stopPropagation(); faOpen(idx); });
    // Right under the title: the box can be taller than the window (it's
    // fixed-position), so a button at the bottom could be out of reach.
    const first = realFlightBox.firstElementChild;
    if (first) first.after(btn); else realFlightBox.appendChild(btn);
  });
}

// Default field 2: the pinned forecast age (or T+1) and the first selected
// model it has; else the latest capture.
function faDefaultF2(modelHint, skipActual = false) {
  const pin = state.isolatedCapture ?? state.pinnedCapture;
  if (pin === ACTUAL_CAPTURE && hasActualCapture() && !skipActual) return { kind: 'actual' };
  const capture = (pin && HISTORY.captures.includes(pin)) ? pin : HISTORY.captures[HISTORY.captures.length - 1];
  const models = faCaptureModels(capture);
  const model = (modelHint && models.includes(modelHint)) ? modelHint
    : models.find(m => state.selectedModels.has(m)) || models[0];
  return model ? { kind: 'forecast', capture, model } : null;
}
// Default field 1: the flight, else T+1, else the same model one capture later.
function faDefaultF1(f2, withFlight) {
  if (withFlight) return { kind: 'real' };
  if (hasActualCapture() && !(f2 && f2.kind === 'actual')) return { kind: 'actual' };
  if (f2 && f2.kind === 'forecast') {
    const later = HISTORY.captures.filter(c => c > f2.capture && faCaptureModels(c).includes(f2.model));
    if (later.length) return { kind: 'forecast', capture: later[later.length - 1], model: f2.model };
  }
  return null;
}

// Opens the analysis. idx: a real flight with an analysis file (fetched), or
// null for two sims with no flight (opened from the History panel or a 3D
// path click). opts (also from a shared link, see applyUrlRealFlight()):
// variant = Track key, bandTop = top ft of the band to pin, showDeltas,
// f1/f2 = fields, model = field 2's model (a clicked path).
async function faOpen(idx, opts = {}) {
  if (!HISTORY) return;
  let data = null;
  if (idx !== null && idx !== undefined) {
    try {
      data = await (await fetch(faAnalysisPath(REAL_FLIGHTS[idx]), { cache: 'no-cache' })).json();
    } catch (e) {
      console.error('model analysis load failed', e);
      return;
    }
    if (!data.variants) { console.error('analysis file predates smoothing variants: re-run analyze_real_flight.py --analysis'); return; }
  } else idx = null;
  // A real flight with no published T+1 yet compares with the latest forecast.
  let f2 = opts.f2 || (data && hasActualCapture() && !opts.model ? { kind: 'actual' } : faDefaultF2(opts.model));
  let f1 = opts.f1 || faDefaultF1(f2, !!data);
  // No flight and the T+1 row selected: T+1 is the reference (field 1) and
  // field 2 the latest forecast -- T+1 has nothing to be compared against.
  if (!opts.f2 && !opts.f1 && !data && f2 && f2.kind === 'actual') {
    f1 = { kind: 'actual' };
    f2 = faDefaultF2(opts.model, true);
  }
  if (!f1 || !f2 || faSameField(f1, f2)) { console.warn('model analysis: nothing to compare on this date'); return; }
  const variant = data ? (opts.variant && data.variants[opts.variant] ? opts.variant : (data.default_variant || 'raw')) : 'sim';
  FLIGHT_ANALYSIS = { flightIdx: idx, data, f1, f2, hoverBand: null, pinBand: null, variant, showDeltas: opts.showDeltas !== false, cache: null };
  const V = faVariant();
  if (!V) { FLIGHT_ANALYSIS = null; console.warn('model analysis: no wind profile for one of the fields'); return; }
  const pinIdx = opts.bandTop == null ? -1 : V.bands.findIndex(b => b.top === opts.bandTop);
  FLIGHT_ANALYSIS.pinBand = pinIdx >= 0 ? pinIdx : null;
  faPinLegendToF2();
  faSyncDeltaToggle();
  realFlightBox.style.display = 'none';
  document.body.classList.add('fa-active');
  const btn3d = document.querySelector('#map-view-toggle [data-mode="3d"]');
  if (btn3d && mapViewMode !== '3d') btn3d.click();
  faRenderPanels();
  render(); // also writes the analysis into the URL (syncUrl)
  if (FLIGHT_ANALYSIS && FLIGHT_ANALYSIS.pinBand !== null) faScrollTableToPin();
  document.getElementById('flight-analysis').scrollIntoView({ behavior: 'smooth', block: 'nearest' });
}

// Field 2's capture drives the Forecast age pin, so the legend, the 2D view
// and 3D agree on what's being judged.
function faPinLegendToF2() {
  const fa = FLIGHT_ANALYSIS;
  if (!fa) return;
  state.pinnedCapture = fa.f2.kind === 'actual' ? ACTUAL_CAPTURE : fa.f2.capture;
  state.isolatedCapture = null;
  if (typeof buildTimeLegend === 'function') buildTimeLegend();
}
// Sets a field and redraws everything. which: 'f1' | 'f2'.
function faSetField(which, f) {
  const fa = FLIGHT_ANALYSIS;
  if (!fa || !f) return;
  const other = which === 'f1' ? fa.f2 : fa.f1;
  if (faSameField(f, other)) return;
  if (which === 'f2' && f.kind === 'real') return; // the flight is only ever field 1
  fa[which] = f;
  fa.hoverBand = null; fa.pinBand = null;
  if (fa.f1.kind !== 'real' && fa.data) fa.variant = fa.variant === 'sim' ? (fa.data.default_variant || 'raw') : fa.variant;
  if (which === 'f2') faPinLegendToF2();
  faRenderPanels();
  render();
}
function faSwap() {
  const fa = FLIGHT_ANALYSIS;
  if (!fa || fa.f1.kind === 'real') return;
  [fa.f1, fa.f2] = [fa.f2, fa.f1];
  fa.hoverBand = null; fa.pinBand = null;
  faPinLegendToF2();
  faRenderPanels();
  render();
}
// A model path clicked in 3D (descent3d.js): opens the analysis on it, or
// makes it field 2 of the open one (same capture).
function faPickModel(model) {
  const fa = FLIGHT_ANALYSIS;
  if (!fa) {
    const idx = pinnedRealFlightIndex;
    const open = withFlight => faOpen(withFlight ? idx : null, { model });
    if (idx !== null) faCheckAvailable(REAL_FLIGHTS[idx]).then(ok => open(ok)); else open(false);
    return;
  }
  const capture = fa.f2.kind === 'forecast' ? fa.f2.capture
    : (state.pinnedCapture && state.pinnedCapture !== ACTUAL_CAPTURE ? state.pinnedCapture : HISTORY.captures[HISTORY.captures.length - 1]);
  if (!faCaptureModels(capture).includes(model)) return;
  faSetField('f2', { kind: 'forecast', capture, model });
}
// 3D paths while the analysis is open (descent3d.js renderDescent3D()), all
// from the shared start: field 2 and every other selected model of its
// capture (so another can be clicked; drawn faint), and field 1 when it's a
// sim. Each carries faRole 'f1' | 'f2' | 'other'. Cached with the views.
function faPaths3D() {
  const fa = FLIGHT_ANALYSIS;
  if (!fa || !faViews()) return [];
  const key = [...state.selectedModels].sort().join(',');
  if (fa.cache.paths3d && fa.cache.paths3dKey === key) return fa.cache.paths3d;
  const ctx = fa.cache.ctx, elev = DATA.descent_params.site_elev_ft, lat = SITE_GEOMETRY.site_lat;
  const mk = (f, role) => {
    const prof = faProfile(f, ctx);
    return prof ? { model: f.kind === 'actual' ? 'actual' : f.model, faRole: role,
                    path: simulateDriftPath(prof, ctx.startFt, ctx.phases, elev, MC_STEP_FT, ctx.velFor(prof), lat) } : null;
  };
  const out = [];
  if (fa.f2.kind === 'forecast') {
    faCaptureModels(fa.f2.capture).forEach(m => {
      if (m !== fa.f2.model && !state.selectedModels.has(m)) return;
      out.push(mk({ kind: 'forecast', capture: fa.f2.capture, model: m }, m === fa.f2.model ? 'f2' : 'other'));
    });
  } else out.push(mk(fa.f2, 'f2'));
  if (fa.f1.kind !== 'real') out.push(mk(fa.f1, 'f1'));
  fa.cache.paths3d = out.filter(Boolean);
  fa.cache.paths3dKey = key;
  return fa.cache.paths3d;
}
// Where the 3D paths start, in the CURRENT-pad frame descent3d's toScreen()
// takes (ctx.origin is from the configured pad).
function faShift3D() {
  const o = FLIGHT_ANALYSIS.cache.ctx.origin;
  return { x: o.x - padOffsetFt.x, y: o.y - padOffsetFt.y };
}

// Called from app.js render(): a Forecast age row picked while the analysis
// is open becomes field 2's capture (same model when it has one), and a
// History-panel analysis follows the altitude/rate/time controls (its cache
// signature changes, so the panels rebuild).
function faOnRender() {
  const fa = FLIGHT_ANALYSIS;
  if (!fa || !HISTORY) return;
  const pin = state.pinnedCapture;
  if (pin !== null) {
    const cur = fa.f2.kind === 'actual' ? ACTUAL_CAPTURE : fa.f2.capture;
    if (pin !== cur) {
      let f2 = null;
      if (pin === ACTUAL_CAPTURE) f2 = hasActualCapture() ? { kind: 'actual' } : null;
      else {
        const models = faCaptureModels(pin);
        const model = fa.f2.kind === 'forecast' && models.includes(fa.f2.model) ? fa.f2.model : models.find(m => state.selectedModels.has(m)) || models[0];
        f2 = model ? { kind: 'forecast', capture: pin, model } : null;
      }
      if (f2 && !faSameField(f2, fa.f1)) { fa.f2 = f2; fa.hoverBand = null; fa.pinBand = null; fa.cache = null; }
      else { faPinLegendToF2(); return; }
    }
  }
  // The accuracy table's reference follows field 1 (T+1 or the real flight;
  // a forecast as field 1 leaves it where it was).
  if (fa.f1.kind === 'real') accuracyRef = 'real';
  else if (fa.f1.kind === 'actual') accuracyRef = 'actual';
  const before = fa.cache && fa.cache.sig;
  faViews();
  if (!fa.cache || fa.cache.sig !== before || !document.getElementById('fa-fields')) faRenderPanels();
}

// Drops analysis mode without touching the pin (callers are about to unpin
// or replace REAL_FLIGHTS themselves): pad drag/reset, target change.
// Map button that hides/shows the delta arrows (track and sim path stay).
// Only shown while an analysis is open.
function faSyncDeltaToggle() {
  const btn = document.getElementById('descent3d-delta-toggle');
  if (!btn) return;
  btn.style.display = FLIGHT_ANALYSIS ? '' : 'none';
  if (FLIGHT_ANALYSIS) btn.querySelector('button').classList.toggle('active', FLIGHT_ANALYSIS.showDeltas);
}
function faToggleDeltas() {
  if (!FLIGHT_ANALYSIS) return;
  FLIGHT_ANALYSIS.showDeltas = !FLIGHT_ANALYSIS.showDeltas;
  if (!FLIGHT_ANALYSIS.showDeltas) FLIGHT_ANALYSIS.hoverBand = null;
  faSyncDeltaToggle();
  if (typeof renderDescent3D === 'function') renderDescent3D();
  if (typeof syncUrl === 'function') syncUrl();
}

function faAbandon() {
  if (!FLIGHT_ANALYSIS) return;
  FLIGHT_ANALYSIS = null;
  faSyncDeltaToggle();
  document.body.classList.remove('fa-active');
  const el = document.getElementById('flight-analysis');
  if (el) { el.innerHTML = ''; el.style.display = 'none'; }
}

function faClose() {
  if (!FLIGHT_ANALYSIS) return;
  FLIGHT_ANALYSIS = null;
  faSyncDeltaToggle();
  document.body.classList.remove('fa-active');
  const el = document.getElementById('flight-analysis');
  el.innerHTML = '';
  el.style.display = 'none';
  // The document-level click-away listener (app.js) is what unpins a real
  // flight and restores the pad; it ignores clicks while analysis is open,
  // so run it now that it's closed.
  document.body.click();
  render();
}

function faSetHoverBand(i) {
  if (!FLIGHT_ANALYSIS || FLIGHT_ANALYSIS.hoverBand === i) return;
  FLIGHT_ANALYSIS.hoverBand = i;
  faRefreshHighlight();
  if (typeof renderDescent3D === 'function') renderDescent3D();
}

function faFmt(v, d = 0) { return (v >= 0 ? '+' : '−') + Math.abs(v).toFixed(d); }
// Field 1's drift, worded for what it is: only GPS goes anywhere; a sim
// (T+1 included, a best guess from analysed data) is simmed drift.
function faDriftOf(ft) {
  const f1 = FLIGHT_ANALYSIS.f1, n = ft === undefined ? '' : `${ft.toLocaleString()} ft `;
  return f1.kind === 'real' ? `the flight's ${n}GPS drift` : `${faFieldLabel(f1)}'s ${n}simmed drift`;
}
function faDir(dx, dy) {
  // Compass bearing the error points TOWARD (real relative to sim), N/E/S/W letters.
  const deg = (Math.atan2(dx, dy) * 180 / Math.PI + 360) % 360;
  const names = ['N', 'NE', 'E', 'SE', 'S', 'SW', 'W', 'NW'];
  return names[Math.round(deg / 45) % 8];
}

// Field pickers: field 2 = forecast age + model; field 1 = Flight / T+1 /
// forecast age + model. Options list only what this date has.
function faFieldsHTML() {
  const fa = FLIGHT_ANALYSIS;
  const caps = [...HISTORY.captures].sort();
  // In time order, as the Forecast age legend: T-7 .. T-0, then T+1, then
  // the real flight (2026-12-05, user: T+1 was at the top).
  const ageOpts = (sel, withReal) => [
    ...caps.map(c => `<option value="${c}"${sel === c ? ' selected' : ''}>${leadDaysLabel(c, HISTORY.target_date)} (${c})</option>`),
    hasActualCapture() ? `<option value="actual"${sel === 'actual' ? ' selected' : ''}>T+1 (HRRR analysis)</option>` : '',
    withReal && fa.data ? `<option value="real"${sel === 'real' ? ' selected' : ''}>Real flight</option>` : '',
  ].join('');
  const modelSel = (id, f) => f.kind !== 'forecast' ? '' :
    `<select id="${id}" class="fa-field-model" aria-label="Model">${faCaptureModels(f.capture).map(m => `<option value="${m}"${m === f.model ? ' selected' : ''}>${MODEL_LABELS[m] || m}</option>`).join('')}</select>`;
  const sel = f => f.kind === 'forecast' ? f.capture : f.kind;
  return `<div class="fa-fields" id="fa-fields">
      <span class="fa-field"><span class="fa-field-swatch" style="${seriesSwatchStyle(faFieldColor(fa.f2))}"></span>
        <select id="fa-f2-age" aria-label="Forecast being judged">${ageOpts(sel(fa.f2), false)}</select>${modelSel('fa-f2-model', fa.f2)}</span>
      <span class="fa-field-l">compared to</span>
      <span class="fa-field"><span class="fa-field-swatch" style="${seriesSwatchStyle(faFieldColor(fa.f1))}"></span>
        <select id="fa-f1-age" aria-label="Compared to">${ageOpts(sel(fa.f1), true)}</select>${modelSel('fa-f1-model', fa.f1)}</span>
      <button type="button" class="fa-swap" id="fa-swap" title="${fa.f1.kind === 'real' ? 'The real flight is always compared against, not judged' : 'Swap the two'}"${fa.f1.kind === 'real' ? ' disabled' : ''}>&#8644;</button>
    </div>`;
}
// A picked age (or Real/T+1) becomes a field, keeping the model when the
// capture has it.
function faFieldFromAge(age, prev) {
  if (age === 'real' || age === 'actual') return { kind: age };
  const models = faCaptureModels(age);
  const model = prev && prev.kind === 'forecast' && models.includes(prev.model) ? prev.model
    : (FLIGHT_ANALYSIS.f2.kind === 'forecast' && models.includes(FLIGHT_ANALYSIS.f2.model) ? FLIGHT_ANALYSIS.f2.model : models[0]);
  return model ? { kind: 'forecast', capture: age, model } : null;
}

function faRenderPanels() {
  const fa = FLIGHT_ANALYSIS;
  const el = document.getElementById('flight-analysis');
  if (!fa) { el.style.display = 'none'; return; }
  const d = fa.data;
  const V = faVariant();
  const flight = faFlight();
  const real = faHasReal();
  const openState = {};
  el.querySelectorAll('details.fa-panel').forEach(dt => { openState[dt.dataset.panel] = dt.open; });
  const isOpen = (key, dflt) => (key in openState ? openState[key] : dflt) ? ' open' : '';
  el.style.display = 'block';
  const head = `
    <div class="fa-head">
      <div>
        <div class="fa-title">Model analysis</div>
        ${faFieldsHTML()}
      </div>
      <div class="fa-head-actions">
        ${flight && faKmlPath(flight) ? `<a class="fa-kml" href="${faKmlPath(flight)}" download title="Standard flight KML: GPS track, events and the T+1 sim path. Opens in Google Earth.">Download KML</a>` : ''}
        <button type="button" class="fa-close" id="fa-close">Close analysis</button>
      </div>
    </div>`;
  if (!V) {
    el.innerHTML = head + '<p class="fa-note">No wind profile for one of these at this time. Pick another forecast age or model.</p>';
    faBindHead(el);
    return;
  }
  const bands = V.bands;
  const m = 'cmp';
  const ctx = fa.cache.ctx;
  const n1 = faFieldLabel(fa.f1), n2 = faFieldLabel(fa.f2);
  const c1 = faFieldColor(fa.f1), c2 = faFieldColor(fa.f2);
  const gapBands = bands.filter(b => b.gap).length;
  const worst = [...bands].sort((a, b) => Math.hypot(...b.models[m].delta) - Math.hypot(...a.models[m].delta)).slice(0, 3);
  const tot = V.totals[m];
  const clock = mins => `${String(Math.floor(mins / 60)).padStart(2, '0')}:${String(Math.floor(mins % 60)).padStart(2, '0')}`;
  const startTxt = flight
    ? `Launch ${flight.launch.time_local.split('.')[0]} &middot; every sim starts at the flight's ${ctx.from === 'sim start' ? 'sim start (end of the coast)' : 'apogee'}, ${Math.round(ctx.startFt).toLocaleString()} ft, at its measured rates; wind at ${clock(ctx.timeMinutes)}`
    : `Both sims start at ${Math.round(ctx.startFt).toLocaleString()} ft with the current rates and deploy; wind at ${clock(ctx.timeMinutes)}`;
  // Landing: field 1 told against field 2 (what happened, against the
  // prediction), both from the shared start.
  const ref = real ? flight.landing.offset_from_pad_ft : fa.cache.landing1;
  const lc = ref && fa.cache.landing2 ? landingCompare(ref, fa.cache.landing2, ctx.origin, ctx.from) : null;
  const landingStat = lc && lc.sim
    ? `<div class="fa-stat"><div class="fa-stat-v">${landingSplitText(lc, true)}</div><div class="fa-stat-l">${n1}'s landing against ${n2}'s, from the ${ctx.from}<br>${Math.round(lc.pos).toLocaleString()} ft apart${landingMostlyDirection(lc) ? ', mostly the direction change' : ''}</div></div>` : '';
  el.innerHTML = head + `
    <div class="fa-sub">${startTxt}</div>
    ${real ? `<div class="fa-variants" role="group" aria-label="GPS track version">
      <span class="fa-variants-l">Track</span>
      ${Object.values(d.variants).map(v => `<button type="button" class="fa-variant${v.key === fa.variant ? ' active' : ''}" data-variant="${v.key}" aria-pressed="${v.key === fa.variant}" title="${v.description}">${v.label}</button>`).join('')}
      <span class="fa-variant-desc">${V.description}${V.key !== 'raw' && !V.phases.some(p => p.applied) ? ' <b>Not applied on this flight: no phase had a significant oscillation, so this is the raw track.</b>' : ''}</span>
    </div>` : ''}

    <details class="fa-panel" data-panel="summary"${isOpen('summary', true)}>
      <summary>Summary</summary>
      <div class="fa-body fa-summary">
        <div class="fa-stats">
          ${real ? `<div class="fa-stat"><div class="fa-stat-v">${d.track.length}</div><div class="fa-stat-l">GPS fixes, ${d.descent_start_local}&ndash;${d.landed_local}</div></div>` : ''}
          <div class="fa-stat"><div class="fa-stat-v">${bands.length}</div><div class="fa-stat-l">${MC_BAND_FT} ft bands${gapBands ? `, ${gapBands} across GPS gaps` : ''}</div></div>
          <div class="fa-stat"><div class="fa-stat-v">${faAccPctOfDistance().slice(-1)[0].toFixed(1)}%</div><div class="fa-stat-l">accumulated &Delta; at landing, of ${faDriftOf(Math.round(bands.reduce((t, b) => t + Math.hypot(...b.real), 0)))}</div></div>
          <div class="fa-stat"><div class="fa-stat-v">${tot.ft.toFixed(0)} ft</div><div class="fa-stat-l">${real ? 'net of per-band deltas (vector sum; they partly cancel)' : 'net of per-band deltas (= the gap between the two landings)'}</div></div>
          ${landingStat}
        </div>
        <p class="fa-note">&Delta; is ${n1} minus ${n2}. ${real
          ? `Each band restarts ${n2}'s sim from the flight's GPS position, so a band's &Delta; is a difference that started there. Band &Delta;s don't add up to the landing &Delta;. Altitude: ${d.altitude_source}.`
          : `Both sims run from the same start at the same rates, so each band's &Delta; is only the two winds' difference across it, and the band &Delta;s add up to the landing gap.`} ${specButtonHTML('fa-bands')}</p>
        <div class="fa-worst"><span class="fa-worst-l">Largest deltas</span>${worst.map(b =>
          `<button type="button" class="fa-chip" data-band="${bands.indexOf(b)}"><span class="fa-swatch" style="background:${faErrColor(b.models[m].err_mph)}"></span>${b.top.toLocaleString()}&ndash;${b.bottom.toLocaleString()} ft &middot; ${Math.hypot(...b.models[m].delta).toFixed(0)} ft toward ${faDir(...b.models[m].delta)}</button>`).join('')}</div>
      </div>
    </details>

    ${real ? `<details class="fa-panel" data-panel="smoothing"${isOpen('smoothing', true)}>
      <summary>Track smoothing</summary>
      <div class="fa-body">${faSmoothingHTML()}</div>
    </details>` : ''}

    <details class="fa-panel" data-panel="altitude"${isOpen('altitude', true)}>
      <summary>By altitude</summary>
      <div class="fa-body">
        <div class="fa-legend">
          <span><svg width="26" height="10">${faLegendLine(c1, '')}</svg>${n1}${real ? ' (GPS)' : ''}</span>
          <span><svg width="26" height="10">${faLegendLine(c2, '5 3')}</svg>${n2}</span>
          <span class="fa-legend-ramp" title="Vector delta per band time: speed and direction errors combined">&Delta; ft per band time, mph${faRamp().map((c, k) => `<span class="fa-swatch" style="background:${c}"></span>${FA_ERR_LABELS[k]}`).join('')}</span>
          ${gapBands ? '<span><span class="fa-swatch fa-swatch-gap"></span>GPS gap (average across it)</span>' : ''}
          ${real && V.key !== 'raw' && V.phases.some(p => p.applied) ? '<span><svg width="26" height="10"><line x1="1" y1="5" x2="25" y2="5" stroke="currentColor" stroke-width="1.5" stroke-dasharray="1 3" opacity="0.6"/></svg>Flight, raw track (for comparison)</span>' : ''}
        </div>
        <div class="fa-charts" id="fa-charts"></div>
        <div class="fa-tooltip" id="fa-tooltip"></div>
      </div>
    </details>

    <details class="fa-panel" data-panel="table"${isOpen('table', false)}>
      <summary>Band table</summary>
      <div class="fa-body">
        <div class="fa-table-actions"><button type="button" class="fa-csv" id="fa-csv">Download CSV</button><span class="fa-hint">${real ? 'Click a band to list its GPS fixes. ' : ''}Drift = speed and bearing (toward); &Delta; = ${n1} minus ${n2}. Speed &Delta; and direction &Delta; are the two parts of it; &Delta; ft is the distance they combine into. Hover a band on the map or charts for its airgram. East/north components are in the tooltip and CSV.</span></div>
        <div class="fa-table-wrap"><table class="fa-table" id="fa-table"></table></div>
      </div>
    </details>`;
  faBindHead(el);
  el.querySelectorAll('.fa-variant, .fa-vrow').forEach(b => b.addEventListener('click', evt => {
    evt.stopPropagation();
    faSetVariant(b.dataset.variant);
  }));
  el.querySelectorAll('.fa-chip').forEach(c => c.addEventListener('click', evt => {
    evt.stopPropagation();
    faPinBand(Number(c.dataset.band));
  }));
  document.getElementById('fa-csv').addEventListener('click', evt => { evt.stopPropagation(); faDownloadCsv(); });
  const tablePanel = el.querySelector('details[data-panel="table"]');
  tablePanel.addEventListener('toggle', () => { if (tablePanel.open) faScrollTableToPin(); });
  faRenderTable();
  faRenderCharts();
}
function faBindHead(el) {
  const fa = FLIGHT_ANALYSIS;
  document.getElementById('fa-close').addEventListener('click', evt => { evt.stopPropagation(); faClose(); });
  document.getElementById('fa-swap').addEventListener('click', evt => { evt.stopPropagation(); faSwap(); });
  const on = (id, fn) => { const x = document.getElementById(id); if (x) x.addEventListener('change', evt => { evt.stopPropagation(); fn(x.value); }); };
  on('fa-f2-age', v => faSetField('f2', faFieldFromAge(v, fa.f2)));
  on('fa-f1-age', v => faSetField('f1', faFieldFromAge(v, fa.f1)));
  on('fa-f2-model', v => faSetField('f2', { kind: 'forecast', capture: fa.f2.capture, model: v }));
  on('fa-f1-model', v => faSetField('f1', { kind: 'forecast', capture: fa.f1.capture, model: v }));
  el.addEventListener('click', evt => evt.stopPropagation());
}


// One band's numbers, the same rows as the band table, for the chart and
// Band tooltips (3D and charts), delta = field 1 minus field 2. Order (user,
// 2026-12-05): the two drifts, their speed / direction / vector deltas, then
// the E/N components and their delta, so related numbers sit together.
function faBandDetailHTML(i) {
  const fa = FLIGHT_ANALYSIS, V = faVariant(), b = V.bands[i], mm = b.models.cmp;
  const n1 = faFieldLabel(fa.f1), n2 = faFieldLabel(fa.f2);
  const pr = (label, v) => `<tr><th>${label}</th><td>${v}</td></tr>`;
  const edge = faHasReal() && b.coverage !== undefined && b.coverage < 0.999 && V.key !== 'raw' && V.phases.some(p => p.applied)
    ? `<div class="fa-tt-note">near a phase edge or gap: smoothing window ${Math.round(b.coverage * 100)}% of full</div>` : '';
  const accPct = faAccPctOfDistance()[i];
  const sdd = faSpeedDirDelta(b.real, mm.sim, b.seconds);
  return `<div class="fa-tt-head"><b>${b.top.toLocaleString()}&ndash;${b.bottom.toLocaleString()} ft</b> &middot; ${b.seconds.toFixed(1)} s${faHasReal() ? ` &middot; ${b.fixes} fixes` : ''}${b.gap ? ' &middot; <i>GPS gap: average across it</i>' : ''}</div>
    <div class="fa-tt-body">${faAirgramSVG(b.real, mm.sim, b.seconds, faAirgramMaxMph(), 110)}<div class="fa-tt-note">rings every 10 mph &middot; feathers 5 / 10 / 50 mph</div>
    <table class="fa-tt-table">
      ${pr('<span class="fa-key" style="' + seriesSwatchStyle(faFieldColor(fa.f1)) + '"></span>' + n1 + ' drift', faDriftText(b.real, b.seconds))}
      ${pr('<span class="fa-key" style="' + seriesSwatchStyle(faFieldColor(fa.f2)) + '"></span>' + n2 + ' drift', faDriftText(mm.sim, b.seconds))}
      ${pr('Speed &Delta;', `<b>${faSpeedDeltaText(sdd.speed)}</b>`)}
      ${pr('Direction &Delta;', `<b>${faDirDeltaText(sdd.dir)}</b>`)}
      ${pr('Vector &Delta;', `${mm.err_mph.toFixed(1)} mph <span class="fa-muted">(speed + direction)</span>`)}
      ${pr(n1 + ' E / N', `${faFmt(b.real[0])} / ${faFmt(b.real[1])} ft`)}
      ${pr(n2 + ' E / N', `${faFmt(mm.sim[0])} / ${faFmt(mm.sim[1])} ft`)}
      ${pr('&Delta; E / N', `<b>${faFmt(mm.delta[0])} / ${faFmt(mm.delta[1])} ft</b> <span class="fa-muted">(${n1} &minus; ${n2})</span>`)}
      ${pr('&Delta; ft', `<b>${Math.hypot(...mm.delta).toFixed(0)}</b>: ${n1} ${faHasReal() ? 'went' : 'is'} ${faDir(...mm.delta)} of ${n2}`)}
      ${pr('Accum. &Delta;', `${Math.hypot(...mm.acc).toFixed(0)} ft &middot; ${accPct.toFixed(1)}% of ${faDriftOf()} so far`)}
    </table></div>${edge}`;
}

// Drift across a span as (mph, bearing it travelled toward, degrees).
function faDrift(v, seconds) {
  const sec = seconds || 1e-9;
  return [Math.hypot(v[0], v[1]) / sec * FA_MPH_PER_FTPS, (Math.atan2(v[0], v[1]) * 180 / Math.PI + 360) % 360];
}
function faDriftText(v, seconds) {
  const [mph, deg] = faDrift(v, seconds);
  return `${mph.toFixed(1)} mph &middot; ${Math.round(deg).toString().padStart(3, '0')}&deg;`;
}
// Speed and direction parts of the delta, separately. The vector delta
// (Δ ft, and Δ ft ÷ band time) mixes both: equal speeds 45° apart still give
// a large vector error. Speed Δ = real − sim mph (signed). Direction Δ = how
// far real is turned from sim, + clockwise (veered). Direction is reported
// only when both drifts are at least 6 kt (6.9 mph), the US METAR limit
// below which wind direction may be reported as variable; under it a few
// mph of noise swings the bearing arbitrarily.
const FA_VARIABLE_MPH = 6 * 1.15078;
function faSpeedDirDelta(real, sim, seconds) {
  const [rm, rd] = faDrift(real, seconds), [sm, sd] = faDrift(sim, seconds);
  const light = rm < FA_VARIABLE_MPH || sm < FA_VARIABLE_MPH;
  return { speed: rm - sm, dir: light ? null : ((rd - sd + 540) % 360) - 180 };
}
function faDirDeltaText(dir) {
  if (dir === null) return '<span class="fa-muted" title="Flight or sim drift under 6 kt (6.9 mph): direction treated as variable, as in METAR">light</span>';
  const a = Math.round(Math.abs(dir));
  return a === 0 ? '0&deg;' : `${a}&deg; ${dir > 0 ? 'cw' : 'ccw'}`;
}
function faSpeedDeltaText(v) { return `${faFmt(v, 1)} mph`; }

// Largest drift speed (real or sim, any variant): the airgram radius scale,
// shared by every row so lengths compare down the table.
function faAirgramMaxMph() {
  const c = FLIGHT_ANALYSIS.cache;
  if (c._airgramMax) return c._airgramMax;
  let mx = 1;
  faAllViews().forEach(v => v.bands.forEach(b => {
    mx = Math.max(mx, faDrift(b.real, b.seconds)[0], faDrift(b.models.cmp.sim, b.seconds)[0]);
  }));
  return (c._airgramMax = mx);
}
function faAirgramRingMph(maxMph) {
  return [10, 20, 30, 40, 50].filter(r => r <= maxMph).pop() || 10;
}

// Airgram for one span: real drift (pink) and sim drift (gold) as arrows
// from a common centre, each pointing the way it drifted, length to scale
// (radius = mph, faint ring at a round speed), plus wind-barb feathers on
// each shaft for the speed rounded to the nearest 5 mph (short 5, long 10,
// flag 50), since flyers read those at a glance. Feathers sit just behind
// the arrowhead, on the side facing away from the other arrow, so the two
// never cross: at 45 and 80 deg the 45 deg arrow feathers toward 0 and the
// 80 deg arrow toward 90. maxMph sets the radius scale (shared per table).
function faAirgramSVG(real, sim, seconds, maxMph, size = 76) {
  const c = size / 2, R = size * 0.46;
  const ring = faAirgramRingMph(maxMph);
  const [rm, rd] = faDrift(real, seconds), [sm, sd] = faDrift(sim, seconds);
  const diff = ((sd - rd + 540) % 360) - 180;         // + : sim is clockwise of real
  const simCol = faFieldColor(FLIGHT_ANALYSIS.f2), realCol = faFieldColor(FLIGHT_ANALYSIS.f1);
  function arrow(mph, deg, col, side) {               // side +1: feathers on the clockwise side
    const L = Math.min(R, mph / maxMph * R);
    const th = deg * Math.PI / 180, ux = Math.sin(th), uy = -Math.cos(th);
    const px = -uy * side, py = ux * side;
    const hx = c + ux * L, hy = c + uy * L;
    let o = `<line x1="${c}" y1="${c}" x2="${hx.toFixed(1)}" y2="${hy.toFixed(1)}" stroke="${col}" stroke-width="2" stroke-linecap="round"/>`;
    const ah = Math.min(6, Math.max(3, L * 0.35));
    if (L > 2) o += `<path d="M${hx.toFixed(1)},${hy.toFixed(1)} L${(hx - ux * ah + -uy * ah * 0.5).toFixed(1)},${(hy - uy * ah + ux * ah * 0.5).toFixed(1)} L${(hx - ux * ah - -uy * ah * 0.5).toFixed(1)},${(hy - uy * ah - ux * ah * 0.5).toFixed(1)} Z" fill="${col}"/>`;
    let r = Math.round(mph / 5) * 5;
    const flags = Math.floor(r / 50); r -= flags * 50;
    const longs = Math.floor(r / 10); r -= longs * 10;
    const shorts = r >= 5 ? 1 : 0;
    const n = flags * 2 + longs + shorts;
    // Feathers step inward from just behind the arrowhead and must fit on
    // the shaft (never past the centre); their length follows the shaft so
    // they don't swamp a short arrow. A shaft too short to carry them goes
    // without: its length already shows the speed.
    const start = L - ah - 1;
    if (!n || start < 6) return o;
    const step = Math.min(3.5, (start - 1.5) / n);
    if (step < 1.8) return o;
    const longL = Math.min(size * 0.14, Math.max(4, L * 0.4)), slant = 0.45;
    const at = j => [c + ux * (start - step * j), c + uy * (start - step * j)];
    let k = 0;
    for (let f = 0; f < flags; f++, k += 2) {
      const [x0, y0] = at(k), [x1, y1] = at(k + 1.6);
      o += `<path d="M${x0.toFixed(1)},${y0.toFixed(1)} L${(x0 + (px - ux * slant) * longL).toFixed(1)},${(y0 + (py - uy * slant) * longL).toFixed(1)} L${x1.toFixed(1)},${y1.toFixed(1)} Z" fill="${col}"/>`;
    }
    const feather = (j, len) => {
      const [x0, y0] = at(j);
      return `<line x1="${x0.toFixed(1)}" y1="${y0.toFixed(1)}" x2="${(x0 + (px - ux * slant) * len).toFixed(1)}" y2="${(y0 + (py - uy * slant) * len).toFixed(1)}" stroke="${col}" stroke-width="1.6" stroke-linecap="round"/>`;
    };
    for (let f = 0; f < longs; f++, k++) o += feather(k, longL);
    if (shorts) o += feather(k, longL * 0.55);
    return o;
  }
  const realSide = diff > 0 ? -1 : 1;                  // real feathers away from sim
  const label = `${faFieldLabel(FLIGHT_ANALYSIS.f1)} ${rm.toFixed(1)} mph toward ${Math.round(rd)} deg, ${faFieldLabel(FLIGHT_ANALYSIS.f2)} ${sm.toFixed(1)} mph toward ${Math.round(sd)} deg`;
  return `<svg class="fa-airgram" width="${size}" height="${size}" viewBox="0 0 ${size} ${size}" role="img" aria-label="${label}"><title>${label}</title>` +
    [10, 20, 30, 40, 50].filter(r => r <= maxMph).map(r =>
      `<circle cx="${c}" cy="${c}" r="${(r / maxMph * R).toFixed(1)}" fill="none" stroke="currentColor" stroke-width="0.7" stroke-dasharray="${r === ring ? 'none' : '2 2'}" opacity="${r === ring ? 0.3 : 0.22}"/>`).join('') +
    `<g${faOutlineAttr(simCol)}>${arrow(sm, sd, simCol, -realSide)}</g><g${faOutlineAttr(realCol)}>${arrow(rm, rd, realCol, realSide)}</g>` +
    `<circle cx="${c}" cy="${c}" r="1.6" fill="currentColor" opacity="0.6"/></svg>`;
}

// Accumulated delta as a share of the distance travelled so far (the sum of
// each band's real drift length, top down): unlike straight-line distance
// from the start it only grows, so the % stays stable when the track doubles
// back. Returns one fraction per band of the selected variant.
function faAccPctOfDistance() {
  let travelled = 0;
  return faVariant().bands.map(b => {
    travelled += Math.hypot(...b.real);
    return travelled > 0 ? Math.hypot(...b.models.cmp.acc) / travelled * 100 : 0;
  });
}

// --- pinned band: a click (3D arrow, chart, table row, largest-delta chip)
// holds the highlight in every view until the same band is clicked again,
// so it can be found after scrolling between the map and the panels.
// Hover still highlights on top of it.
function faPinBand(i, { toggle = true } = {}) {
  if (!FLIGHT_ANALYSIS) return;
  FLIGHT_ANALYSIS.pinBand = (toggle && FLIGHT_ANALYSIS.pinBand === i) ? null : i;
  faRefreshHighlight();
  faScrollTableToPin();
  if (typeof renderDescent3D === 'function') renderDescent3D();
  if (typeof syncUrl === 'function') syncUrl();
}
function faRefreshHighlight() {
  if (!FLIGHT_ANALYSIS) return;
  const { hoverBand, pinBand } = FLIGHT_ANALYSIS;
  document.querySelectorAll('#flight-analysis tr.fa-band').forEach(tr => {
    const i = Number(tr.dataset.band);
    tr.classList.toggle('fa-hover', i === hoverBand);
    tr.classList.toggle('fa-pin', i === pinBand);
  });
  faDrawCrosshair();
}
// Scrolls the band table's own scroll box (never the page) to the pinned row.
function faScrollTableToPin() {
  const i = FLIGHT_ANALYSIS && FLIGHT_ANALYSIS.pinBand;
  if (i === null || i === undefined) return;
  const wrap = document.querySelector('#flight-analysis details[data-panel="table"] .fa-table-wrap');
  const row = wrap && wrap.querySelector(`tr.fa-band[data-band="${i}"]`);
  if (!row || !wrap.offsetParent) return;
  const head = wrap.querySelector('thead');
  wrap.scrollTop = row.offsetTop - (head ? head.offsetHeight : 0) - wrap.clientHeight / 3;
}

// --- smoothing panel: what was detected, what each variant did ------------
function faSmoothingHTML() {
  const d = FLIGHT_ANALYSIS.data, sm = d.smoothing, cur = FLIGHT_ANALYSIS.variant;
  const phaseLines = sm.phases.map(ph => {
    const det = ph.detection;
    const head = `<b>${ph.name[0].toUpperCase() + ph.name.slice(1)}</b> (${ph.top_ft.toLocaleString()}&ndash;${ph.bottom_ft.toLocaleString()} ft, ${det.n_fixes} fixes, ~${Math.round(ph.descent_rate_ftps)} ft/s)`;
    if (!det.period_s) return `<li>${head}: not tested, ${det.reason}. Stays raw in every variant.</li>`;
    const bins = det.period_bin_s ? ` (spectrum resolution: between ${det.period_bin_s[0]} and ${det.period_bin_s[1] ?? '&infin;'} s)` : '';
    const size = det.oscillation_rms_ft !== undefined ? `, ${det.oscillation_rms_ft} ft RMS (GPS noise ${det.gps_jitter_ft} ft)` : '';
    return `<li>${head}: ${det.motion} at <b>${det.period_s} s</b>${bins}, ${det.peak_ratio}&times; the local background, p ${faPFmt(det.p_value)}${size}. ` +
      (det.significant ? `Smoothed with that period.` : `${det.reason}; stays raw.`) + `</li>`;
  }).join('');
  const applied = v => v.phases.filter(p => p.applied);
  const fmtPh = (v, f) => applied(v).length ? applied(v).map(f).join('<br>') : '&mdash;';
  const rows = Object.values(d.variants).map(v => {
    const st = v.stats;
    return `<tr class="fa-vrow${v.key === cur ? ' active' : ''}" data-variant="${v.key}">
      <td>${v.label}</td>
      <td>${fmtPh(v, p => `${p.window_s} s &asymp; ${p.window_ft.toLocaleString()} ft`)}</td>
      <td>${fmtPh(v, p => `${p.removed_rms_ft} ft`)}</td>
      <td>${fmtPh(v, p => `${p.oscillation_power_left_pct}%`)}</td>
      <td>${fmtPh(v, p => `${p.power_left_6_100_pct}%`)}</td>
      <td>${st.band_delta_lag1_corr >= 0 ? '+' : '\u2212'}${Math.abs(st.band_delta_lag1_corr).toFixed(2)}</td>
      <td>${Math.round(st.sum_band_delta_ft).toLocaleString()} ft</td>
      <td>${st.worst_band_mph.toFixed(1)}</td>
      <td>${st.drift_change_ft.toFixed(1)} ft</td></tr>`;
  }).join('');
  return `
    <p class="fa-note">Swing under the canopy is smoothed out only in phases where it's clearly there. Altitudes are never smoothed. GPS noise: &le; ${sm.gps_jitter_ft ?? '?'} ft per fix. ${specButtonHTML('fa-smoothing')}</p>
    <ul class="fa-phases">${phaseLines}</ul>
    <div class="fa-table-wrap"><table class="fa-table fa-vtable">
      <thead><tr><th>Track</th><th>Window</th><th>RMS moved</th><th title="Power of the wind-relative velocity within 0.75-1.5x the detected period, smoothed vs raw">Left near period</th><th title="Same, across the whole 6-100 s range: a broad swing isn't all near the detected period">Left, 6&ndash;100 s</th><th title="Correlation between consecutive band delta vectors. Negative: deltas alternate direction band to band (a swing sampled at changing phase). Positive: deltas persist across bands (layered wind error).">Band-to-band delta corr.</th><th>Sum of band deltas</th><th>Worst band, mph</th><th title="Change in total drift between each segment's first and last fix (should be 0: smoothing keeps the end points)">Drift change</th></tr></thead>
      <tbody>${rows}</tbody></table></div>
    <p class="fa-hint">Click a row or a Track button to switch every view. Hover a column heading for what it means. The delta columns here are against T+1, as the pipeline built them, whatever is picked above.</p>`;
}

// --- charts: four panels sharing one altitude axis ------------------------
let faChartGeom = null;

function faRenderCharts() {
  const host = document.getElementById('fa-charts');
  if (!host || !FLIGHT_ANALYSIS) return;
  const fa = FLIGHT_ANALYSIS;
  const V = faVariant();
  if (!V) return;
  const bands = V.bands;
  // The raw track's line under a smoothed one (real flight only).
  const views = faViews();
  const rawBands = faHasReal() && views.raw ? views.raw.bands : null;
  const showRaw = !!rawBands && V.key !== 'raw' && V.phases.some(p => p.applied) && rawBands.length === bands.length;
  const m = 'cmp';
  const flight = faFlight();
  const width = host.clientWidth || 800;
  const narrow = width < 680;
  const cols = narrow ? 2 : 4;
  const gap = 10;
  const pw = Math.floor((width - gap * (cols - 1)) / cols);
  const ph = narrow ? 300 : 360;
  const top = 38, bottom = 30, left = 44, right = 10;
  const zMax = bands[0].top, zMin = 0;
  const y = z => top + (zMax - z) / (zMax - zMin) * (ph - top - bottom);
  const ink = faCss('--text-secondary', '#555');
  const faint = faCss('--border', '#ddd');
  const sim = faFieldColor(fa.f2), refCol = faFieldColor(fa.f1);

  const toRows = bs => bs.map(b => {
    const s = b.seconds || 1e-9, mm = b.models[m];
    return {
      b, mid: (b.top + b.bottom) / 2,
      realE: b.real[0] / s * FA_MPH_PER_FTPS, realN: b.real[1] / s * FA_MPH_PER_FTPS,
      simE: mm.sim[0] / s * FA_MPH_PER_FTPS, simN: mm.sim[1] / s * FA_MPH_PER_FTPS,
      err: mm.err_mph, accE: mm.acc[0], accN: mm.acc[1], acc: Math.hypot(mm.acc[0], mm.acc[1]),
    };
  });
  const rows = toRows(bands);
  const rawRows = showRaw ? toRows(rawBands) : null;
  // Axis ranges from every variant together, so switching the Track buttons
  // never rescales a chart: the change you see is the data, not the axis.
  const allRows = faAllViews().flatMap(v => toRows(v.bands));
  const niceMax = v => { const p = Math.pow(10, Math.floor(Math.log10(v || 1))); return [1, 2, 2.5, 5, 10].map(k => k * p).find(k => k >= v) || 10 * p; };
  const velMax = niceMax(Math.max(...allRows.flatMap(r => [Math.abs(r.realE), Math.abs(r.simE), Math.abs(r.realN), Math.abs(r.simN)])));
  const errMax = niceMax(Math.max(...allRows.map(r => r.err)));
  const accMax = niceMax(Math.max(...allRows.flatMap(r => [r.acc, Math.abs(r.accE), Math.abs(r.accN)])));
  // Field 2's model levels as ticks on the altitude axis (T+1: the file's).
  const lv = fa.f2.kind === 'forecast' ? faProfile(fa.f2, fa.cache.ctx) : null;
  const levels = lv ? lv.map(r => r[0]) : ((fa.data && fa.data.model_levels_ft && fa.data.model_levels_ft.actual) || []);
  const mainFt = flight ? flight.main_deploy && flight.main_deploy.altitude_agl_ft
    : (state.deploy === 'dual' ? DATA.descent_params.main_deploy_altitude_ft : null);

  function frame(title, xmin, xmax, unit, showAlt) {
    const x = v => left + (v - xmin) / (xmax - xmin) * (pw - left - right);
    let s = `<svg class="fa-chart" width="${pw}" height="${ph}" viewBox="0 0 ${pw} ${ph}" role="img" aria-label="${title} by altitude">`;
    s += `<text x="${left}" y="14" class="fa-ct">${title}</text>`;
    // gap bands: faint background across the plot
    rows.forEach(r => { if (r.b.gap) s += `<rect x="${left}" y="${y(r.b.top)}" width="${pw - left - right}" height="${y(r.b.bottom) - y(r.b.top)}" class="fa-gapbg"/>`; });
    // altitude grid every 1,000 ft
    for (let z = 0; z <= zMax; z += 1000) {
      s += `<line x1="${left}" x2="${pw - right}" y1="${y(z)}" y2="${y(z)}" stroke="${faint}" stroke-width="1"/>`;
      if (showAlt || z % 2000 === 0) s += `<text x="${left - 6}" y="${y(z) + 3}" class="fa-ax" text-anchor="end">${z >= 1000 ? (z / 1000) + 'k' : z}</text>`;
    }
    // HRRR level ticks on the altitude axis
    levels.forEach(z => { if (z <= zMax) s += `<line x1="${left - 3}" x2="${left + 3}" y1="${y(z)}" y2="${y(z)}" stroke="${ink}" stroke-width="1.5"/>`; });
    // x axis ticks: min, 0, max
    [xmin, (xmin < 0 && xmax > 0) ? 0 : null, xmax].filter(v => v !== null).forEach(v => {
      s += `<text x="${x(v)}" y="${ph - bottom + 14}" class="fa-ax" text-anchor="middle">${v}</text>`;
    });
    s += `<text x="${(left + pw - right) / 2}" y="${ph - 4}" class="fa-ax" text-anchor="middle">${unit}</text>`;
    if (xmin < 0 && xmax > 0) s += `<line x1="${x(0)}" x2="${x(0)}" y1="${top}" y2="${ph - bottom}" stroke="${ink}" stroke-width="1" opacity="0.6"/>`;
    if (mainFt) s += `<line x1="${left}" x2="${pw - right}" y1="${y(mainFt)}" y2="${y(mainFt)}" stroke="${ink}" stroke-width="1" stroke-dasharray="2 3"/>` +
      `<text x="${pw - right}" y="${y(mainFt) - 3}" class="fa-ax" text-anchor="end">main</text>`;
    return { s, x };
  }
  const pts = (arr, x, key) => arr.map(r => `${x(r[key]).toFixed(1)},${y(r.mid).toFixed(1)}`).join(' ');
  function velPanel(title, realKey, simKey, showAlt) {
    const f = frame(title, -velMax, velMax, 'mph (+ = ' + (realKey === 'realE' ? 'east' : 'north') + ')', showAlt);
    // shaded delta between the two lines
    const poly = rows.map(r => `${f.x(r[realKey]).toFixed(1)},${y(r.mid).toFixed(1)}`).concat(
      [...rows].reverse().map(r => `${f.x(r[simKey]).toFixed(1)},${y(r.mid).toFixed(1)}`)).join(' ');
    let s = f.s + `<polygon points="${poly}" class="fa-missfill"/>`;
    if (rawRows) s += `<polyline points="${pts(rawRows, f.x, realKey)}" fill="none" stroke="${ink}" stroke-width="1.5" stroke-dasharray="1 3" opacity="0.6"/>`;
    s += `<polyline points="${pts(rows, f.x, simKey)}" fill="none" stroke="${sim}" stroke-width="2" stroke-dasharray="5 3"${faOutlineAttr(sim)}/>`;
    s += `<polyline points="${pts(rows, f.x, realKey)}" fill="none" stroke="${refCol}" stroke-width="2"${faOutlineAttr(refCol)}/>`;
    return s + '</svg>';
  }
  function errPanel() {
    const f = frame('&Delta; per band (vector)', 0, errMax, 'mph, speed + direction error', false);
    let s = f.s;
    rows.forEach(r => {
      const y0 = y(r.b.top) + 1, h = Math.max(1, y(r.b.bottom) - y(r.b.top) - 2);
      const w = Math.max(1, f.x(r.err) - f.x(0));
      s += `<rect x="${f.x(0)}" y="${y0}" width="${w}" height="${h}" rx="2" fill="${faErrColor(r.err)}"${r.b.gap ? ' class="fa-gapbar"' : ''}/>`;
    });
    // raw track's delta as a short tick per band, so the change is visible
    if (rawRows) rawRows.forEach(r => {
      const yy = (y(r.b.top) + y(r.b.bottom)) / 2;
      s += `<line x1="${f.x(r.err)}" x2="${f.x(r.err)}" y1="${yy - 4}" y2="${yy + 4}" stroke="${ink}" stroke-width="1.5" opacity="0.7"/>`;
    });
    return s + '</svg>';
  }
  function accPanel() {
    const f = frame('Accumulated delta', -accMax, accMax, 'ft', false);
    let s = f.s;
    s += `<polyline points="${pts(rows, f.x, 'accE')}" fill="none" stroke="${ink}" stroke-width="1.5"/>`;
    s += `<polyline points="${pts(rows, f.x, 'accN')}" fill="none" stroke="${ink}" stroke-width="1.5" stroke-dasharray="4 3"/>`;
    s += `<polyline points="${pts(rows, f.x, 'acc')}" fill="none" stroke="${ink}" stroke-width="2.5"/>`;
    // Key next to the title: the three lines end bunched near zero, so end
    // labels would collide with the axis.
    const kx = left, ky = 26;
    s += `<line x1="${kx}" x2="${kx + 14}" y1="${ky}" y2="${ky}" stroke="${ink}" stroke-width="2.5"/><text x="${kx + 17}" y="${ky + 3}" class="fa-dl">total</text>`;
    s += `<line x1="${kx + 48}" x2="${kx + 62}" y1="${ky}" y2="${ky}" stroke="${ink}" stroke-width="1.5"/><text x="${kx + 65}" y="${ky + 3}" class="fa-dl">E</text>`;
    s += `<line x1="${kx + 78}" x2="${kx + 92}" y1="${ky}" y2="${ky}" stroke="${ink}" stroke-width="1.5" stroke-dasharray="4 3"/><text x="${kx + 95}" y="${ky + 3}" class="fa-dl">N</text>`;
    return s + '</svg>';
  }
  host.style.gridTemplateColumns = `repeat(${cols}, ${pw}px)`;
  host.innerHTML = [velPanel('East velocity', 'realE', 'simE', true), velPanel('North velocity', 'realN', 'simN', false), errPanel(), accPanel()]
    .map(svg => `<div class="fa-chart-cell">${svg}<div class="fa-cross-pin"></div><div class="fa-cross"></div></div>`).join('');
  faChartGeom = { y, top, ph, bottom, zMax, rows };
  host.querySelectorAll('.fa-chart-cell').forEach(cell => {
    cell.addEventListener('mousemove', evt => faChartHover(evt, cell));
    cell.addEventListener('mouseleave', () => { faSetHoverBand(null); document.getElementById('fa-tooltip').style.display = 'none'; });
    cell.addEventListener('click', evt => {
      evt.stopPropagation();
      if (FLIGHT_ANALYSIS.hoverBand !== null) faPinBand(FLIGHT_ANALYSIS.hoverBand);
    });
  });
  faDrawCrosshair();
}

function faChartHover(evt, cell) {
  if (!faChartGeom) return;
  const rect = cell.getBoundingClientRect();
  const py = evt.clientY - rect.top;
  const { top, ph, bottom, zMax } = faChartGeom;
  if (py < top || py > ph - bottom) return;
  const z = zMax * (1 - (py - top) / (ph - top - bottom));
  const bands = faVariant().bands;
  const i = bands.findIndex(b => z <= b.top && z >= b.bottom);
  if (i < 0) return;
  faSetHoverBand(i);
  const tip = document.getElementById('fa-tooltip');
  tip.innerHTML = faBandDetailHTML(i);
  tip.style.display = 'block';
  // Placed from its measured size, inside the window: right of and below the
  // cursor, flipped left / above when it would run off. Hanging past the
  // page bottom (band table closed) grew the page, the scrollbar shifted the
  // layout and the box chased the cursor; the charts' bottom couldn't be
  // hovered (2026-12-05).
  const origin = (tip.offsetParent || document.body).getBoundingClientRect();
  const tw = tip.offsetWidth, th = tip.offsetHeight, pad = 8;
  let x = evt.clientX + 14, y = evt.clientY + 12;
  if (x + tw > window.innerWidth - pad) x = evt.clientX - 14 - tw;
  if (y + th > window.innerHeight - pad) y = evt.clientY - 12 - th;
  x = Math.max(pad, x); y = Math.max(pad, y);
  tip.style.left = (x - origin.left) + 'px';
  tip.style.top = (y - origin.top) + 'px';
}

function faDrawCrosshair() {
  if (!faChartGeom || !FLIGHT_ANALYSIS) return;
  const bands = faVariant().bands;
  const place = (el, i) => {
    if (i === null || i === undefined || !bands[i]) { el.style.display = 'none'; return; }
    el.style.display = 'block';
    el.style.top = faChartGeom.y(bands[i].top) + 'px';
    el.style.height = Math.max(2, faChartGeom.y(bands[i].bottom) - faChartGeom.y(bands[i].top)) + 'px';
  };
  document.querySelectorAll('#fa-charts .fa-cross').forEach(el => place(el, FLIGHT_ANALYSIS.hoverBand));
  document.querySelectorAll('#fa-charts .fa-cross-pin').forEach(el => place(el, FLIGHT_ANALYSIS.pinBand));
}

// --- table ------------------------------------------------------------------
function faRenderTable() {
  const t = document.getElementById('fa-table');
  if (!t || !FLIGHT_ANALYSIS) return;
  const V = faVariant();
  const accPct = faAccPctOfDistance();
  const n1 = faFieldLabel(FLIGHT_ANALYSIS.f1), n2 = faFieldLabel(FLIGHT_ANALYSIS.f2);
  const head = `<thead><tr><th>Band (ft)</th><th>s</th><th>Fixes</th>
    <th title="${faFieldLabel(FLIGHT_ANALYSIS.f2)}'s simmed drift across the band: speed and bearing (toward)"><span class="fa-key" style="${seriesSwatchStyle(faFieldColor(FLIGHT_ANALYSIS.f2))}"></span>${faFieldLabel(FLIGHT_ANALYSIS.f2)} drift</th>
    <th title="${faFieldLabel(FLIGHT_ANALYSIS.f1)}'s ${faHasReal() ? 'GPS' : 'simmed'} drift across the band: speed and bearing (toward)"><span class="fa-key" style="${seriesSwatchStyle(faFieldColor(FLIGHT_ANALYSIS.f1))}"></span>${faFieldLabel(FLIGHT_ANALYSIS.f1)} drift</th>
    <th title="${n1} minus ${n2} drift across the band, ft. Combines the speed and direction differences (colour: that ft per band time, mph)">&Delta; ft</th>
    <th title="${n1} minus ${n2} drift speed, mph (+ = ${n1} faster)">Speed &Delta;</th>
    <th title="How far ${n1}'s drift is turned from ${n2}'s, degrees; cw = ${n1} clockwise of ${n2}. 'light' = either under 6 kt (6.9 mph), direction variable as in METAR">Direction &Delta;</th>
    <th title="Running total of the band deltas from the top, ft">Accum. &Delta; ft</th>
    <th title="Accumulated delta as a share of ${faDriftOf()} so far (sum of each band's drift length)">Accum. &Delta; %</th><th></th></tr></thead>`;
  const body = V.bands.map((b, i) => {
    const mm = b.models.cmp;
    const sdd = faSpeedDirDelta(b.real, mm.sim, b.seconds);
    return `<tr class="fa-band${b.gap ? ' fa-gaprow' : ''}${i === FLIGHT_ANALYSIS.pinBand ? ' fa-pin' : ''}" data-band="${i}">
      <td>${b.top.toLocaleString()}&ndash;${b.bottom.toLocaleString()}</td><td>${b.seconds.toFixed(1)}</td><td>${b.fixes}</td>
      <td>${faDriftText(mm.sim, b.seconds)}</td><td>${faDriftText(b.real, b.seconds)}</td>
      <td><span class="fa-swatch" style="background:${faErrColor(mm.err_mph)}"></span>${Math.hypot(...mm.delta).toFixed(0)}</td>
      <td>${faSpeedDeltaText(sdd.speed)}</td><td>${faDirDeltaText(sdd.dir)}</td>
      <td>${Math.hypot(...mm.acc).toFixed(0)}</td><td>${accPct[i].toFixed(1)}%</td>
      <td>${b.gap ? '<span class="fa-flag" title="GPS gap: this band shares one long fix interval; its delta is the average across the gap">gap</span>' : ''}</td></tr>`;
  }).join('');
  t.innerHTML = head + '<tbody>' + body + '</tbody>';
  t.querySelectorAll('tr.fa-band').forEach(tr => {
    tr.addEventListener('mouseenter', () => faSetHoverBand(Number(tr.dataset.band)));
    tr.addEventListener('click', evt => { evt.stopPropagation(); if (faHasReal()) faToggleFixes(tr); faPinBand(Number(tr.dataset.band), { toggle: false }); });
  });
}

function faToggleFixes(tr) {
  const next = tr.nextElementSibling;
  if (next && next.classList.contains('fa-fixrow')) {
    while (tr.nextElementSibling && tr.nextElementSibling.classList.contains('fa-fixrow')) tr.nextElementSibling.remove();
    return;
  }
  const d = FLIGHT_ANALYSIS.data;
  const V = faVariant();
  const b = V.bands[Number(tr.dataset.band)];
  const sims = V.fixes_sim.cmp;
  const rows = [];
  V.spans.forEach((sp, k) => {
    const [i, dt, topFt, botFt, rx, ry, gap] = sp;
    const mid = (topFt + botFt) / 2;
    const overlaps = Math.max(topFt, botFt) > b.bottom && Math.min(topFt, botFt) < b.top;
    if (!(mid <= b.top && mid >= b.bottom) && !(gap && overlaps)) return;
    const [sx, sy] = sims[k];
    const t0 = d.track[i][0];
    const fsd = faSpeedDirDelta([rx, ry], [sx, sy], dt);
    rows.push(`<tr class="fa-fixrow${gap ? ' fa-gaprow' : ''}"><td>&nbsp;&nbsp;${Math.round(topFt).toLocaleString()}&rarr;${Math.round(botFt).toLocaleString()}</td><td>${dt.toFixed(1)}</td><td>t+${t0.toFixed(0)}s</td>
      <td>${faDriftText([sx, sy], dt)}</td><td>${faDriftText([rx, ry], dt)}</td>
      <td>${Math.hypot(rx - sx, ry - sy).toFixed(0)}</td><td>${faSpeedDeltaText(fsd.speed)}</td><td>${faDirDeltaText(fsd.dir)}</td><td></td><td></td><td>${gap ? 'gap' : ''}</td></tr>`);
  });
  tr.insertAdjacentHTML('afterend', rows.join(''));
}

function faDownloadCsv() {
  const d = FLIGHT_ANALYSIS.data;
  const accPct = faAccPctOfDistance();
  const lines = ['band_top_ft,band_bottom_ft,seconds,fixes,gps_gap,f1_mph,f1_toward_deg,f2_mph,f2_toward_deg,f1_e_ft,f1_n_ft,f2_e_ft,f2_n_ft,delta_e_ft,delta_n_ft,delta_ft,vector_delta_mph,speed_delta_mph,direction_delta_deg,acc_delta_e_ft,acc_delta_n_ft,acc_delta_ft,acc_delta_pct_of_distance'];
  faVariant().bands.forEach((b, i) => {
    const mm = b.models.cmp;
    const [rm, rd] = faDrift(b.real, b.seconds), [sm, sd] = faDrift(mm.sim, b.seconds);
    lines.push([b.top, b.bottom, b.seconds, b.fixes, b.gap ? 1 : 0, rm.toFixed(2), rd.toFixed(1), sm.toFixed(2), sd.toFixed(1),
      b.real[0], b.real[1], mm.sim[0], mm.sim[1], mm.delta[0], mm.delta[1],
      Math.hypot(...mm.delta).toFixed(1), mm.err_mph, (rm - sm).toFixed(2), faSpeedDirDelta(b.real, mm.sim, b.seconds).dir?.toFixed(1) ?? '', mm.acc[0], mm.acc[1], Math.hypot(...mm.acc).toFixed(1), accPct[i].toFixed(2)].join(','));
  });
  const blob = new Blob([lines.join('\n') + '\n'], { type: 'text/csv' });
  const a = document.createElement('a');
  a.href = URL.createObjectURL(blob);
  const fk = f => faFieldKey(f).replace(':', '_');
  const stem = d ? `${d.site_id}_${d.target_date}${d.label ? '_' + d.label : ''}` : `${currentSiteId}_${HISTORY.target_date}`;
  a.download = `${stem}_model_analysis_${fk(FLIGHT_ANALYSIS.f1)}_vs_${fk(FLIGHT_ANALYSIS.f2)}${faHasReal() ? '_' + FLIGHT_ANALYSIS.variant : ''}.csv`;
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 1000);
}

window.addEventListener('resize', () => { if (FLIGHT_ANALYSIS) faRenderCharts(); });
document.getElementById('descent3d-delta-toggle')?.querySelector('button')?.addEventListener('click', evt => { evt.stopPropagation(); faToggleDeltas(); });

// Model comparison calculator (.claude/plans/model-comparison.md, phase 3):
// any two of {real flight, T+1 HRRR analysis, T-x forecast model} compared
// per 250 ft band, in the browser. The pipeline still builds each real
// flight's analysis file against T+1 only (flight_analysis.py, also the
// source of the downloadable KML's sim); this reproduces its band maths so
// any forecast can stand in for T+1, and so two sims can be compared with
// no flight at all.
//
// Two cases, one output shape (the analysis file's band rows, with the
// compared side under models.cmp), so the analysis panels read either:
//  - real vs model: mcRealVsModel(). The band set, flight drift, seconds,
//    gaps and coverage depend only on the GPS track, so they come from the
//    file's rows; only the per-fix restarted sims change. A port of
//    flight_analysis._bands_from()/_span_sim(): each fix interval restarts
//    the sim from the real position and velocity (least squares over
//    +/- 2 s) for the measured time, split at band edges.
//  - sim vs sim: mcSimVsSim(). Both sims run band by band from the same
//    start altitude, rates and start velocity, chaining velocity down. A
//    band's x/y drift doesn't depend on where it starts horizontally (one
//    wind grid per model; user, 2026-12-05), only on its wind, its altitude
//    and the time spent in it, so no shift to any rail/apogee is needed.
//
// Parity: mcParity() runs the real-vs-model path against the file's own
// T+1 profile and reports the largest difference from the pipeline's
// `actual` member (expected: rounding only; the file stores x/y and
// altitudes to 0.1 ft).
//
// Globals from app.js: HISTORY, DATA, SITE_GEOMETRY, simulateDrift(),
// phaseRates(), airDensityRatio(), FT_PER_M, blendProfilesForTime().

const MC_BAND_FT = 250;
const MC_STEP_FT = 50; // = config.DESCENT_STEP_FT, the pipeline's span-sim step
const MC_MPH_PER_FTPS = 3600 / 5280;

// [zBot, zTop] split at band edges, top-down (flight_analysis._band_pieces).
function mcBandPieces(zTop, zBot) {
  const hi = Math.max(zTop, zBot), lo = Math.min(zTop, zBot);
  const cuts = [hi];
  let b = Math.floor(hi / MC_BAND_FT) * MC_BAND_FT;
  if (b === hi) b -= MC_BAND_FT;
  while (b > lo) { cuts.push(b); b -= MC_BAND_FT; }
  cuts.push(lo);
  const out = [];
  for (let k = 0; k < cuts.length - 1; k++) if (cuts[k] - cuts[k + 1] > 1e-9) out.push([cuts[k], cuts[k + 1]]);
  return out;
}
// Clamped at the ground: a 0.5 ft "hover" piece just below 0 belongs to 0-250.
function mcBandKey(z) { return Math.floor(Math.max(0, z) / MC_BAND_FT) * MC_BAND_FT; }

// Least-squares slope of position over +/- windowS around fix i
// (flight_analysis._velocity).
function mcVelocity(T, X, Y, i, windowS = 2.0) {
  const t0 = T[i];
  const pts = [];
  for (let k = 0; k < T.length; k++) if (Math.abs(T[k] - t0) <= windowS + 1e-9) pts.push([T[k] - t0, X[k], Y[k]]);
  if (pts.length < 2) return [0, 0];
  const mt = pts.reduce((s, p) => s + p[0], 0) / pts.length;
  const v = pts.reduce((s, p) => s + (p[0] - mt) ** 2, 0);
  if (v <= 0) return [0, 0];
  return [pts.reduce((s, p) => s + (p[0] - mt) * p[1], 0) / v, pts.reduce((s, p) => s + (p[0] - mt) * p[2], 0) / v];
}

function mcSiteElevFt() { return DATA.descent_params.site_elev_ft; }
function mcLat() { return SITE_GEOMETRY.site_lat; }

// "HH:MM:SS" -> minutes after midnight (fractional).
function mcClockMinutes(hms) {
  const [h, m, s] = hms.split(':').map(Number);
  return h * 60 + m + (s || 0) / 60;
}
// The time an analysis file's wind was blended to, rebuilt from the blend it
// records (wind.hours + weight_b) rather than descent_start_local: that's
// whole seconds, and the pipeline blended at the fix's exact time (J270:
// a 0.4% bias in every band from the dropped fraction of a second). Any
// forecast compared against the flight is blended to this same time.
function mcAnalysisMinutes(data) {
  const w = data.wind || {};
  if (w.hours && w.hours.length === 2 && w.weight_b !== undefined) return (w.hours[0] + w.weight_b * (w.hours[1] - w.hours[0])) * 60;
  return mcClockMinutes(data.descent_start_local);
}

// The start every sim compared against a real flight uses: the flight's sim
// start (end of the coast) or apogee, its measured ground-equivalent rates,
// its start velocity and descent time. data = its analysis file, when loaded
// (exact blend time); otherwise the summary's start time. null when the
// summary has no measured rate to sim with.
function mcFlightCtx(flight, data) {
  const sp = flight.sim && flight.sim.start_point;
  const startFt = sp ? sp.altitude_agl_ft : flight.apogee.altitude_agl_ft;
  const origin = sp ? sp.offset_from_pad_ft : flight.apogee.offset_from_pad_ft;
  const rates = flight.descent_rates_ground_equivalent_fps || {};
  const mainFt = flight.main_deploy && flight.main_deploy.altitude_agl_ft;
  const drogue = rates.drogue && rates.drogue.mean, main = rates.main && rates.main.mean;
  if (!startFt || !origin || !(drogue || main)) return null;
  const phases = drogue && main && mainFt
    ? [[drogue, startFt, mainFt], [main, mainFt, 0]]
    : [[main || drogue, startFt, 0]];
  const afterCoast = flight.sim && flight.sim.start === 'after_coast';
  const av = flight.apogee.horizontal_velocity_ftps;
  // As the pipeline's own sim (analyze_real_flight.analyze()): past a coast
  // the rocket moves with the wind there; at apogee, its measured velocity.
  const velFor = profile => afterCoast ? interpWindUV(profile, startFt) : av ? [av.east, av.north] : [0, 0];
  const t = (sp && sp.time_local) || flight.apogee.time_local;
  const timeMinutes = data ? mcAnalysisMinutes(data) : t ? mcClockMinutes(t) : mcClockMinutes(flight.launch.time_local);
  return { startFt, origin: { x: origin.x, y: origin.y }, phases, velFor, timeMinutes, from: sp ? 'sim start' : 'apogee' };
}
// A sim's landing from ctx's start, in the configured-pad frame.
function mcLandingFrom(ctx, profile) {
  const [x, y] = simulateDrift(profile, ctx.startFt, ctx.phases, mcSiteElevFt(), MC_STEP_FT, ctx.velFor(profile), mcLat());
  return { x: ctx.origin.x + x, y: ctx.origin.y + y };
}

// A wind source, as the comparison fields name it:
//   {kind: 'actual'}                            the T+1 HRRR analysis
//   {kind: 'forecast', capture: 'YYYY-MM-DD', model: 'gfs'}
// -> its [alt_ft, mph, dir_from] profile blended to timeMinutes the same
// u/v way every sim here is (blendProfilesForTime()), or null if absent.
function mcProfileFor(src, timeMinutes) {
  if (!HISTORY || !src) return null;
  let byHour, key;
  if (src.kind === 'actual') {
    const raw = HISTORY.actual_wind_profile;
    if (!raw) return null;
    byHour = {};
    for (const h of Object.keys(raw)) byHour[h] = { actual: raw[h] };
    key = 'actual';
  } else {
    byHour = HISTORY.wind_profiles_by_capture?.[src.capture];
    key = src.model;
  }
  if (!byHour) return null;
  const hours = Object.keys(byHour).map(Number).sort((a, b) => a - b);
  if (!hours.length) return null;
  const blended = blendProfilesForTime(byHour, hours, timeMinutes);
  return (blended && blended[key]) || null;
}

// One fix interval from zTop to zBot in dt seconds, starting at vel, as the
// simulated (dx, dy) of each altitude piece, chaining velocity through them
// (flight_analysis._span_sim, including its quirk: a span that didn't drop
// at least 0.5 ft is one 0.5 ft "hover" slice at zTop).
function mcSpanSim(profile, zTop, zBot, dt, vel, pieces, elevFt, lat) {
  let hi = zTop, lo = zBot;
  if (hi - lo < 0.5) { lo = hi - 0.5; pieces = [[hi, lo]]; }
  const total = hi - lo;
  const out = [];
  let v = vel;
  for (const [pTop, pBot] of pieces) {
    const frac = (pTop - pBot) / total;
    const r = simulateDrift(profile, pTop, [[null, pTop, pBot, Math.max(dt * frac, 1e-6)]], elevFt, MC_STEP_FT, v, lat, true);
    out.push([r[0], r[1]]);
    v = [r[2], r[3]];
  }
  return out;
}

// Band rows from per-band sums: delta = ref - cmp, running total top-down,
// error rate in mph over the band's time. `rows` carries everything else.
function mcFinishRows(rows, simByBottom) {
  const acc = [0, 0];
  const out = rows.map(row => {
    const sim = simByBottom.get(row.bottom) || [0, 0];
    const dx = row.real[0] - sim[0], dy = row.real[1] - sim[1];
    acc[0] += dx; acc[1] += dy;
    const secs = row.seconds || 1e-9;
    return Object.assign({}, row, {
      models: {
        cmp: {
          sim: [sim[0], sim[1]],
          delta: [dx, dy],
          err_mph: Math.hypot(dx, dy) / secs * MC_MPH_PER_FTPS,
          acc: [acc[0], acc[1]],
        },
      },
    });
  });
  return { rows: out, acc };
}

// Real flight vs any wind profile, over one track variant of an analysis
// file (raw or smoothed). Returns {bands, fixes_sim: {cmp}, totals: {cmp}}.
function mcRealVsModel(data, variantKey, profile, elevFt = mcSiteElevFt(), lat = mcLat()) {
  const V = data.variants[variantKey];
  const tr = data.track;
  const T = tr.map(r => r[0]);
  const X = V.xy ? V.xy.map(p => p[0]) : tr.map(r => r[2]);
  const Y = V.xy ? V.xy.map(p => p[1]) : tr.map(r => r[3]);
  const simByBottom = new Map();
  const perFix = [];
  for (const [i, dt, top, bot, , , , vx, vy] of V.spans) {
    const hi = Math.max(top, bot), lo = Math.min(top, bot), total = hi - lo;
    const pieces = total >= 0.5 ? mcBandPieces(top, bot) : [[hi, hi - 0.5]];
    // The pipeline's own restart velocity when the file carries it; older
    // files: refit from the stored track (rounding can shift it at the
    // +/- 2 s window's edge).
    const vel = vx === undefined ? mcVelocity(T, X, Y, i) : [vx, vy];
    const sims = mcSpanSim(profile, top, bot, dt, vel, pieces, elevFt, lat);
    perFix.push([sims.reduce((s, p) => s + p[0], 0), sims.reduce((s, p) => s + p[1], 0)]);
    // zip(pieces, sims): a rising span yields one sim for its first piece
    for (let k = 0; k < Math.min(pieces.length, sims.length); k++) {
      const key = mcBandKey((pieces[k][0] + pieces[k][1]) / 2);
      const cur = simByBottom.get(key) || [0, 0];
      simByBottom.set(key, [cur[0] + sims[k][0], cur[1] + sims[k][1]]);
    }
  }
  const { rows, acc } = mcFinishRows(V.bands, simByBottom);
  return { bands: rows, fixes_sim: { cmp: perFix }, totals: { cmp: { delta: acc, ft: Math.hypot(acc[0], acc[1]) } } };
}

// Two sims from the same start, band by band. params:
//   startFt   altitude the sims start at (AGL)
//   phases    [[groundRateFtps, segTop, segBottom], ...] (dual: drogue then main)
//   startVel  [vx, vy] ft/s at startFt (apogee / sim-start velocity)
//   startVelCmp  the compared sim's, when it differs (past a coast each sim
//             starts moving with its own wind there); default startVel
//   origin    {x, y} ft from the pad where both start (the band anchors are
//             the reference sim's position at each band's bottom edge)
// Returns {bands, totals: {cmp}, landing: {ref, cmp}} with `real` = the
// reference sim's drift per band and models.cmp.sim = the compared one's.
function mcSimVsSim(refProfile, cmpProfile, params, elevFt = mcSiteElevFt(), lat = mcLat()) {
  const { startFt, phases, startVel = [0, 0], startVelCmp = startVel, origin = { x: 0, y: 0 } } = params;
  const groundRho = airDensityRatio(elevFt / FT_PER_M);
  let vRef = startVel, vCmp = startVelCmp;
  const pos = [origin.x, origin.y], posCmp = [origin.x, origin.y];
  const rows = [], simByBottom = new Map();
  for (const [pTop, pBot] of mcBandPieces(startFt, 0)) {
    const clipped = phases.map(([r, t, b]) => [r, Math.min(t, pTop), Math.max(b, pBot)]).filter(p => p[1] > p[2]);
    if (!clipped.length) continue;
    let seconds = 0;
    for (const [r, t, b] of clipped) {
      const n = Math.max(1, Math.floor((t - b) / MC_STEP_FT));
      const dz = (t - b) / n;
      const mids = Array.from({ length: n }, (_, i) => t - (i + 0.5) * dz);
      phaseRates(r, undefined, mids, mids.map(() => dz), elevFt, groundRho).forEach(vt => { seconds += dz / vt; });
    }
    const a = simulateDrift(refProfile, pTop, clipped, elevFt, MC_STEP_FT, vRef, lat, true);
    const c = simulateDrift(cmpProfile, pTop, clipped, elevFt, MC_STEP_FT, vCmp, lat, true);
    vRef = [a[2], a[3]]; vCmp = [c[2], c[3]];
    pos[0] += a[0]; pos[1] += a[1];
    posCmp[0] += c[0]; posCmp[1] += c[1];
    const key = mcBandKey((pTop + pBot) / 2);
    rows.push({ top: key + MC_BAND_FT, bottom: key, seconds, fixes: 0, gap: false, min_sats: null, coverage: 1,
                anchor: [pos[0], pos[1]], real: [a[0], a[1]] });
    simByBottom.set(key, [c[0], c[1]]);
  }
  const { rows: bands, acc } = mcFinishRows(rows, simByBottom);
  return { bands, totals: { cmp: { delta: acc, ft: Math.hypot(acc[0], acc[1]) } },
           landing: { ref: { x: pos[0], y: pos[1] }, cmp: { x: posCmp[0], y: posCmp[1] } } };
}

// Client real-vs-T+1 against the pipeline's own `actual` member, per variant:
// the largest per-band |sim| difference (ft), per-fix difference (ft) and
// band err_mph difference. Rounding-sized means the port is faithful.
function mcParity(data) {
  const profile = mcProfileFor({ kind: 'actual' }, mcAnalysisMinutes(data));
  if (!profile) return null;
  const out = {};
  for (const key of Object.keys(data.variants)) {
    const V = data.variants[key];
    const r = mcRealVsModel(data, key, profile);
    let band = 0, fix = 0, mph = 0;
    r.bands.forEach((b, k) => {
      const want = V.bands[k].models.actual;
      band = Math.max(band, Math.hypot(b.models.cmp.sim[0] - want.sim[0], b.models.cmp.sim[1] - want.sim[1]));
      mph = Math.max(mph, Math.abs(b.models.cmp.err_mph - want.err_mph));
    });
    r.fixes_sim.cmp.forEach((p, k) => {
      const want = V.fixes_sim.actual[k];
      fix = Math.max(fix, Math.hypot(p[0] - want[0], p[1] - want[1]));
    });
    out[key] = { bands: V.bands.length, max_band_sim_diff_ft: +band.toFixed(3), max_fix_sim_diff_ft: +fix.toFixed(3), max_err_mph_diff: +mph.toFixed(3) };
  }
  return out;
}

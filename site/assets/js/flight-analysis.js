// Flight analysis: fix-by-fix descent deltas for one real GPS-tracked
// flight (pipeline/flight_analysis.py, run locally with
// `analyze_real_flight.py ... --analysis`). Each 250 ft band compares the
// real GPS motion with the descent sim restarted from the real position and
// velocity at each fix, against the HRRR analysis ("actual") wind. The
// analysis file carries the GPS track, so it's gitignored and local only:
// the "Flight analysis" button in the real-flight box only appears when the
// file is there, and the file is fetched only when someone asks for it.
//
// While open: the page switches to the 3D view, time is the flight's own,
// the day-long weather panel and forecast accuracy table hide (they don't
// apply to one flight), and this section shows collapsible panels in their
// place. descent3d.js draws the GPS track and the per-band error arrows
// from FLIGHT_ANALYSIS. Close returns everything to normal.
//
// Globals from app.js: REAL_FLIGHTS, pinnedRealFlightIndex, render(),
// fetchData(), REAL_FLIGHT_COLOR, realFlightBox; from descent3d.js:
// renderDescent3D().

let FLIGHT_ANALYSIS = null; // { flightIdx, data, hoverBand } while open
const faAvailability = new Map(); // analysis path -> Promise<boolean>

const FA_MPH_PER_FTPS = 3600 / 5280;
// Error-size classes (mph of wind error across a band) and their ramp: one
// hue, light -> dark on the light surface, dark -> light on the dark surface,
// both validated with the dataviz skill's validator (--ordinal).
const FA_ERR_BREAKS = [2, 5, 8, 12];
const FA_ERR_LABELS = ['< 2', '2-5', '5-8', '8-12', '12+'];
const FA_RAMP_LIGHT = ['#84b9f3', '#519ced', '#2370cd', '#1757ac', '#0e3d7e'];
const FA_RAMP_DARK = ['#1757ac', '#2370cd', '#338ced', '#6aabf1', '#b6d5f8'];
// Sim line on the panels: the HRRR "actual" yellow (#e0b400) is too light on
// the light surface (1.96:1), so a darker gold stands in there; validated
// against the real-flight pink in both modes.
const FA_SIM_LIGHT = '#a88700';
const FA_SIM_DARK = '#b89400';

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
function faSimColor() { return faIsDark() ? FA_SIM_DARK : FA_SIM_LIGHT; }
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
    btn.textContent = 'Flight analysis';
    btn.title = 'Where along the descent the model missed (local GPS analysis)';
    btn.addEventListener('click', evt => { evt.stopPropagation(); faOpen(idx); });
    // Right under the title: the box can be taller than the window (it's
    // fixed-position), so a button at the bottom could be out of reach.
    const first = realFlightBox.firstElementChild;
    if (first) first.after(btn); else realFlightBox.appendChild(btn);
  });
}

async function faOpen(idx) {
  const flight = REAL_FLIGHTS[idx];
  const path = faAnalysisPath(flight);
  let data;
  try {
    data = await (await fetch(path, { cache: 'no-cache' })).json();
  } catch (e) {
    console.error('flight analysis load failed', e);
    return;
  }
  FLIGHT_ANALYSIS = { flightIdx: idx, data, hoverBand: null };
  realFlightBox.style.display = 'none';
  document.body.classList.add('fa-active');
  const btn3d = document.querySelector('#map-view-toggle [data-mode="3d"]');
  if (btn3d && mapViewMode !== '3d') btn3d.click();
  faRenderPanels();
  render();
  document.getElementById('flight-analysis').scrollIntoView({ behavior: 'smooth', block: 'nearest' });
}

// Drops analysis mode without touching the pin (callers are about to unpin
// or replace REAL_FLIGHTS themselves): pad drag/reset, target change.
function faAbandon() {
  if (!FLIGHT_ANALYSIS) return;
  FLIGHT_ANALYSIS = null;
  document.body.classList.remove('fa-active');
  const el = document.getElementById('flight-analysis');
  if (el) { el.innerHTML = ''; el.style.display = 'none'; }
}

function faClose() {
  if (!FLIGHT_ANALYSIS) return;
  FLIGHT_ANALYSIS = null;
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
  document.querySelectorAll('#flight-analysis tr.fa-band').forEach(tr =>
    tr.classList.toggle('fa-hover', Number(tr.dataset.band) === i));
  faDrawCrosshair();
  if (typeof renderDescent3D === 'function') renderDescent3D();
}

function faFmt(v, d = 0) { return (v >= 0 ? '+' : '−') + Math.abs(v).toFixed(d); }
function faDir(dx, dy) {
  // Compass bearing the error points TOWARD (real relative to sim), N/E/S/W letters.
  const deg = (Math.atan2(dx, dy) * 180 / Math.PI + 360) % 360;
  const names = ['N', 'NE', 'E', 'SE', 'S', 'SW', 'W', 'NW'];
  return names[Math.round(deg / 45) % 8];
}

function faRenderPanels() {
  const fa = FLIGHT_ANALYSIS;
  const el = document.getElementById('flight-analysis');
  if (!fa) { el.style.display = 'none'; return; }
  const d = fa.data;
  const flight = REAL_FLIGHTS[fa.flightIdx];
  const bands = d.bands;
  const m = 'actual';
  const gapBands = bands.filter(b => b.gap).length;
  const worst = [...bands].sort((a, b) => b.models[m].err_mph - a.models[m].err_mph).slice(0, 3);
  const tot = d.totals[m];
  const windHours = d.wind.hours.map(h => `${String(h).padStart(2, '0')}:00`).join('–');
  const landingMiss = flight.delta_from_predictions.self_simulated_boost_adjusted || flight.delta_from_predictions.self_simulated_descent_only;
  el.style.display = 'block';
  el.innerHTML = `
    <div class="fa-head">
      <div>
        <div class="fa-title">Flight analysis</div>
        <div class="fa-sub">Launch ${flight.launch.time_local.split('.')[0]} &middot; compared with the HRRR analysis (${windHours}, blended to ${d.descent_start_local}) &middot; local only</div>
      </div>
      <button type="button" class="fa-close" id="fa-close">Close analysis</button>
    </div>

    <details class="fa-panel" open>
      <summary>Summary</summary>
      <div class="fa-body fa-summary">
        <div class="fa-stats">
          <div class="fa-stat"><div class="fa-stat-v">${d.track.length}</div><div class="fa-stat-l">GPS fixes, ${d.descent_start_local}&ndash;${d.landed_local}</div></div>
          <div class="fa-stat"><div class="fa-stat-v">${bands.length}</div><div class="fa-stat-l">${d.band_ft} ft bands${gapBands ? `, ${gapBands} across GPS gaps` : ''}</div></div>
          <div class="fa-stat"><div class="fa-stat-v">${tot.ft.toFixed(0)} ft</div><div class="fa-stat-l">sum of per-band misses</div></div>
          ${landingMiss ? `<div class="fa-stat"><div class="fa-stat-v">${landingMiss.ft.toFixed(0)} ft</div><div class="fa-stat-l">landing miss, full re-sim</div></div>` : ''}
        </div>
        <p class="fa-note">Each band restarts the sim from the real GPS position and velocity at every fix and runs it for the real time to the next fix, so a band's miss is error that <b>entered</b> there, not error carried down from above. That's why the per-band misses don't add up to the landing miss, which also carries forward position and velocity errors and the stretch from apogee to the first good GPS fix. Altitude: ${d.altitude_source}.</p>
        <div class="fa-worst"><span class="fa-worst-l">Largest misses</span>${worst.map(b =>
          `<button type="button" class="fa-chip" data-band="${bands.indexOf(b)}"><span class="fa-swatch" style="background:${faErrColor(b.models[m].err_mph)}"></span>${b.top.toLocaleString()}&ndash;${b.bottom.toLocaleString()} ft &middot; ${b.models[m].err_mph.toFixed(1)} mph toward ${faDir(...b.models[m].delta)}</button>`).join('')}</div>
      </div>
    </details>

    <details class="fa-panel" open>
      <summary>By altitude</summary>
      <div class="fa-body">
        <div class="fa-legend">
          <span><svg width="26" height="10"><line x1="1" y1="5" x2="25" y2="5" stroke="${REAL_FLIGHT_COLOR}" stroke-width="2"/></svg>Real (GPS)</span>
          <span><svg width="26" height="10"><line x1="1" y1="5" x2="25" y2="5" stroke="${faSimColor()}" stroke-width="2" stroke-dasharray="5 3"/></svg>Sim (HRRR analysis)</span>
          <span class="fa-legend-ramp">Miss, mph${faRamp().map((c, k) => `<span class="fa-swatch" style="background:${c}"></span>${FA_ERR_LABELS[k]}`).join('')}</span>
          ${gapBands ? '<span><span class="fa-swatch fa-swatch-gap"></span>GPS gap (average across it)</span>' : ''}
        </div>
        <div class="fa-charts" id="fa-charts"></div>
        <div class="fa-tooltip" id="fa-tooltip"></div>
      </div>
    </details>

    <details class="fa-panel">
      <summary>Band table</summary>
      <div class="fa-body">
        <div class="fa-table-actions"><button type="button" class="fa-csv" id="fa-csv">Download CSV</button><span class="fa-hint">Click a band to list its GPS fixes. East/north in feet; miss = real minus sim.</span></div>
        <div class="fa-table-wrap"><table class="fa-table" id="fa-table"></table></div>
      </div>
    </details>`;
  document.getElementById('fa-close').addEventListener('click', evt => { evt.stopPropagation(); faClose(); });
  el.querySelectorAll('.fa-chip').forEach(c => c.addEventListener('click', evt => {
    evt.stopPropagation();
    faSetHoverBand(Number(c.dataset.band));
  }));
  document.getElementById('fa-csv').addEventListener('click', evt => { evt.stopPropagation(); faDownloadCsv(); });
  el.addEventListener('click', evt => evt.stopPropagation());
  faRenderTable();
  faRenderCharts();
}

// --- charts: four panels sharing one altitude axis ------------------------
let faChartGeom = null;

function faRenderCharts() {
  const host = document.getElementById('fa-charts');
  if (!host || !FLIGHT_ANALYSIS) return;
  const d = FLIGHT_ANALYSIS.data;
  const bands = d.bands;
  const m = 'actual';
  const flight = REAL_FLIGHTS[FLIGHT_ANALYSIS.flightIdx];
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
  const sim = faSimColor();

  const rows = bands.map(b => {
    const s = b.seconds || 1e-9, mm = b.models[m];
    return {
      b, mid: (b.top + b.bottom) / 2,
      realE: b.real[0] / s * FA_MPH_PER_FTPS, realN: b.real[1] / s * FA_MPH_PER_FTPS,
      simE: mm.sim[0] / s * FA_MPH_PER_FTPS, simN: mm.sim[1] / s * FA_MPH_PER_FTPS,
      err: mm.err_mph, accE: mm.acc[0], accN: mm.acc[1], acc: Math.hypot(mm.acc[0], mm.acc[1]),
    };
  });
  const niceMax = v => { const p = Math.pow(10, Math.floor(Math.log10(v || 1))); return [1, 2, 2.5, 5, 10].map(k => k * p).find(k => k >= v) || 10 * p; };
  const velMax = niceMax(Math.max(...rows.flatMap(r => [Math.abs(r.realE), Math.abs(r.simE), Math.abs(r.realN), Math.abs(r.simN)])));
  const errMax = niceMax(Math.max(...rows.map(r => r.err)));
  const accMax = niceMax(Math.max(...rows.flatMap(r => [r.acc, Math.abs(r.accE), Math.abs(r.accN)])));
  const levels = (d.model_levels_ft && d.model_levels_ft[m]) || [];
  const mainFt = flight.main_deploy && flight.main_deploy.altitude_agl_ft;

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
    // shaded miss between the two lines
    const poly = rows.map(r => `${f.x(r[realKey]).toFixed(1)},${y(r.mid).toFixed(1)}`).concat(
      [...rows].reverse().map(r => `${f.x(r[simKey]).toFixed(1)},${y(r.mid).toFixed(1)}`)).join(' ');
    let s = f.s + `<polygon points="${poly}" class="fa-missfill"/>`;
    s += `<polyline points="${pts(rows, f.x, simKey)}" fill="none" stroke="${sim}" stroke-width="2" stroke-dasharray="5 3"/>`;
    s += `<polyline points="${pts(rows, f.x, realKey)}" fill="none" stroke="${REAL_FLIGHT_COLOR}" stroke-width="2"/>`;
    return s + '</svg>';
  }
  function errPanel() {
    const f = frame('Miss per band', 0, errMax, 'mph of wind error', false);
    let s = f.s;
    rows.forEach(r => {
      const y0 = y(r.b.top) + 1, h = Math.max(1, y(r.b.bottom) - y(r.b.top) - 2);
      const w = Math.max(1, f.x(r.err) - f.x(0));
      s += `<rect x="${f.x(0)}" y="${y0}" width="${w}" height="${h}" rx="2" fill="${faErrColor(r.err)}"${r.b.gap ? ' class="fa-gapbar"' : ''}/>`;
    });
    return s + '</svg>';
  }
  function accPanel() {
    const f = frame('Accumulated miss', -accMax, accMax, 'ft', false);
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
    .map(svg => `<div class="fa-chart-cell">${svg}<div class="fa-cross"></div></div>`).join('');
  faChartGeom = { y, top, ph, bottom, zMax, rows };
  host.querySelectorAll('.fa-chart-cell').forEach(cell => {
    cell.addEventListener('mousemove', evt => faChartHover(evt, cell));
    cell.addEventListener('mouseleave', () => { faSetHoverBand(null); document.getElementById('fa-tooltip').style.display = 'none'; });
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
  const bands = FLIGHT_ANALYSIS.data.bands;
  const i = bands.findIndex(b => z <= b.top && z >= b.bottom);
  if (i < 0) return;
  faSetHoverBand(i);
  const r = faChartGeom.rows[i], b = r.b, mm = b.models.actual;
  const tip = document.getElementById('fa-tooltip');
  tip.innerHTML = `<b>${b.top.toLocaleString()}&ndash;${b.bottom.toLocaleString()} ft</b>${b.gap ? ' &middot; <i>GPS gap: average across it</i>' : ''}<br>
    ${b.seconds.toFixed(1)} s &middot; ${b.fixes} fixes${b.min_sats != null ? ` &middot; &ge;${b.min_sats} sats` : ''}<br>
    real ${faFmt(b.real[0])} E, ${faFmt(b.real[1])} N ft<br>
    sim ${faFmt(mm.sim[0])} E, ${faFmt(mm.sim[1])} N ft<br>
    <b>miss ${faFmt(mm.delta[0])} E, ${faFmt(mm.delta[1])} N ft</b> (${mm.err_mph.toFixed(1)} mph toward ${faDir(...mm.delta)})<br>
    accumulated ${Math.hypot(...mm.acc).toFixed(0)} ft`;
  const host = cell.parentElement.getBoundingClientRect();
  tip.style.display = 'block';
  const tx = evt.clientX - host.left + 14, maxX = host.width - 250;
  tip.style.left = Math.min(tx, maxX) + 'px';
  tip.style.top = (evt.clientY - host.top + 10) + 'px';
}

function faDrawCrosshair() {
  if (!faChartGeom || !FLIGHT_ANALYSIS) return;
  const i = FLIGHT_ANALYSIS.hoverBand;
  document.querySelectorAll('#fa-charts .fa-cross').forEach(el => {
    if (i === null || i === undefined) { el.style.display = 'none'; return; }
    const b = FLIGHT_ANALYSIS.data.bands[i];
    el.style.display = 'block';
    el.style.top = faChartGeom.y(b.top) + 'px';
    el.style.height = Math.max(2, faChartGeom.y(b.bottom) - faChartGeom.y(b.top)) + 'px';
  });
}

// --- table ------------------------------------------------------------------
function faRenderTable() {
  const t = document.getElementById('fa-table');
  if (!t || !FLIGHT_ANALYSIS) return;
  const d = FLIGHT_ANALYSIS.data;
  const head = `<thead><tr><th>Band (ft)</th><th>s</th><th>Fixes</th><th>Real E / N</th><th>Sim E / N</th><th>Miss E / N</th><th>Miss</th><th>mph</th><th>Toward</th><th>Accum. E / N</th><th>Accum.</th><th></th></tr></thead>`;
  const body = d.bands.map((b, i) => {
    const mm = b.models.actual;
    return `<tr class="fa-band${b.gap ? ' fa-gaprow' : ''}" data-band="${i}">
      <td>${b.top.toLocaleString()}&ndash;${b.bottom.toLocaleString()}</td><td>${b.seconds.toFixed(1)}</td><td>${b.fixes}</td>
      <td>${faFmt(b.real[0])} / ${faFmt(b.real[1])}</td><td>${faFmt(mm.sim[0])} / ${faFmt(mm.sim[1])}</td>
      <td>${faFmt(mm.delta[0])} / ${faFmt(mm.delta[1])}</td><td>${Math.hypot(...mm.delta).toFixed(0)}</td>
      <td><span class="fa-swatch" style="background:${faErrColor(mm.err_mph)}"></span>${mm.err_mph.toFixed(1)}</td><td>${faDir(...mm.delta)}</td>
      <td>${faFmt(mm.acc[0])} / ${faFmt(mm.acc[1])}</td><td>${Math.hypot(...mm.acc).toFixed(0)}</td>
      <td>${b.gap ? '<span class="fa-flag" title="GPS gap: this band shares one long fix interval; its miss is the average across the gap">gap</span>' : ''}</td></tr>`;
  }).join('');
  t.innerHTML = head + '<tbody>' + body + '</tbody>';
  t.querySelectorAll('tr.fa-band').forEach(tr => {
    tr.addEventListener('mouseenter', () => faSetHoverBand(Number(tr.dataset.band)));
    tr.addEventListener('click', evt => { evt.stopPropagation(); faToggleFixes(tr); });
  });
}

function faToggleFixes(tr) {
  const next = tr.nextElementSibling;
  if (next && next.classList.contains('fa-fixrow')) {
    while (tr.nextElementSibling && tr.nextElementSibling.classList.contains('fa-fixrow')) tr.nextElementSibling.remove();
    return;
  }
  const d = FLIGHT_ANALYSIS.data;
  const b = d.bands[Number(tr.dataset.band)];
  const sims = d.fixes_sim.actual;
  const rows = [];
  d.spans.forEach((sp, k) => {
    const [i, dt, topFt, botFt, rx, ry, gap] = sp;
    const mid = (topFt + botFt) / 2;
    const overlaps = Math.max(topFt, botFt) > b.bottom && Math.min(topFt, botFt) < b.top;
    if (!(mid <= b.top && mid >= b.bottom) && !(gap && overlaps)) return;
    const [sx, sy] = sims[k];
    const t0 = d.track[i][0];
    rows.push(`<tr class="fa-fixrow${gap ? ' fa-gaprow' : ''}"><td>&nbsp;&nbsp;${Math.round(topFt).toLocaleString()}&rarr;${Math.round(botFt).toLocaleString()}</td><td>${dt.toFixed(1)}</td><td>t+${t0.toFixed(0)}s</td>
      <td>${faFmt(rx)} / ${faFmt(ry)}</td><td>${faFmt(sx)} / ${faFmt(sy)}</td><td>${faFmt(rx - sx)} / ${faFmt(ry - sy)}</td>
      <td>${Math.hypot(rx - sx, ry - sy).toFixed(0)}</td><td>${(Math.hypot(rx - sx, ry - sy) / dt * FA_MPH_PER_FTPS).toFixed(1)}</td><td>${faDir(rx - sx, ry - sy)}</td><td></td><td></td><td>${gap ? 'gap' : ''}</td></tr>`);
  });
  tr.insertAdjacentHTML('afterend', rows.join(''));
}

function faDownloadCsv() {
  const d = FLIGHT_ANALYSIS.data;
  const lines = ['band_top_ft,band_bottom_ft,seconds,fixes,gps_gap,real_e_ft,real_n_ft,sim_e_ft,sim_n_ft,miss_e_ft,miss_n_ft,miss_ft,miss_mph,acc_e_ft,acc_n_ft,acc_ft'];
  d.bands.forEach(b => {
    const mm = b.models.actual;
    lines.push([b.top, b.bottom, b.seconds, b.fixes, b.gap ? 1 : 0, b.real[0], b.real[1], mm.sim[0], mm.sim[1], mm.delta[0], mm.delta[1],
      Math.hypot(...mm.delta).toFixed(1), mm.err_mph, mm.acc[0], mm.acc[1], Math.hypot(...mm.acc).toFixed(1)].join(','));
  });
  const blob = new Blob([lines.join('\n') + '\n'], { type: 'text/csv' });
  const a = document.createElement('a');
  a.href = URL.createObjectURL(blob);
  a.download = `${d.site_id}_${d.target_date}${d.label ? '_' + d.label : ''}_flight_analysis.csv`;
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 1000);
}

window.addEventListener('resize', () => { if (FLIGHT_ANALYSIS) faRenderCharts(); });

// "How it works" specs: the technical detail behind the app's short text,
// kept in assets/specs.json and loaded only when someone asks for it.
//
// Two users of this file:
//  - the app (index.html): a `.spec-btn` with data-spec="<section id>" sits
//    after a short hint. Clicking it fetches specs.json once and opens that
//    section inline, right after the button's hint, with a link to the full
//    page. Clicking again closes it.
//  - specs.html: renders every section, with a contents list and a filter.
//
// specs.json body blocks: a string (paragraph), {"list": [...]} or
// {"terms": [[term, definition], ...]}. Text is plain; **bold** is the only
// markup. Everything is escaped before the bold is applied.

const SPECS_URL = 'assets/specs.json';
let specsPromise = null;

function specsLoad() {
  if (!specsPromise) {
    specsPromise = fetch(SPECS_URL, { cache: 'no-cache' })
      .then(r => { if (!r.ok) throw new Error(`${SPECS_URL}: ${r.status}`); return r.json(); })
      .catch(err => { specsPromise = null; throw err; });
  }
  return specsPromise;
}

function specsText(s) {
  const esc = String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
  return esc.replace(/\*\*(.+?)\*\*/g, '<b>$1</b>');
}

function specsBodyHTML(section) {
  return section.body.map(block => {
    if (typeof block === 'string') return `<p>${specsText(block)}</p>`;
    if (block.list) return `<ul>${block.list.map(li => `<li>${specsText(li)}</li>`).join('')}</ul>`;
    if (block.terms) return `<dl>${block.terms.map(([t, d]) => `<dt>${specsText(t)}</dt><dd>${specsText(d)}</dd>`).join('')}</dl>`;
    return '';
  }).join('');
}

// --- in the app --------------------------------------------------------------

// Writes a hint's short text followed by its "How it works" button. Hints the
// app rewrites on mode changes go through this, so the button isn't lost.
function setHint(id, text, specId) {
  const el = document.getElementById(id);
  if (!el) return;
  el.innerHTML = specsText(text) + (specId ? ` ${specButtonHTML(specId)}` : '');
  // A rewritten hint drops its open panel's button; close the stale panel.
  const next = el.nextElementSibling;
  if (next && next.classList.contains('spec-panel') && next.dataset.spec !== specId) next.remove();
}

function specButtonHTML(specId) {
  return `<button type="button" class="spec-btn" data-spec="${specId}" aria-expanded="false">How it works</button>`;
}

async function specToggle(btn) {
  const id = btn.dataset.spec;
  // The panel goes after the block the button sits in (a hint or a note), so
  // the short text stays first and the detail reads as its continuation.
  const host = btn.closest('.alt-hint, .rf-note, .fa-note, .fa-hint, .footnote, .spec-host') || btn.parentElement;
  const open = host.nextElementSibling;
  if (open && open.classList.contains('spec-panel') && open.dataset.spec === id) {
    open.remove();
    btn.setAttribute('aria-expanded', 'false');
    btn.classList.remove('open');
    return;
  }
  btn.disabled = true;
  try {
    const specs = await specsLoad();
    const section = specs.sections.find(s => s.id === id);
    if (!section) throw new Error(`no spec section "${id}"`);
    const panel = document.createElement('div');
    panel.className = 'spec-panel';
    panel.dataset.spec = id;
    panel.innerHTML = `<div class="spec-panel-title">${specsText(section.title)}</div>${specsBodyHTML(section)}` +
      `<a class="spec-more" href="specs.html#${id}" target="_blank" rel="noopener">All specs &#8599;</a>`;
    host.after(panel);
    btn.setAttribute('aria-expanded', 'true');
    btn.classList.add('open');
  } catch (err) {
    console.warn('specs:', err);
    btn.textContent = 'Specs unavailable';
  } finally {
    btn.disabled = false;
  }
}

// One delegated listener: buttons are created and re-created all over the
// page (hints, the real-flight box, the analysis panels). Capture phase:
// some panels stop clicks from bubbling, and stopping it here keeps the
// click from reaching the real-flight box's close-on-outside-click handler.
document.addEventListener('click', e => {
  const btn = e.target.closest && e.target.closest('.spec-btn');
  if (!btn) return;
  e.preventDefault();
  e.stopPropagation();
  specToggle(btn);
}, true);

// --- the specs page ----------------------------------------------------------

async function specsPageInit() {
  const main = document.getElementById('specs-main');
  const toc = document.getElementById('specs-toc');
  const filter = document.getElementById('specs-filter');
  let specs;
  try {
    specs = await specsLoad();
  } catch (err) {
    main.innerHTML = `<p class="specs-error">Couldn't load ${SPECS_URL}.</p>`;
    return;
  }
  document.getElementById('specs-intro').textContent = specs.intro || '';
  document.getElementById('specs-updated').textContent = `Updated ${specs.updated} · ${specs.format}`;
  main.innerHTML = specs.sections.map(s => `
    <section class="specs-card" id="${s.id}">
      <h2><a class="specs-anchor" href="#${s.id}" title="Link to this section">#</a>${specsText(s.title)}</h2>
      <p class="specs-summary">${specsText(s.summary)}</p>
      <div class="specs-body">${specsBodyHTML(s)}</div>
    </section>`).join('');
  toc.innerHTML = specs.sections.map(s => `<a href="#${s.id}" data-id="${s.id}">${specsText(s.title)}</a>`).join('');

  const cards = [...main.querySelectorAll('.specs-card')];
  filter.addEventListener('input', () => {
    const q = filter.value.trim().toLowerCase();
    let shown = 0;
    cards.forEach(c => {
      const hit = !q || c.textContent.toLowerCase().includes(q);
      c.hidden = !hit;
      toc.querySelector(`[data-id="${c.id}"]`).hidden = !hit;
      if (hit) shown++;
    });
    document.getElementById('specs-empty').hidden = shown > 0;
  });

  const mark = () => {
    const id = location.hash.slice(1);
    cards.forEach(c => c.classList.toggle('target', c.id === id));
    toc.querySelectorAll('a').forEach(a => a.classList.toggle('active', a.dataset.id === id));
  };
  window.addEventListener('hashchange', mark);
  mark();
  // The cards didn't exist when the browser tried the #anchor: jump now.
  if (location.hash) document.getElementById(location.hash.slice(1))?.scrollIntoView();
}

if (document.body && document.body.dataset.page === 'specs') specsPageInit();

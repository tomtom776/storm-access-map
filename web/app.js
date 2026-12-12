// Storm access map: MapLibre GL JS app. Plain ES module, no build step.
// Flow (docs/ux-addendum.md): landing search -> scroll story (one layer per step) -> free layer control.
// Data contract: docs/contract.md. Data comes from data/ (pipeline output) or fixtures/.
import * as maplibregl from './vendor/maplibre-gl.mjs';

const params = new URLSearchParams(location.search);
const WANT_FLOOD = params.get('flood') === '1';
const BASEMAP_URL = 'https://tiles.openfreemap.org/styles/positron';
const BASEMAP_TIMEOUT_MS = 8000;
const PILOT_NAME = /lindale/i;
const REDUCED_MOTION = matchMedia('(prefers-reduced-motion: reduce)').matches;
const COARSE_POINTER = matchMedia('(pointer: coarse)').matches;

// ---------------------------------------------------------------- palette
// Criticality: ColorBrewer Purples. Exposure: amber -> burnt orange -> dark brown.
// Trees: ColorBrewer Greens. Flood: ColorBrewer Blues. All sequential, colorblind-safe.
const CRIT = [
  { rank: 1, label: 'Side streets (residential)', color: '#b9b2d6' },
  { rank: 2, label: 'Collector (tertiary)', color: '#9489c4' },
  { rank: 3, label: 'Secondary', color: '#7262ad' },
  { rank: 4, label: 'Main road (primary)', color: '#523a96' },
  { rank: 5, label: 'Freeway access', color: '#2f1170' },
];
const EXPO = [
  { level: 'low', label: 'Low', color: '#ecc27f' },
  { level: 'moderate', label: 'Moderate', color: '#d4742a' },
  { level: 'high', label: 'High', color: '#7f2f08' },
];
const DIM = '#c3c8cd';
const NO_SCORE = '#9aa3ab';
const ACCENT = '#0e7c86';
const INK = '#1f2933';
// Route: dark casing + colored core, the same in every step (D77). Orange core in the flood step only.
const ROUTE_CASING = '#1f2933';
const ROUTE_FLOOD = '#e66101';
const ROUTE_CASING_W = ['interpolate', ['linear'], ['zoom'], 11, 6, 14, 11, 17, 19];
const ROUTE_CORE_W = ['interpolate', ['linear'], ['zoom'], 11, 3, 14, 6, 17, 12];
const PLACE_COLORS = { home: INK, exit: ACCENT, onramp: ACCENT, gas: '#33508a', grocery: '#2e7d4f' };
const FLOOD_ZONES = [
  { zone: 'Extreme', color: '#08519c', label: 'Floodway / extreme risk' },
  { zone: 'High', color: '#3182bd', label: '100-year / high risk' },
  { zone: 'Moderate', color: '#9ecae1', label: '500-year / moderate risk' },
  { zone: 'Community', color: '#c6dbef', label: 'Community flooding' },
];
const FLOOD_ADVICE = {
  Extreme: 'Turn Around, Don’t Drown.',
  High: 'If water is on the road, find another way.',
  Moderate: 'Check conditions first.',
  Community: 'Check conditions first.',
};
const FLOOD_WORDS = {
  Extreme: 'a floodway or extreme-risk flood zone',
  High: 'a 100-year (high-risk) flood zone',
  Moderate: 'a 500-year (moderate-risk) flood zone',
  Community: 'an area known for community flooding',
};

const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const fmtInt = (n) => Math.round(n).toLocaleString('en-US');
const fmtNum = (n, d = 1) => (n == null || Number.isNaN(+n) ? '–' : (+n).toFixed(d));
const ordinal = (n) => { const v = Math.round(n); const s = ['th', 'st', 'nd', 'rd']; const m = v % 100; return v + (s[(m - 20) % 10] || s[m] || s[0]); };
const plural = (n, one, many = one + 's') => `${fmtInt(n)} ${n === 1 ? one : many}`;
const dist = (ft) => (ft >= 0.2 * 5280 ? `${(ft / 5280).toFixed(1)} mi` : `${fmtInt(Math.round(ft / 10) * 10)} ft`);

const state = {
  base: 'data/', fixture: false, meta: null,
  areas: null, allAreas: null, areaById: new Map(),
  addresses: [], routes: {}, poles: null, places: null, onramps: null,
  have: { buildings: false, flood: false, glyphs: false },
  phase: 'loading', mode: 'crit', paint: 'crit',
  selected: null, storyArea: null, activeStep: null, areaStats: null,
  layersOn: { route: true, buildings: true, poles: true, places: true, flood: true },
  chips: [], basemapOk: true, map: null,
};

// ---------------------------------------------------------------- data loading
async function getJSON(url, { optional = false } = {}) {
  try {
    const r = await fetch(url, { cache: 'no-cache' });
    if (!r.ok) throw new Error(`${r.status} ${url}`);
    return await r.json();
  } catch (e) {
    if (optional) { console.warn(`[data] optional file not loaded: ${url}`); return null; }
    throw e;
  }
}
async function exists(url) {
  try { return (await fetch(url, { method: 'HEAD', cache: 'no-cache' })).ok; } catch { return false; }
}

async function pickDataSource() {
  if (params.get('fixtures') === '1') return { base: 'fixtures/', fixture: true, meta: null };
  try {
    const r = await fetch('data/meta.json', { cache: 'no-cache' });
    if (r.ok) return { base: 'data/', fixture: false, meta: await r.json() };
  } catch { /* fall through */ }
  console.info('[data] web/data/meta.json not found: using fixtures/');
  return { base: 'fixtures/', fixture: true, meta: null };
}

// City data has names in capitals ("LINDALE PARK CIVIC CLUB"); show them in title case.
const SMALL_WORDS = new Set(['of', 'and', 'the', 'at', 'in', 'on', 'for', 'a', 'an', 'to', 'by']);
function titleCase(name) {
  const s = String(name || '');
  if (s !== s.toUpperCase()) return s; // already mixed case: leave as is
  return s.toLowerCase().split(/(\s+|\/|-)/).map((w, i) => {
    if (!w.trim() || w === '/' || w === '-') return w;
    if (i > 0 && SMALL_WORDS.has(w)) return w;
    if (/^(inc|llc)\.?,?$/.test(w)) return w.charAt(0).toUpperCase() + w.slice(1);
    if (/^[ivx]+$/.test(w) && w.length <= 4 && w !== 'vi') return w.toUpperCase();
    return w.replace(/(^|[.'(])([a-z])/g, (m, p, c) => p + c.toUpperCase());
  }).join('');
}
/** Name for running text: "Lindale Park Civic Club" -> "Lindale Park". */
const areaShort = (f) => (f ? f.properties.name.replace(/\s+civic club(,?\s+inc\.?)?$/i, '') : 'your neighborhood');
const emptyFC = () => ({ type: 'FeatureCollection', features: [] });

async function loadData() {
  Object.assign(state, await pickDataSource());
  const b = state.base;
  const [meta, areas, allAreas, addresses, routes, poles, places, onramps, hasBuildings, hasFlood] = await Promise.all([
    state.meta ? state.meta : getJSON(b + 'meta.json', { optional: true }),
    getJSON(b + 'areas.geojson', { optional: true }),
    getJSON(b + 'all_areas.geojson', { optional: true }),
    getJSON(b + 'addresses.json', { optional: true }),
    getJSON(b + 'routes.json', { optional: true }),
    getJSON(b + 'poles.geojson', { optional: true }),
    getJSON(b + 'places.geojson', { optional: true }),
    getJSON(b + 'onramps.geojson', { optional: true }),
    exists(b + 'buildings.pmtiles'),
    // Private flood polygons: only probed with ?flood=1. Never referenced otherwise.
    WANT_FLOOD ? exists('private/flood.pmtiles') : Promise.resolve(false),
  ]);
  state.meta = meta;
  if (meta && meta.fixture) state.fixture = true;
  state.areas = areas || emptyFC();
  state.allAreas = allAreas || state.areas;
  for (const f of [...state.allAreas.features, ...state.areas.features]) {
    if (f.properties.official === undefined) { f.properties.official = f.properties.name; f.properties.name = titleCase(f.properties.name); }
    state.areaById.set(f.properties.area_id, f);
  }
  state.addresses = (addresses && addresses.addresses) || [];
  for (const a of state.addresses) a._norm = normalize(a.label);
  state.routes = (routes && routes.routes) || {};
  state.poles = poles || emptyFC();
  state.places = places || emptyFC();
  state.onramps = onramps || emptyFC();
  state.have.buildings = hasBuildings;
  state.have.flood = hasFlood;
}

// ---------------------------------------------------------------- basemap
const FALLBACK_STYLE = {
  version: 8, sources: {},
  layers: [{ id: 'background', type: 'background', paint: { 'background-color': '#eceeef' } }],
};
async function loadBasemapStyle() {
  const ctrl = new AbortController();
  const t = setTimeout(() => ctrl.abort(), BASEMAP_TIMEOUT_MS);
  try {
    const r = await fetch(BASEMAP_URL, { signal: ctrl.signal });
    if (!r.ok) throw new Error(`basemap ${r.status}`);
    const style = await r.json();
    if (!style || !Array.isArray(style.layers)) throw new Error('basemap style malformed');
    return style;
  } catch (e) {
    console.warn('[basemap] unavailable, using plain background:', e.message || e);
    state.basemapOk = false;
    return FALLBACK_STYLE;
  } finally { clearTimeout(t); }
}

// ---------------------------------------------------------------- road paint
const num = (k, d = 0) => ['to-number', ['get', k], d];
function roadColor(paint) {
  switch (paint) {
    case 'crit': { const e = ['match', num('crit_rank')]; for (const c of CRIT) e.push(c.rank, c.color); e.push(NO_SCORE); return e; }
    case 'exposure': { const e = ['match', ['downcase', ['to-string', ['get', 'total_level']]]]; for (const c of EXPO) e.push(c.level, c.color); e.push(NO_SCORE); return e; }
    case 'flood': return ['case', ['>', num('flood_exp'), 0],
      ['interpolate', ['linear'], num('flood_exp'), 0, '#9ecae1', 1, '#4292c6', 2, '#2171b5', 3, '#08306b'], DIM];
    case 'trees': return ['interpolate', ['linear'], num('tree_pct'), 0, '#d5ecd0', 50, '#74c476', 80, '#238b45', 100, '#00441b'];
    default: return DIM;
  }
}
function roadWidth(paint) {
  const r = num('crit_rank', 1);
  if (paint === 'crit') {
    return ['interpolate', ['linear'], ['zoom'],
      11, ['interpolate', ['linear'], r, 1, 0.5, 5, 2.2],
      14, ['interpolate', ['linear'], r, 1, 1.6, 5, 4.2],
      17, ['interpolate', ['linear'], r, 1, 4.5, 5, 9]];
  }
  if (paint === 'dim' || paint === 'poles') return ['interpolate', ['linear'], ['zoom'], 11, 0.6, 14, 1.6, 17, 4];
  const hi = paint === 'exposure' ? ['==', ['get', 'total_level'], 'high']
    : paint === 'flood' ? ['>', num('flood_exp'), 0] : ['>=', num('tree_pct'), 75];
  return ['interpolate', ['linear'], ['zoom'], 11, ['case', hi, 1.6, 0.9], 14, ['case', hi, 3.6, 2.4], 17, ['case', hi, 8.5, 6]];
}
function setRoadPaint(paint) {
  const map = state.map;
  state.paint = paint;
  if (!map.getLayer('roads')) return;
  map.setPaintProperty('roads', 'line-color', roadColor(paint));
  map.setPaintProperty('roads', 'line-width', roadWidth(paint));
}

// ---------------------------------------------------------------- layers
const absUrl = (p) => new URL(p, location.href).href;
const NONE = ['in', ['get', 'block_id'], ['literal', []]];

function firstSymbolLayer(map) {
  const l = (map.getStyle().layers || []).find((x) => x.type === 'symbol');
  return l ? l.id : undefined;
}
function basemapFont(map) {
  // Prefer an upright regular face (water labels in Positron are italic).
  const fonts = (map.getStyle().layers || []).filter((x) => x.type === 'symbol' && x.layout && Array.isArray(x.layout['text-font']))
    .map((x) => x.layout['text-font']);
  return fonts.find((f) => f.some((n) => /regular/i.test(n)) && !f.some((n) => /italic/i.test(n))) || fonts[0] || null;
}

function addLayers(map) {
  const before = firstSymbolLayer(map);
  const vis = (on) => ({ visibility: on ? 'visible' : 'none' });

  map.addSource('all-areas', { type: 'geojson', data: state.allAreas, promoteId: 'area_id' });
  map.addLayer({ id: 'all-areas-fill', type: 'fill', source: 'all-areas', layout: vis(false),
    paint: { 'fill-color': ['case', ['==', ['get', 'built'], true], ACCENT, '#8a949e'],
      'fill-opacity': ['case', ['boolean', ['feature-state', 'hover'], false], 0.55, ['==', ['get', 'built'], true], 0.35, 0.10] } }, before);
  const builtPts = { type: 'FeatureCollection', features: state.allAreas.features.filter((f) => f.properties.built).map((f) => {
    const [w, s, e, n] = areaBbox(f);
    return { type: 'Feature', properties: { area_id: f.properties.area_id, name: f.properties.name }, geometry: { type: 'Point', coordinates: [(w + e) / 2, (s + n) / 2] } };
  }) };
  map.addSource('built-pts', { type: 'geojson', data: builtPts });
  map.addLayer({ id: 'built-pts', type: 'circle', source: 'built-pts', layout: vis(false),
    paint: { 'circle-radius': ['interpolate', ['linear'], ['zoom'], 9, 7, 13, 0], 'circle-color': ACCENT, 'circle-stroke-color': '#fff', 'circle-stroke-width': 2,
      'circle-opacity': ['interpolate', ['linear'], ['zoom'], 12, 1, 13, 0], 'circle-stroke-opacity': ['interpolate', ['linear'], ['zoom'], 12, 1, 13, 0] } });
  map.addLayer({ id: 'all-areas-line', type: 'line', source: 'all-areas', layout: vis(false),
    paint: { 'line-color': ['case', ['==', ['get', 'built'], true], ACCENT, '#7b858f'], 'line-width': 1, 'line-opacity': 0.7 } }, before);

  map.addSource('areas', { type: 'geojson', data: state.allAreas });
  map.addLayer({ id: 'area-fill', type: 'fill', source: 'areas', filter: ['==', ['get', 'area_id'], ''],
    paint: { 'fill-color': ACCENT, 'fill-opacity': 0.04 } }, before);
  map.addLayer({ id: 'area-line', type: 'line', source: 'areas', filter: ['==', ['get', 'area_id'], ''],
    paint: { 'line-color': ACCENT, 'line-width': 2, 'line-dasharray': [3, 2], 'line-opacity': 0.8 } }, before);

  if (state.have.flood) {
    try {
      map.addSource('flood', { type: 'vector', url: 'pmtiles://' + absUrl('private/flood.pmtiles') });
      const fc = ['match', ['get', 'zone']];
      for (const z of FLOOD_ZONES) fc.push(z.zone, z.color);
      fc.push('#9ecae1');
      map.addLayer({ id: 'flood-fill', type: 'fill', source: 'flood', 'source-layer': 'flood', layout: vis(false),
        paint: { 'fill-color': fc, 'fill-opacity': 0.35 } }, before);
    } catch (e) { state.have.flood = false; console.warn('[flood] not shown:', e); }
  }

  if (state.have.buildings) {
    map.addSource('buildings', { type: 'vector', url: 'pmtiles://' + absUrl(state.base + 'buildings.pmtiles') });
    map.addLayer({ id: 'buildings', type: 'fill', source: 'buildings', 'source-layer': 'buildings', minzoom: 13, layout: vis(false),
      paint: { 'fill-color': '#d3cec6', 'fill-outline-color': '#a89f93', 'fill-opacity': ['interpolate', ['linear'], ['zoom'], 13, 0.4, 15, 0.85] } }, before);
  }

  map.addSource('roads', { type: 'vector', url: 'pmtiles://' + absUrl(state.base + 'roads.pmtiles'),
    attribution: 'Scores: storm access map (Overture Maps, City of Houston, Meta/WRI, HCFCD, OSM)' });
  map.addLayer({ id: 'roads-casing', type: 'line', source: 'roads', 'source-layer': 'blocks',
    layout: { 'line-cap': 'round', 'line-join': 'round' },
    paint: { 'line-color': '#ffffff', 'line-opacity': 0.9, 'line-width': ['interpolate', ['linear'], ['zoom'], 11, 1.5, 14, 4.5, 17, 11] } }, before);
  map.addLayer({ id: 'roads', type: 'line', source: 'roads', 'source-layer': 'blocks',
    layout: { 'line-cap': 'round', 'line-join': 'round' },
    paint: { 'line-color': roadColor('crit'), 'line-width': roadWidth('crit') } }, before);
  map.addLayer({ id: 'roads-hit', type: 'line', source: 'roads', 'source-layer': 'blocks',
    paint: { 'line-color': '#000', 'line-opacity': 0, 'line-width': 14 } }, before);

  // Route = driven whole `blocks` (from the road tiles; not the exit block) + lines from routes.json: a short
  // connector from the home to the snapped point, then `first_leg`. Blocks and legs share one style:
  // a dark casing with a colored core (teal; orange in the flood step so it separates from the blues).
  map.addSource('leg', { type: 'geojson', data: emptyFC() });
  const casingPaint = { 'line-color': ROUTE_CASING, 'line-width': ROUTE_CASING_W };
  const corePaint = { 'line-color': ACCENT, 'line-width': ROUTE_CORE_W };
  const rl = { 'line-cap': 'round', 'line-join': 'round' };
  map.addLayer({ id: 'route-casing', type: 'line', source: 'roads', 'source-layer': 'blocks', filter: NONE, layout: rl, paint: casingPaint }, before);
  map.addLayer({ id: 'leg-casing', type: 'line', source: 'leg', layout: rl, paint: casingPaint }, before);
  map.addLayer({ id: 'route', type: 'line', source: 'roads', 'source-layer': 'blocks', filter: NONE, layout: rl, paint: corePaint }, before);
  map.addLayer({ id: 'leg', type: 'line', source: 'leg', layout: rl, paint: corePaint }, before);

  map.addSource('poles', { type: 'geojson', data: state.poles });
  map.addLayer({ id: 'poles', type: 'circle', source: 'poles', minzoom: 15, layout: vis(false),
    paint: { 'circle-radius': ['interpolate', ['linear'], ['zoom'], 13, 1.8, 15, 2.6, 18, 5],
      'circle-color': '#3e4750', 'circle-stroke-color': '#ffffff', 'circle-stroke-width': 1.1 } }, before);

  // Points drawn in the canvas (so they appear in the PDF snapshot): home, exit, nearest places.
  map.addSource('pts', { type: 'geojson', data: emptyFC() });
  const colorByKind = ['match', ['get', 'kind']];
  for (const [k, c] of Object.entries(PLACE_COLORS)) colorByKind.push(k, c);
  colorByKind.push(INK);
  const isHome = ['==', ['get', 'kind'], 'home'];
  // Home: a ringed target (white disc, dark ring, soft teal halo) so it stands out in every step.
  map.addLayer({ id: 'home-halo', type: 'circle', source: 'pts', filter: isHome,
    paint: { 'circle-radius': 22, 'circle-color': ACCENT, 'circle-opacity': 0.18, 'circle-blur': 0.2 } });
  map.addLayer({ id: 'home-ring', type: 'circle', source: 'pts', filter: isHome,
    paint: { 'circle-radius': 12, 'circle-color': '#ffffff', 'circle-stroke-color': INK, 'circle-stroke-width': 3 } });
  map.addLayer({ id: 'pts', type: 'circle', source: 'pts',
    paint: { 'circle-radius': ['match', ['get', 'kind'], 'home', 5.5, 7], 'circle-color': colorByKind,
      'circle-stroke-color': '#ffffff', 'circle-stroke-width': ['match', ['get', 'kind'], 'home', 0, 2.5] } });
  const font = basemapFont(map);
  if (font && map.getStyle().glyphs) {
    state.have.glyphs = true;
    state.labelFont = font;
    // Place labels collide (no overlap); priority via symbol-sort-key: exit < on-ramp < grocery < gas.
    // Labels prefer the right side of their point so they stay clear of the card/panel on the left.
    const isExit = ['==', ['get', 'kind'], 'exit'];
    map.addLayer({ id: 'pts-label', type: 'symbol', source: 'pts', filter: ['all', ['!', isHome], ['!', isExit]],
      layout: { 'text-field': ['get', 'label'], 'text-font': font, 'text-size': 12.5, 'text-max-width': window.innerWidth <= 640 ? 9 : 12,
        // Phones: centered above/below first, so labels stay inside the narrow screen.
        'text-variable-anchor': window.innerWidth <= 640 ? ['top', 'bottom', 'left', 'right', 'top-left', 'top-right', 'bottom-left', 'bottom-right']
          : ['left', 'top', 'bottom', 'right', 'top-left', 'bottom-left', 'top-right', 'bottom-right'], 'text-radial-offset': 0.9, 'text-justify': 'auto',
        'text-allow-overlap': false, 'text-padding': 3, 'symbol-sort-key': ['get', 'prio'] },
      paint: { 'text-color': INK, 'text-halo-color': '#ffffff', 'text-halo-width': 2 } });
    // Exit label: on the side of the exit point away from the route (so it never covers a short route);
    // placed before the other place labels.
    map.addLayer({ id: 'exit-label', type: 'symbol', source: 'pts', filter: isExit,
      layout: { 'text-field': ['get', 'label'], 'text-font': font, 'text-size': 12.5, 'text-max-width': window.innerWidth <= 640 ? 16 : 12,
        'text-anchor': ['coalesce', ['get', 'anchor'], 'left'], 'text-offset': ['coalesce', ['get', 'off'], ['literal', [0.9, 0]]],
        'text-justify': 'auto', 'text-allow-overlap': false, 'text-padding': 3 },
      paint: { 'text-color': INK, 'text-halo-color': '#ffffff', 'text-halo-width': 2 } });
    // "Your home" always shows; added last so it is placed first and other labels avoid it.
    map.addLayer({ id: 'home-label', type: 'symbol', source: 'pts', filter: isHome,
      layout: { 'text-field': 'Your home', 'text-font': font, 'text-size': 14, 'text-anchor': ['coalesce', ['get', 'anchor'], 'top'], 'text-offset': ['coalesce', ['get', 'off'], ['literal', [0, 1.25]]],
        'text-allow-overlap': true, 'text-ignore-placement': false },
      paint: { 'text-color': INK, 'text-halo-color': '#ffffff', 'text-halo-width': 2.5 } });
  }
}

function setVis(id, on) {
  const map = state.map;
  if (map.getLayer(id)) map.setLayoutProperty(id, 'visibility', on ? 'visible' : 'none');
}
function setPoleZoom(anyZoom) {
  if (state.map.getLayer('poles')) state.map.setLayerZoomRange('poles', anyZoom ? 13 : 15, 24);
}
function showAreaOutline(areaId) {
  const f = ['==', ['get', 'area_id'], areaId || ''];
  state.map.setFilter('area-line', f);
  state.map.setFilter('area-fill', f);
}
function setRouteFilter(r) {
  const ids = r ? routeBlockIds(r, { withEnds: false }) : [];
  const f = ids.length ? ['in', ['get', 'block_id'], ['literal', ids]] : NONE;
  for (const id of ['route', 'route-casing']) state.map.setFilter(id, f);
  const feats = [];
  const line = (coords) => feats.push({ type: 'Feature', properties: {}, geometry: { type: 'LineString', coordinates: coords } });
  if (r && !zeroRoute(r)) {
    const a = state.selected;
    const fl = Array.isArray(r.first_leg) && r.first_leg.length >= 2 ? r.first_leg : null;
    // Connector: the home point to where the route starts (the snapped point on the street).
    if (a && fl && metres([a.lon, a.lat], fl[0]) > 1) line([[a.lon, a.lat], fl[0]]);
    if (fl) line(fl);
  }
  state.map.getSource('leg')?.setData({ type: 'FeatureCollection', features: feats });
}
const metres = (p, q) => Math.hypot((p[0] - q[0]) * 111_320 * Math.cos((p[1] * Math.PI) / 180), (p[1] - q[1]) * 110_570);
/** Whole blocks actually driven. Round-3 contract: the last element of `blocks` is the exit block
 *  (== exit_id), the destination, not driven road; the route stops at `exit_lonlat`. */
function drivenBlocks(r) {
  const b = [...((r && r.blocks) || [])];
  if (b.length && r.exit_id && b[b.length - 1] === r.exit_id) b.pop();
  return b;
}
const legHasLength = (r) => !!(r && Array.isArray(r.first_leg) && r.first_leg.length >= 2 && metres(r.first_leg[0], r.first_leg.at(-1)) > 1);
/** Block ids of a route. withEnds: also the partly driven first block (for counts), not only whole ones. */
function routeBlockIds(r, { withEnds = true } = {}) {
  if (!r) return [];
  const ids = drivenBlocks(r);
  if (withEnds && r.first_block && legHasLength(r) && r.first_block !== r.exit_id && !ids.includes(r.first_block)) ids.unshift(r.first_block);
  return ids;
}
/** Number of street blocks driven, counting the partial first block (matches length_ft and counts). */
const routeBlockCount = (r) => routeBlockIds(r).length;
/** Apply a route from routes.json (`first_leg` + driven `blocks`; legacy: whole blocks only). */
function showRoute(r) { setRouteFilter(r || null); }
const routeCoords = (r) => (r && Array.isArray(r.first_leg) ? r.first_leg : []);
/** Route style: 'solid' (shown) or 'off'. One look in every step; only the core color changes in the flood step. */
function setRouteStyle(style) {
  const on = style !== 'off' && state.layersOn.route;
  for (const id of ['route-casing', 'route', 'leg-casing', 'leg']) setVis(id, on);
  const core = state.paint === 'flood' ? ROUTE_FLOOD : ACCENT;
  for (const id of ['route', 'leg']) if (state.map.getLayer(id)) state.map.setPaintProperty(id, 'line-color', core);
}

// Points + label chips
function setPoints(kinds) {
  const a = state.selected;
  const feats = [];
  const PRIO = { home: 0, exit: 1, onramp: 2, grocery: 3, gas: 4 };
  // Skip a point when one with the same label (or an on-ramp of the same name) sits within ~150 m.
  const near = (p, q) => Math.hypot((p[0] - q[0]) * 96_000, (p[1] - q[1]) * 111_000) < 150;
  const norm = (t) => String(t || '').toLowerCase().replace(/^(way out|on-ramp|gas|grocery): /, '');
  const add = (kind, lon, lat, label) => {
    if (label && feats.some((f) => norm(f.properties.label) === norm(label) && near(f.geometry.coordinates, [lon, lat]))) return;
    feats.push({ type: 'Feature', properties: { kind, label, prio: PRIO[kind] ?? 5 }, geometry: { type: 'Point', coordinates: [lon, lat] } });
  };
  const route = a && state.routes[a.route_id];
  if (a) {
    add('home', a.lon, a.lat, 'Your home');
    Object.assign(feats[0].properties, homeLabelPlacement(a, route));
    state.homeAnchor = feats[0].properties.anchor;
  }
  if (kinds.includes('exit') && route && Array.isArray(route.exit_lonlat) && !zeroRoute(route)) {
    // Phones: the short form ("Way out: I-610 feeder") keeps the label to one line.
    add('exit', ...route.exit_lonlat, `Way out: ${window.innerWidth <= 640 && !state.exporting ? exitShort(route.exit) : route.exit}`);
    if (feats.at(-1).properties.kind === 'exit') Object.assign(feats.at(-1).properties, exitLabelPlacement(a, route));
  }
  if (kinds.includes('nearest') && a && a.nearest) {
    const n = a.nearest;
    if (n.gas) add('gas', n.gas.lon, n.gas.lat, `Gas: ${n.gas.name}`);
    if (n.grocery) add('grocery', n.grocery.lon, n.grocery.lat, `Grocery: ${n.grocery.name}`);
    if (n.onramp && !(route && route.exit === n.onramp.name)) add('onramp', n.onramp.lon, n.onramp.lat, `On-ramp: ${n.onramp.name}`);
  }
  if (kinds.includes('allplaces')) {
    // Without a home: only places in and just around the neighborhood, so they fit in the visible
    // part of the map (the camera fits this same box) and their labels stay off the card/panel.
    const box = placesBbox();
    const ok = (c) => !box || (c[0] >= box[0] && c[0] <= box[2] && c[1] >= box[1] && c[1] <= box[3]);
    for (const f of state.onramps.features) if (ok(f.geometry.coordinates)) add('onramp', ...f.geometry.coordinates, f.properties.name);
    for (const f of state.places.features) if (ok(f.geometry.coordinates)) add(f.properties.kind, ...f.geometry.coordinates, f.properties.name);
  }
  state.map.getSource('pts').setData({ type: 'FeatureCollection', features: feats });
  state.ptsKinds = new Set(feats.map((f) => f.properties.kind));
  // Screen-only HTML chips when the basemap has no glyphs (the PDF then relies on the directions list).
  for (const m of state.chips) m.remove();
  state.chips = [];
  if (!state.have.glyphs) {
    for (const f of feats) {
      if (!f.properties.label || (kinds.includes('allplaces') && f.properties.kind !== 'home')) continue; // no chips for the dense all-places view
      const el = document.createElement('div');
      el.className = 'chip-marker';
      el.innerHTML = `<span class="chip" style="--c:${PLACE_COLORS[f.properties.kind] || INK}">${esc(f.properties.label)}</span>`;
      state.chips.push(new maplibregl.Marker({ element: el, anchor: 'bottom' }).setLngLat(f.geometry.coordinates).addTo(state.map));
    }
  }
  return feats;
}

/** Put "Your home" on the side of the marker that points away from the start of the route. */
function homeLabelPlacement(a, r) {
  const home = [a.lon, a.lat];
  const path = [home, ...(r && Array.isArray(r.first_leg) ? r.first_leg : []), ...(r && Array.isArray(r.exit_lonlat) ? [r.exit_lonlat] : [])];
  // Sample the route near the home (up to ~250 m along it) and collect the directions it takes from the home.
  const dirs = [];
  let along = 0;
  for (let i = 1; i < path.length && along < 250; i++) {
    const seg = metres(path[i - 1], path[i]);
    for (const t of [0.25, 0.5, 0.75, 1]) {
      const p = [path[i - 1][0] + (path[i][0] - path[i - 1][0]) * t, path[i - 1][1] + (path[i][1] - path[i - 1][1]) * t];
      const dx = (p[0] - home[0]) * Math.cos((home[1] * Math.PI) / 180), dy = p[1] - home[1];
      const len = Math.hypot(dx, dy);
      if (len > 1e-7) dirs.push([dx / len, dy / len, 1 / (1 + (along + seg * t) / 60)]); // nearer = weighs more
    }
    along += seg;
  }
  // Candidate: text anchor, direction of the label from the marker (east/north = +), offset in ems.
  const cands = [
    ['top', [0, -1], [0, 1.35]], ['bottom', [0, 1], [0, -1.35]], ['left', [1, 0], [1.5, 0]], ['right', [-1, 0], [-1.5, 0]],
  ];
  let best = cands[0], bestScore = Infinity;
  for (const c of cands) {
    const score = dirs.reduce((acc, d) => acc + Math.max(0, d[0] * c[1][0] + d[1] * c[1][1]) * d[2], 0);
    if (score < bestScore - 1e-9) { best = c; bestScore = score; }
  }
  return { anchor: best[0], off: best[2] };
}

/** Pick the label side (top/bottom/left/right of the point) that points away from the given points. */
function labelAway(pt, pts, offs = 1.35) {
  const dirs = [];
  for (const p of pts) {
    const d = metres(pt, p);
    if (d < 1 || d > 300) continue;
    const dx = (p[0] - pt[0]) * Math.cos((pt[1] * Math.PI) / 180), dy = p[1] - pt[1];
    const len = Math.hypot(dx, dy);
    dirs.push([dx / len, dy / len, 1 / (1 + d / 60)]);
  }
  const cands = [['bottom', [0, 1], [0, -offs * 0.75]], ['left', [1, 0], [offs * 0.7, 0]], ['right', [-1, 0], [-offs * 0.7, 0]], ['top', [0, -1], [0, offs * 0.75]]];
  let best = cands[0], bestScore = Infinity;
  for (const c of cands) {
    const score = dirs.reduce((acc, d) => acc + Math.max(0, d[0] * c[1][0] + d[1] * c[1][1]) * d[2], 0);
    if (score < bestScore - 1e-9) { best = c; bestScore = score; }
  }
  return { anchor: best[0], off: best[2] };
}
/** Exit label: away from the driven blocks near the exit (from the tiles), the first leg and the home. */
function exitLabelPlacement(a, r) {
  const pts = [...(Array.isArray(r.first_leg) ? r.first_leg : [])];
  if (a) pts.push([a.lon, a.lat]);
  const driven = drivenBlocks(r);
  if (driven.length && state.map.getSource('roads')) {
    for (const f of state.map.querySourceFeatures('roads', { sourceLayer: 'blocks', filter: ['in', ['get', 'block_id'], ['literal', driven]] })) {
      const g = f.geometry;
      for (const l of g.type === 'LineString' ? [g.coordinates] : g.type === 'MultiLineString' ? g.coordinates : []) {
        for (let i = 1; i < l.length; i++) for (const t of [0, 0.5]) pts.push([l[i - 1][0] + (l[i][0] - l[i - 1][0]) * t, l[i - 1][1] + (l[i][1] - l[i - 1][1]) * t]);
        pts.push(l.at(-1));
      }
    }
  }
  return labelAway(r.exit_lonlat, pts);
}
/** "North Loop East Frontage Road (I-610 feeder)" -> "I-610 feeder". */
const exitShort = (name) => (String(name || '').match(/\(([^)]+)\)\s*$/) || [null, name])[1];
/** "North Loop East Frontage Road (I-610 feeder)" -> "North Loop East Frontage Road, the I-610 feeder". */
const exitPlain = (name) => { const m = String(name || '').match(/^(.*?)\s*\(([^)]+)\)\s*$/); return m ? `${m[1]}, the ${m[2]}` : name; };
/** Home already on the feeder: no street to drive (empty blocks, first leg without length). */
const zeroRoute = (r) => !!r && !drivenBlocks(r).length && !legHasLength(r);

// ---------------------------------------------------------------- camera
function areaBbox(f) {
  const b = f.properties.bbox;
  if (Array.isArray(b) && b.length === 4) return b;
  let w = 180, s = 90, e = -180, n = -90;
  const walk = (c) => { if (typeof c[0] === 'number') { w = Math.min(w, c[0]); e = Math.max(e, c[0]); s = Math.min(s, c[1]); n = Math.max(n, c[1]); } else c.forEach(walk); };
  walk(f.geometry.coordinates);
  return [w, s, e, n];
}
function bboxOf(points) {
  const xs = points.map((p) => p[0]); const ys = points.map((p) => p[1]);
  return [Math.min(...xs), Math.min(...ys), Math.max(...xs), Math.max(...ys)];
}
function padding() {
  const W = window.innerWidth, H = window.innerHeight;
  const small = W <= 640;
  // Leave room for the card/panel AND for point labels (they extend to the side of their point).
  if (state.phase === 'story') {
    const cardEl = document.querySelector('.step.active .card');
    if (small) {
      // Phones: the active card rests at the bottom of the screen (its step fills the screen, with
      // 84 px below the card for the Skip button). Use the card's real measured height.
      const stepPadBottom = cardEl ? parseFloat(getComputedStyle(cardEl.parentElement).paddingBottom) || 84 : 84;
      const cardH = cardEl ? cardEl.getBoundingClientRect().height : H * 0.45;
      const top = 64;
      // Also keep the home ring (12 px) and, when it sits below the marker, the "Your home" label clear of the card.
      const labelBelow = state.selected && state.homeAnchor === 'top';
      let bottom = Math.round(cardH + stepPadBottom + 18 + (labelBelow ? 30 : 6));
      bottom = Math.min(bottom, H - top - 140); // keep at least 140 px of map visible
      return { top, bottom, left: 90, right: 110 };
    }
    const card = cardEl?.getBoundingClientRect();
    return { top: 80, bottom: 90, left: Math.min((card ? card.right : 404) + 50, W * 0.5), right: Math.min(200, W * 0.15) };
  }
  if (state.phase === 'free') {
    const p = $('panel').getBoundingClientRect();
    return small ? { top: Math.min(p.bottom + 24, H * 0.6), bottom: 120, left: 70, right: 70 } : { top: 70, bottom: 120, left: p.right + 50, right: Math.min(200, W * 0.15) };
  }
  return small ? { top: 160, bottom: 60, left: 20, right: 20 } : { top: 140, bottom: 60, left: 380, right: 60 };
}
function fit(bbox, { maxZoom = 16.5, duration = 1100 } = {}) {
  const [w, s, e, n] = bbox;
  const pad = 0.0004;
  state.map.fitBounds([[w - pad, s - pad], [e + pad, n + pad]], { padding: padding(), maxZoom, duration: REDUCED_MOTION ? 0 : duration, essential: true });
}
function routeBbox() {
  const a = state.selected;
  if (!a) return state.storyArea ? areaBbox(state.storyArea) : null;
  const r = state.routes[a.route_id];
  const pts = [[a.lon, a.lat], ...routeCoords(r)];
  if (r && Array.isArray(r.exit_lonlat)) pts.push(r.exit_lonlat);
  // Whole blocks come from the road tiles: include their geometry where those tiles are loaded.
  const driven = drivenBlocks(r);
  if (driven.length && state.map.getSource('roads')) {
    for (const f of state.map.querySourceFeatures('roads', { sourceLayer: 'blocks', filter: ['in', ['get', 'block_id'], ['literal', driven]] })) {
      const g = f.geometry;
      const lines = g.type === 'LineString' ? [g.coordinates] : g.type === 'MultiLineString' ? g.coordinates : [];
      for (const l of lines) pts.push(...l);
    }
  }
  return bboxOf(pts);
}
const unionBbox = (...bs) => { const v = bs.filter(Boolean); return v.length ? [Math.min(...v.map((b) => b[0])), Math.min(...v.map((b) => b[1])), Math.max(...v.map((b) => b[2])), Math.max(...v.map((b) => b[3]))] : null; };
function nearestBbox() {
  const a = state.selected;
  if (!a) return placesBbox();
  const pts = [[a.lon, a.lat]];
  const r = state.routes[a.route_id];
  if (r && Array.isArray(r.exit_lonlat)) pts.push(r.exit_lonlat);
  for (const k of ['gas', 'grocery', 'onramp']) if (a.nearest?.[k]) pts.push([a.nearest[k].lon, a.nearest[k].lat]);
  return unionBbox(bboxOf(pts), routeBbox());
}
/** Neighborhood bbox grown by ~400 m: the "near here" box for places when no home is selected. */
function placesBbox() {
  const area = state.storyArea || (state.selected && state.areaById.get(state.selected.area_id));
  if (!area) return null;
  const [w, s, e, n] = areaBbox(area);
  return [w - 0.004, s - 0.0036, e + 0.004, n + 0.0036];
}
function homeAreaBbox() {
  const a = state.selected;
  const area = a ? state.areaById.get(a.area_id) : state.storyArea;
  if (!area) return a ? bboxOf([[a.lon - 0.004, a.lat - 0.003], [a.lon + 0.004, a.lat + 0.003]]) : null;
  const b = areaBbox(area);
  return a ? [Math.min(b[0], a.lon), Math.min(b[1], a.lat), Math.max(b[2], a.lon), Math.max(b[3], a.lat)] : b;
}

// ---------------------------------------------------------------- search
const ABBR = { street: 'st', avenue: 'ave', boulevard: 'blvd', drive: 'dr', road: 'rd', lane: 'ln',
  court: 'ct', place: 'pl', parkway: 'pkwy', north: 'n', south: 's', east: 'e', west: 'w', circle: 'cir' };
const rawTokens = (s) => String(s || '').toLowerCase().replace(/[.,#]/g, ' ').split(/\s+/).filter(Boolean);
function normalize(s) { return rawTokens(s).map((t) => ABBR[t] || t).join(' '); }
// Label tokens in both spellings ("avenue" and "ave"), so partial typing ("aven") and abbreviations ("ave") both match.
function labelTokens(label) {
  const raw = rawTokens(label);
  return [...new Set([...raw, ...raw.map((t) => ABBR[t] || t)])];
}
function searchAddresses(q, limit = 8) {
  const qt = rawTokens(q);
  if (!qt.length) return [];
  const nq = normalize(q);
  const out = [];
  for (const a of state.addresses) {
    a._toks ||= labelTokens(a.label);
    if (qt.every((t) => { const f = ABBR[t] || t; return a._toks.some((w) => w.startsWith(t) || w.startsWith(f)); })) {
      out.push({ a, starts: a._norm.startsWith(nq) || a.label.toLowerCase().startsWith(q.trim().toLowerCase()) ? 0 : 1 });
      if (out.length >= 400) break;
    }
  }
  out.sort((x, y) => x.starts - y.starts || x.a.label.localeCompare(y.a.label, 'en', { numeric: true }));
  return out.slice(0, limit).map((x) => x.a);
}
function highlight(label, q) {
  const toks = rawTokens(q);
  return label.split(/(\s+)/).map((w) => {
    const n = w.toLowerCase();
    const t = toks.find((x) => n && n.startsWith(x));
    return t ? `<mark>${esc(w.slice(0, t.length))}</mark>${esc(w.slice(t.length))}` : esc(w);
  }).join('');
}
function setupSearch(inputId, listId, onChoose) {
  const input = $(inputId);
  const list = $(listId);
  let items = [];
  let active = -1;
  const close = () => { list.hidden = true; input.setAttribute('aria-expanded', 'false'); input.removeAttribute('aria-activedescendant'); active = -1; };
  const paint = () => {
    [...list.children].forEach((li, i) => li.setAttribute('aria-selected', i === active ? 'true' : 'false'));
    if (active >= 0 && list.children[active]) { input.setAttribute('aria-activedescendant', list.children[active].id); list.children[active].scrollIntoView({ block: 'nearest' }); }
  };
  const render = () => {
    const q = input.value;
    items = searchAddresses(q);
    if (!q.trim()) { close(); return; }
    list.innerHTML = items.length
      ? items.map((a, i) => {
        const area = state.areaById.get(a.area_id);
        return `<li id="${listId}-o${i}" role="option" data-i="${i}"><span>${highlight(a.label, q)}</span>${area ? `<span class="area">${esc(areaShort(area))}</span>` : ''}</li>`;
      }).join('')
      : `<li class="empty" role="option" aria-disabled="true">${state.addresses.length ? 'No matching address in the mapped area yet' : 'Address list not available yet'}</li>`;
    list.hidden = false;
    input.setAttribute('aria-expanded', 'true');
    active = items.length ? 0 : -1;
    paint();
  };
  const choose = (i) => { const a = items[i]; if (!a) return; input.value = a.label; close(); input.blur(); onChoose(a); };
  input.addEventListener('input', render);
  input.addEventListener('keydown', (e) => {
    if (e.key === 'ArrowDown') { e.preventDefault(); if (list.hidden) render(); else { active = Math.min(items.length - 1, active + 1); paint(); } }
    else if (e.key === 'ArrowUp') { e.preventDefault(); active = Math.max(0, active - 1); paint(); }
    else if (e.key === 'Enter') { e.preventDefault(); if (list.hidden) render(); choose(active >= 0 ? active : 0); }
    else if (e.key === 'Escape') close();
  });
  list.addEventListener('mousedown', (e) => { const li = e.target.closest('li[data-i]'); if (li) { e.preventDefault(); choose(+li.dataset.i); } });
  input.addEventListener('blur', () => setTimeout(close, 150));
}

// ---------------------------------------------------------------- phases
function setPhase(phase) {
  state.phase = phase;
  document.body.className = `phase-${phase}` + (phase === 'free' ? ' export-ready' : '');
  const map = state.map;
  $('landing').setAttribute('aria-hidden', String(phase !== 'landing'));
  $('landing').inert = phase !== 'landing'; // off-screen search must leave the tab order
  $('browse-card').hidden = phase !== 'browse';
  $('story').hidden = phase !== 'story';
  $('panel').hidden = phase !== 'free';
  const browse = phase === 'browse';
  setVis('all-areas-fill', browse);
  setVis('all-areas-line', browse);
  setVis('built-pts', browse);
  // Story: the page scrolls, so the wheel scrolls the story instead of zooming the map.
  // Dragging stays allowed on mouse/trackpad; on touch screens a swipe scrolls the story.
  if (phase === 'story') { map.scrollZoom.disable(); if (COARSE_POINTER) map.dragPan.disable(); else map.dragPan.enable(); }
  else { map.scrollZoom.enable(); map.dragPan.enable(); }
  const btn = $('action-btn');
  const exportMode = phase === 'free';
  btn.querySelector('.action-label').textContent = exportMode ? 'Export your field map as PDF' : 'Skip';
  btn.setAttribute('aria-label', exportMode ? 'Export your field map as PDF' : (phase === 'story' ? 'Skip the story' : 'Skip to the map'));
  btn.title = btn.getAttribute('aria-label');
  const url = new URL(location.href);
  if (phase === 'free') url.searchParams.set('view', 'free'); else if (phase === 'browse') url.searchParams.set('view', 'browse'); else url.searchParams.delete('view');
  history.replaceState(null, '', url);
}

function enterLanding() {
  state.selected = null; state.storyArea = null;
  setPhase('landing');
  setRouteFilter(null); setPoints([]); showAreaOutline('');
  state.map.easeTo({ center: [-95.37, 29.76], zoom: 10.2, duration: REDUCED_MOTION ? 0 : 800 });
  setTimeout(() => $('search').focus(), 50);
}

function renderBuiltList() {
  const built = state.allAreas.features.filter((f) => f.properties.built);
  $('browse-built').innerHTML = built.length
    ? `<span class="muted">Scored so far:</span> ` + built.map((f) => `<button type="button" class="chip-btn" data-area="${esc(f.properties.area_id)}">${esc(f.properties.name)}</button>`).join(' ')
    : '<span class="muted">No neighborhoods are scored yet.</span>';
}
function enterBrowse() {
  setPhase('browse');
  setRouteFilter(null); setPoints([]); showAreaOutline('');
  for (const id of ['buildings', 'poles', 'flood-fill']) setVis(id, false);
  setRoadPaint('dim');
  const all = state.allAreas.features.map(areaBbox);
  if (all.length) fit([Math.min(...all.map((b) => b[0])), Math.min(...all.map((b) => b[1])), Math.max(...all.map((b) => b[2])), Math.max(...all.map((b) => b[3]))], { maxZoom: 12 });
}

function selectAddress(a) {
  state.selected = a;
  const area = state.areaById.get(a.area_id);
  state.storyArea = area || null;
  const url = new URL(location.href); url.searchParams.set('addr', a.id); url.searchParams.delete('area'); history.replaceState(null, '', url);
  const r = state.routes[a.route_id];
  showRoute(r);
  if (area) showAreaOutline(area.properties.area_id);
  fillRouteCard();
}

function startStoryForAddress(a) {
  selectAddress(a);
  startStory();
}
function startStoryForArea(areaId) {
  const f = state.areaById.get(areaId);
  if (!f) return;
  if (!f.properties.built) { toast(`${f.properties.name}: no scored streets here yet. Try a teal area.`); return; }
  state.selected = null;
  state.storyArea = f;
  const url = new URL(location.href); url.searchParams.set('area', areaId); url.searchParams.delete('addr'); history.replaceState(null, '', url);
  setRouteFilter(null);
  showAreaOutline(areaId);
  fillRouteCard();
  startStory();
}

function startStory() {
  setPhase('story');
  fillStoryText();
  window.scrollTo(0, 0);
  state.activeStep = null;
  activateStep('intro');
  // Start keyboard focus at the first story card; Tab then walks the cards in order.
  document.querySelector('.step[data-step="intro"] .card').focus({ preventScroll: true });
  state.areaStats = null;
  // Counts read from the road tiles (area counts; the total step's route sentence) wait until the
  // intro view, which frames the whole area, has finished loading.
  state.map.once('idle', () => { if (state.phase !== 'story') return; if (!state.selected) state.areaStats = computeAreaStats(); fillStoryText(); });
  const jump = params.get('step');
  if (jump) { params.delete('step'); setTimeout(() => document.querySelector(`.step[data-step="${jump}"]`)?.scrollIntoView({ block: 'center' }), REDUCED_MOTION ? 0 : 1300); }
}

function enterFree() {
  setPhase('free');
  window.scrollTo(0, 0);
  $('fixture-banner-2').hidden = !state.fixture;
  const mode = params.get('mode') === 'exposure' || state.mode === 'exposure' ? 'exposure' : 'crit';
  setMode(mode);
  if (window.innerWidth <= 640 && !state.panelSeen) $('panel-toggle').click(); // start collapsed on phones
  state.panelSeen = true;
  if (!state.selected && !state.storyArea) {
    const pilot = pilotArea();
    if (pilot) { state.storyArea = pilot; showAreaOutline(pilot.properties.area_id); }
  }
  applyFreeLayers();
  if (state.selected) {
    $('search2').value = state.selected.label;
    if (state.areaById.has(state.selected.area_id)) $('area').value = state.selected.area_id;
    fit(nearestBbox());
  } else if (state.storyArea) {
    $('area').value = state.storyArea.properties.area_id;
    fit(state.layersOn.places ? placesBbox() : areaBbox(state.storyArea), { maxZoom: 16 });
  }
}

// ---------------------------------------------------------------- story
const STEPS = {
  intro: { paint: 'dim', route: 'off', buildings: false, poles: false, flood: false, points: [], cam: homeAreaBbox },
  roads: { paint: 'crit', route: 'solid', buildings: false, poles: false, flood: false, points: ['exit'], cam: () => (state.selected ? routeBbox() : homeAreaBbox()) },
  buildings: { paint: 'crit', route: 'solid', buildings: true, poles: false, flood: false, points: ['exit'], cam: () => {
    const a = state.selected; return a ? unionBbox([a.lon - 0.0018, a.lat - 0.0012, a.lon + 0.0018, a.lat + 0.0012], routeBbox()) : homeAreaBbox();
  }, maxZoom: 17 },
  flood: { paint: 'flood', route: 'solid', buildings: true, poles: false, flood: true, points: ['exit'], cam: () => routeBbox() },
  poles: { paint: 'poles', route: 'solid', buildings: true, poles: true, flood: false, points: ['exit'], cam: () => routeBbox() },
  trees: { paint: 'trees', route: 'solid', buildings: true, poles: false, flood: false, points: ['exit'], cam: () => routeBbox() },
  total: { paint: 'exposure', route: 'solid', buildings: true, poles: false, flood: false, points: ['exit'], cam: () => unionBbox(homeAreaBbox(), state.selected ? routeBbox() : null) },
  finale: { paint: 'exposure', route: 'solid', buildings: true, poles: false, flood: false, points: ['exit', 'nearest'], cam: nearestBbox, maxZoom: 16 },
  end: { paint: 'exposure', route: 'solid', buildings: true, poles: false, flood: false, points: ['exit', 'nearest'], cam: nearestBbox, maxZoom: 16 },
};

function activateStep(name) {
  if (state.activeStep === name) return;
  state.activeStep = name;
  const cfg = STEPS[name];
  document.querySelectorAll('.step').forEach((s) => s.classList.toggle('active', s.dataset.step === name));
  setRoadPaint(cfg.paint);
  setRouteStyle(state.selected ? cfg.route : 'off');
  setVis('buildings', cfg.buildings);
  setVis('flood-fill', cfg.flood && state.have.flood);
  setPoleZoom(cfg.poles);
  setVis('poles', cfg.poles);
  setPoints(state.selected ? cfg.points : (cfg.points.includes('nearest') ? ['allplaces'] : []));
  document.body.classList.toggle('export-ready', name === 'end');
  const btn = $('action-btn');
  const endish = name === 'end';
  btn.querySelector('.action-label').textContent = endish ? 'Export your field map as PDF' : 'Skip';
  btn.setAttribute('aria-label', endish ? 'Export your field map as PDF' : 'Skip the story');
  const box = cfg.cam();
  if (box) fit(box, { maxZoom: cfg.maxZoom || 16.5 });
  // Route-block sentences need the route's tiles: refresh once this step's view has loaded.
  if (state.selected) state.map.once('idle', () => {
    if (state.phase !== 'story' || state.activeStep !== name) return;
    fillStoryText();
    setPoints(cfg.points); // exit label side uses the route's tiles, now loaded
  });
}

/** Re-frame the current step (e.g. after its card changed height on a phone). */
function refitStep() {
  if (state.phase !== 'story' || !state.activeStep) return;
  const cfg = STEPS[state.activeStep];
  const box = cfg.cam();
  if (box) fit(box, { maxZoom: cfg.maxZoom || 16.5, duration: 400 });
}
function setupStoryObserver() {
  // Keyboard: focusing a card (or anything in it) brings its step to the screen, which activates it.
  document.querySelectorAll('.step .card').forEach((c) => c.addEventListener('focusin', () => {
    const st = c.closest('.step');
    if (state.phase !== 'story' || st.classList.contains('active')) return;
    st.scrollIntoView({ block: window.innerWidth <= 640 ? 'end' : 'center' });
  }));
  // Phones: map keys in story cards start folded so the card stays short (tap "Map key" to open).
  if (window.innerWidth <= 640) document.querySelectorAll('.map-key').forEach((d) => { d.open = false; });
  if ('ResizeObserver' in window) {
    let t;
    const ro = new ResizeObserver((entries) => {
      if (!entries.some((e) => e.target.closest('.step')?.classList.contains('active'))) return;
      clearTimeout(t); t = setTimeout(refitStep, 120);
    });
    document.querySelectorAll('.step .card').forEach((c) => ro.observe(c));
    window.addEventListener('resize', () => { clearTimeout(t); t = setTimeout(refitStep, 200); });
  }
  const io = new IntersectionObserver((entries) => {
    if (state.phase !== 'story') return;
    // Entries can arrive batched and stale after a big jump (keyboard, Skip): activate the step that
    // is at the middle of the screen now, not whichever entry came last.
    if (!entries.some((e) => e.isIntersecting)) return;
    const mid = window.innerHeight / 2;
    const now = [...document.querySelectorAll('.step')].find((st) => { const r = st.getBoundingClientRect(); return r.top <= mid && r.bottom >= mid; });
    if (now) activateStep(now.dataset.step);
  }, { rootMargin: '-45% 0px -45% 0px', threshold: 0 });
  document.querySelectorAll('.step').forEach((s) => io.observe(s));
}

function computeAreaStats() {
  const area = state.storyArea;
  if (!area) return null;
  const [w, s, e, n] = areaBbox(area);
  // Inside the club polygon (bbox pre-check, then ray casting over every ring; holes count as outside).
  const polys = area.geometry.type === 'Polygon' ? [area.geometry.coordinates] : area.geometry.type === 'MultiPolygon' ? area.geometry.coordinates : [];
  const inRing = (c, ring) => {
    let inn = false;
    for (let i = 0, j = ring.length - 1; i < ring.length; j = i++) {
      const [xi, yi] = ring[i], [xj, yj] = ring[j];
      if ((yi > c[1]) !== (yj > c[1]) && c[0] < ((xj - xi) * (c[1] - yi)) / (yj - yi) + xi) inn = !inn;
    }
    return inn;
  };
  const inside = (c) => c[0] >= w && c[0] <= e && c[1] >= s && c[1] <= n
    && polys.some((rings) => inRing(c, rings[0]) && !rings.slice(1).some((h) => inRing(c, h)));
  // A block is split into pieces at tile edges, and which tiles are loaded depends on the screen.
  // Gather every piece of each block, then test ONE point per block: the centre of the union of
  // its pieces' extents (= the block's own extent), so the answer does not depend on tiling.
  const ext = new Map();
  for (const f of state.map.querySourceFeatures('roads', { sourceLayer: 'blocks' })) {
    const g = f.geometry;
    const lines = g.type === 'LineString' ? [g.coordinates] : g.type === 'MultiLineString' ? g.coordinates : [];
    let e = ext.get(f.properties.block_id);
    if (!e) { e = { b: [180, 90, -180, -90], p: f.properties }; ext.set(f.properties.block_id, e); }
    for (const l of lines) for (const c of l) { e.b[0] = Math.min(e.b[0], c[0]); e.b[1] = Math.min(e.b[1], c[1]); e.b[2] = Math.max(e.b[2], c[0]); e.b[3] = Math.max(e.b[3], c[1]); }
  }
  const blocks = [...ext.values()].filter((e) => e.b[0] <= e.b[2] && inside([(e.b[0] + e.b[2]) / 2, (e.b[1] + e.b[3]) / 2])).map((e) => e.p);
  const poles = state.poles.features.filter((f) => inside(f.geometry.coordinates)).length;
  return {
    blocks: blocks.length,
    flood: blocks.filter((p) => +p.flood_exp > 0).length,
    trees: blocks.filter((p) => +p.tree_pct >= 75).length,
    high: blocks.filter((p) => p.total_level === 'high').length,
    moderate: blocks.filter((p) => p.total_level === 'moderate').length,
    poles,
  };
}

function legendItems(items) {
  return items.map((i) => `<li><span class="sw-line" style="border-top-color:${i.color};border-top-width:${i.w || 4}px"></span>${esc(i.label)}</li>`).join('');
}

const routeSwatch = (color = ACCENT, label = 'Your way out') => `<li><span class="sw-route" style="--c:${color}"></span>${esc(label)}</li>`;
const homeSwatch = () => '<li><span class="sw-home"></span>Your home</li>';

function bearingWord(from, to) {
  const dx = (to[0] - from[0]) * Math.cos((from[1] * Math.PI) / 180);
  const dy = to[1] - from[1];
  const ang = (Math.atan2(dx, dy) * 180) / Math.PI;
  return ['north', 'northeast', 'east', 'southeast', 'south', 'southwest', 'west', 'northwest'][Math.round(((ang + 360) % 360) / 45) % 8];
}
function nearestLines() {
  const a = state.selected;
  if (!a) return [];
  const r = state.routes[a.route_id];
  // meta.distances.{gas,grocery,onramp} (pipeline) or meta.nearest_distance (fixtures) say how distances were measured.
  const howOf = (k) => (/network|by road|along the route/i.test(state.meta?.distances?.[k] || state.meta?.nearest_distance || '') ? 'by road' : 'straight line');
  const out = [];
  if (r && zeroRoute(r)) out.push({ kind: 'exit', tag: '→', title: `Freeway: ${r.exit}`, text: 'your home is right on it' });
  else if (r) out.push({ kind: 'exit', tag: '→', title: `Freeway: ${r.exit}`, text: `${dist(r.length_ft)} along your way out (highlighted), ${bearingWord([a.lon, a.lat], r.exit_lonlat || [a.lon, a.lat])} of home` });
  const n = a.nearest || {};
  if (n.onramp && !(r && r.exit === n.onramp.name)) out.push({ kind: 'onramp', tag: '→', title: `Nearest on-ramp: ${n.onramp.name}`, text: `${dist(n.onramp.dist_ft)} ${bearingWord([a.lon, a.lat], [n.onramp.lon, n.onramp.lat])} (${howOf('onramp')})` });
  if (n.gas) out.push({ kind: 'gas', tag: 'G', title: `Gas: ${n.gas.name}`, text: `${dist(n.gas.dist_ft)} ${bearingWord([a.lon, a.lat], [n.gas.lon, n.gas.lat])} (${howOf('gas')})` });
  if (n.grocery) out.push({ kind: 'grocery', tag: 'F', title: `Groceries: ${n.grocery.name}`, text: `${dist(n.grocery.dist_ft)} ${bearingWord([a.lon, a.lat], [n.grocery.lon, n.grocery.lat])} (${howOf('grocery')})` });
  return out;
}

function fillStoryText() {
  const a = state.selected;
  const area = state.storyArea;
  const areaName = areaShort(area);
  const rr = a && state.routes[a.route_id];
  const zero = zeroRoute(rr);
  const r = zero ? null : rr; // the home sits on the feeder: no route to describe
  const c = (r && r.counts) || null;
  const st = state.areaStats;
  const onFeeder = zero ? `Your home is right on ${exitPlain(rr.exit)}, so you are already at freeway access.` : '';

  // Intro
  $('s-intro-title').textContent = a ? a.label : areaName;
  $('s-intro-text').textContent = zero
    ? `Here is your home in ${areaName}, right on the ${exitShort(rr.exit)}. Scroll to see what you might find around it after a storm. Most storms leave most streets open; this is about knowing your street.`
    : a
    ? `Here is your home in ${areaName}. Scroll to follow your way out to the freeway after a storm, and what you might find along it. Most storms leave most streets open; this is about knowing your street.`
    : `Here is ${areaName}. Scroll to see how its streets connect to the freeways and what to watch for on them after a storm. For your own route out and counts along it, search your address.`;
  $('s-intro-search').hidden = !!a;

  // Roads
  $('s-roads-title').textContent = zero ? `On the ${exitShort(rr.exit)}` : a ? 'Your way out' : 'How the streets connect';
  $('s-buildings-title').textContent = a ? 'Your neighbors' : 'Neighbors';
  $('s-buildings-text').textContent = a
    ? 'These are the homes and buildings around you. After a storm, the people on your block are often the first help, and the fastest.'
    : `These are the homes and buildings in ${areaName}. After a storm, the people on a block are often the first help, and the fastest.`;
  $('s-roads-text').innerHTML = zero
    ? `${esc(onFeeder)} Darker, wider streets matter most for getting a whole neighborhood out: from side streets, to boulevards, to main roads and freeway access.`
    : r
    ? `Your way out runs <strong>${dist(r.length_ft)}</strong> to <strong>${esc(r.exit)}</strong>, shown in teal. Darker, wider streets matter most for getting a whole neighborhood out: from side streets, to boulevards, to main roads and freeway access.`
    : 'Darker, wider streets matter most for getting the neighborhood out to a freeway: from side streets, to boulevards, to main roads and freeway access. Search an address to see its route out.';
  $('s-roads-legend').innerHTML = legendItems([...CRIT].reverse().map((x) => ({ ...x, w: 2 + x.rank }))) +
    (r ? homeSwatch() + routeSwatch() : a ? homeSwatch() : '');

  // Flood
  const floodBits = state.have.flood ? ' The blue shapes are mapped flood zones (private preview).' : '';
  if (c) {
    const ft = c.flood_ft || {};
    const total = Object.values(ft).reduce((s, v) => s + (+v || 0), 0);
    if (c.flood_worst && total > 0) {
      $('s-flood-count').innerHTML = `${dist(total)} <small>of your route out</small>`;
      const worstFt = +ft[c.flood_worst] || total;
      const zone = FLOOD_WORDS[c.flood_worst] || 'a mapped flood zone';
      // Short parts in feet; when the worst part is most of the total, say so instead of repeating a rounded number.
      const part = worstFt >= total * 0.98 ? null
        : worstFt >= total * 0.75 ? `Most of it (about ${fmtInt(Math.round(worstFt / 10) * 10)} ft) is in ${zone}.`
        : `The highest-risk part, about ${fmtInt(Math.round(worstFt / 10) * 10)} ft, is in ${zone}.`;
      $('s-flood-text').textContent = (part
        ? `${dist(total)} of your way out runs through mapped flood zones. ${part}`
        : `About ${dist(total)} of your way out crosses ${zone}.`) +
        ` Blue streets are inside flood zones; darker blue means a higher-risk zone. Your way out is drawn in orange here.${floodBits}`;
      $('s-flood-advice').textContent = FLOOD_ADVICE[c.flood_worst] || FLOOD_ADVICE.Moderate;
    } else {
      $('s-flood-count').innerHTML = '0 ft <small>in mapped flood zones</small>';
      $('s-flood-text').textContent = `Your way out does not cross a mapped flood zone. Heavy rain can still pond on any street. Your way out is drawn in orange here.${floodBits}`;
      $('s-flood-advice').textContent = 'After heavy rain, check conditions first.';
    }
  } else if (zero) {
    $('s-flood-count').innerHTML = `<small>No street to drive before the freeway</small>`;
    $('s-flood-text').textContent = `${onFeeder} Blue streets nearby are inside mapped flood zones; darker blue means a higher-risk zone.${floodBits}`;
    $('s-flood-advice').textContent = 'After heavy rain, check conditions on the feeder first.';
  } else {
    $('s-flood-count').innerHTML = st ? `${plural(st.flood, 'street block')} <small>of ${fmtInt(st.blocks)} touch a flood zone</small>` : '';
    $('s-flood-text').textContent = `Blue streets in ${areaName} are inside mapped flood zones; darker blue means a higher-risk zone.${floodBits}`;
    $('s-flood-advice').textContent = 'Floodway: Turn Around, Don’t Drown. 100-year zone: find another way. 500-year or community flooding: check conditions first.';
  }

  const floodKey = [['Lighter blue: lower-risk zone', '#9ecae1'], ['Darker blue: higher-risk zone', '#2171b5'], ['Not in a flood zone', DIM]]
    .map(([label, color]) => ({ label, color, w: 4 }));
  $('s-flood-legend').innerHTML = legendItems(floodKey) + (r ? homeSwatch() + routeSwatch(ROUTE_FLOOD) : a ? homeSwatch() : '');

  // Poles
  const poleAdvice = 'Downed lines may be live. Stay well back and report them to CenterPoint.';
  if (c) {
    $('s-poles-count').innerHTML = `${fmtInt(c.poles)} <small>${c.poles === 1 ? 'power pole' : 'power poles'} within reach</small>`;
    $('s-poles-text').textContent = (c.poles ? `${plural(c.poles, 'power pole')} stand close enough to your way out to reach it if they lean or fall. ` : 'No mapped power poles stand within reach of your way out. ') + poleAdvice;
  } else if (zero) {
    $('s-poles-count').innerHTML = '<small>No street to drive before the freeway</small>';
    $('s-poles-text').textContent = `${onFeeder} ${poleAdvice}`;
  } else {
    $('s-poles-count').innerHTML = st ? `${fmtInt(st.poles)} <small>mapped power ${st.poles === 1 ? 'pole' : 'poles'}</small>` : '';
    $('s-poles-text').textContent = (st && st.poles
      ? `The dots are the ${plural(st.poles, 'mapped power pole')} in ${areaName}. `
      : `No power poles are mapped in ${areaName} yet, so this map cannot show them. `) + poleAdvice;
  }

  // Trees
  const treeHope = 'Neighbors with the right tools can often clear these quickly.';
  if (c) {
    $('s-trees-count').innerHTML = `${fmtInt(c.trees)} <small>${c.trees === 1 ? 'tree' : 'trees'} along your route out</small>`;
    $('s-trees-text').textContent = c.trees
      ? `${plural(c.trees, 'tree')} along your route out could fall in high winds. ${treeHope}`
      : 'No large trees are close enough to reach your way out. One less thing to watch for.';
  } else if (zero) {
    $('s-trees-count').innerHTML = '<small>No street to drive before the freeway</small>';
    $('s-trees-text').textContent = `${onFeeder} Trees along the feeder can still fall in high winds. ${treeHope}`;
  } else {
    $('s-trees-count').innerHTML = st ? `${plural(st.trees, 'street block')} <small>with many tall trees</small>` : '';
    $('s-trees-text').textContent = `Greener streets in ${areaName} have more tall trees close enough to reach the road in high winds. ${treeHope}`;
  }

  // Total
  const totalLegend = legendItems([...EXPO].reverse().map((x) => ({ ...x, label: `${x.label} exposure`, w: x.level === 'high' ? 6 : 4 })));
  $('s-total-legend').innerHTML = totalLegend + (r ? homeSwatch() + routeSwatch() : a ? homeSwatch() : '');
  let totalText = 'Putting trees, flood zones and poles together, each street gets a low, moderate or high exposure. Exposure means something is possible, not that it will happen; this map never marks a road closed.';
  if (r) {
    // Every block driven, including the partly driven first (and last) block.
    const feats = state.map.querySourceFeatures('roads', { sourceLayer: 'blocks', filter: ['in', ['get', 'block_id'], ['literal', routeBlockIds(r)]] });
    const seen = new Map(); for (const f of feats) seen.set(f.properties.block_id, f.properties.total_level);
    const hi = [...seen.values()].filter((l) => l === 'high').length;
    // Only state it once every block of the route is loaded (re-run on each step's 'idle').
    if (seen.size && seen.size === routeBlockIds(r).length) totalText = `${hi ? `${plural(hi, 'block')} of your way out ${hi === 1 ? 'has' : 'have'} high exposure.` : 'Your way out has no high-exposure blocks.'} ` + totalText;
  } else if (st && st.blocks) {
    totalText = `${plural(st.high, 'block')} of ${fmtInt(st.blocks)} in ${areaName} ${st.high === 1 ? 'has' : 'have'} high exposure. ` + totalText;
  }
  $('s-total-text').textContent = totalText;

  // Finale
  const lines = nearestLines();
  $('s-finale-list').innerHTML = lines.length
    ? lines.map((l) => `<li><span class="tag" style="background:${PLACE_COLORS[l.kind]}">${esc(l.tag)}</span><span><span class="nm">${esc(l.title)}</span><br><span class="ds">${esc(l.text)}</span></span></li>`).join('')
    : `<li><span class="tag" style="background:${ACCENT}">i</span><span>${esc(areaPlacesSentence(areaName))} <button type="button" class="link-btn" data-action="search">Search your address</button> to see the nearest ones and directions.</span></li>`;
}

/** Kinds of places drawn for a neighborhood (no home): only what lies in placesBbox(). */
function areaPlaceKinds() {
  const box = placesBbox();
  const ok = (c) => !box || (c[0] >= box[0] && c[0] <= box[2] && c[1] >= box[1] && c[1] <= box[3]);
  const kinds = new Set();
  if (state.onramps.features.some((f) => ok(f.geometry.coordinates))) kinds.add('onramp');
  for (const f of state.places.features) if (ok(f.geometry.coordinates)) kinds.add(f.properties.kind);
  return kinds;
}
function areaPlacesSentence(areaName) {
  const k = areaPlaceKinds();
  const names = [k.has('gas') && 'gas stations', k.has('grocery') && 'grocery stores', k.has('onramp') && 'freeway on-ramps'].filter(Boolean);
  const list = names.length > 1 ? `${names.slice(0, -1).join(', ')} and ${names.at(-1)}` : names[0];
  const missing = [!k.has('gas') && 'gas stations', !k.has('grocery') && 'grocery stores'].filter(Boolean);
  const cap = (t) => t.charAt(0).toUpperCase() + t.slice(1);
  return (list ? `${cap(list)} in and around ${areaName}.` : `No gas stations, grocery stores or on-ramps are mapped close to ${areaName}.`)
    + (list && missing.length ? ` No ${missing.join(' or ')} are mapped this close; the nearest may be farther out.` : '');
}

// ---------------------------------------------------------------- free mode
function setMode(mode) {
  state.mode = mode;
  $(mode === 'crit' ? 'mode-crit' : 'mode-exp').checked = true;
  setRoadPaint(mode);
  renderLegend();
  const url = new URL(location.href);
  if (mode === 'exposure') url.searchParams.set('mode', 'exposure'); else url.searchParams.delete('mode');
  history.replaceState(null, '', url);
}
function applyFreeLayers({ list = true } = {}) {
  const on = state.layersOn;
  setRouteStyle(state.selected ? 'solid' : 'off');
  setVis('buildings', on.buildings);
  setPoleZoom(false);
  setVis('poles', on.poles);
  setVis('flood-fill', on.flood && state.have.flood);
  setPoints(on.places ? (state.selected ? ['exit', 'nearest'] : ['allplaces']) : (state.selected ? ['exit'] : []));
  if (list) renderLayerList();
  renderLegend();
}
function renderLayerList() {
  const sr = state.selected && state.routes[state.selected.route_id];
  const hasRoute = !!sr && !zeroRoute(sr);
  const items = [
    ...(hasRoute ? [['route', 'Your way out']] : []),
    ...(state.have.buildings ? [['buildings', 'Buildings']] : []),
    ['poles', 'Power poles (zoom in)'],
    ['places', 'Gas, groceries, on-ramps'],
    ...(state.have.flood ? [['flood', 'Flood zones (private preview)']] : []),
  ];
  $('layer-list').innerHTML = items.map(([k, label]) => `<label><input type="checkbox" data-layer="${k}" ${state.layersOn[k] ? 'checked' : ''}> ${esc(label)}</label>`).join('');
  $('layer-list').onchange = ((e) => {
    const k = e.target.dataset.layer;
    if (!k) return;
    state.layersOn[k] = e.target.checked;
    applyFreeLayers({ list: false });
  });
}
function renderLegend() {
  let html;
  if (state.mode === 'crit') {
    html = `<h3>Criticality: importance for getting out</h3><ul>${legendItems([...CRIT].reverse().map((c) => ({ ...c, w: 2 + c.rank })))}</ul>`;
  } else {
    html = `<h3>Exposure: trees, flood zones, poles</h3><ul>${legendItems([...EXPO].reverse().map((c) => ({ ...c, label: `${c.label} exposure`, w: c.level === 'high' ? 6 : 4 })))}${legendItems([{ label: 'Not scored', color: NO_SCORE, w: 3 }])}</ul>` +
      '<p class="hint">Tap a street to see trees, flood and poles separately. Exposure is possible, not certain. This map never marks roads closed; it shows where to watch for hazards.</p>';
  }
  const on = state.layersOn;
  html += '<ul style="margin-top:8px">';
  if (state.selected) html += homeSwatch();
  const sr = state.selected && state.routes[state.selected.route_id];
  if (sr && !zeroRoute(sr) && on.route) html += routeSwatch();
  if (on.poles) html += '<li><span class="sw-dot"></span>Power pole: watch for</li>';
  if (on.places) html += placeSwatches(state.ptsKinds);
  if (state.have.flood && on.flood) html += FLOOD_ZONES.map((z) => `<li><span class="sw-fill" style="background:${z.color};opacity:.6"></span>${esc(z.label)}</li>`).join('');
  html += '</ul>';
  $('legend').innerHTML = html;
}
/** Legend dots for the place kinds actually drawn (never list a kind that is not on the map). */
function placeSwatches(kinds) {
  const k = kinds || new Set();
  return (k.has('gas') ? `<li><span class="sw-dot" style="--c:${PLACE_COLORS.gas}"></span>Gas</li>` : '')
    + (k.has('grocery') ? `<li><span class="sw-dot" style="--c:${PLACE_COLORS.grocery}"></span>Grocery</li>` : '')
    + (k.has('onramp') || k.has('exit') ? `<li><span class="sw-dot" style="--c:${ACCENT}"></span>Freeway on-ramp</li>` : '');
}
function fillRouteCard() {
  const a = state.selected;
  $('route-card').hidden = !a;
  if (!a) return;
  const area = state.areaById.get(a.area_id);
  const r = state.routes[a.route_id];
  $('route-address').textContent = a.label + (area ? ` · ${areaShort(area)}` : '');
  $('route-summary').innerHTML = zeroRoute(r)
    ? `Your home is right on <strong>${esc(exitPlain(r.exit))}</strong>: already at freeway access.`
    : r
    ? `<strong>${dist(r.length_ft)}</strong> to <strong>${esc(r.exit)}</strong> <span class="muted">(${plural(routeBlockCount(r), 'block')})</span>`
    : 'No route out is available for this address yet.';
  const c = r && !zeroRoute(r) && r.counts;
  $('route-watch').textContent = c
    ? `Watch for along the way: ${plural(c.trees, 'tree')}, ${plural(c.poles, 'power pole')}${c.flood_worst ? `, a ${c.flood_worst.toLowerCase()} flood zone` : ''}.`
    : '';
}
function setupAreaPicker() {
  const sel = $('area');
  for (const [kind, title] of [['civic_club', 'Civic clubs'], ['super_neighborhood', 'Super neighborhoods']]) {
    const feats = state.allAreas.features.filter((f) => f.properties.kind === kind)
      .sort((a, b) => (b.properties.built === true) - (a.properties.built === true) || a.properties.name.localeCompare(b.properties.name));
    if (!feats.length) continue;
    const og = document.createElement('optgroup');
    og.label = title;
    for (const f of feats) {
      const o = document.createElement('option');
      o.value = f.properties.area_id;
      o.textContent = f.properties.name + (f.properties.built ? '' : ' (no scores yet)');
      og.appendChild(o);
    }
    sel.appendChild(og);
  }
  sel.addEventListener('change', () => {
    const f = state.areaById.get(sel.value);
    if (!f) { showAreaOutline(''); return; }
    showAreaOutline(sel.value);
    if (!state.selected) { state.storyArea = f; applyFreeLayers(); }
    fit(areaBbox(f), { maxZoom: 16 });
    if (!f.properties.built) toast(`${f.properties.name}: no scored streets here yet.`);
  });
}

// ---------------------------------------------------------------- popups
function levelPill(level) {
  const l = String(level || '').toLowerCase();
  const known = EXPO.find((e) => e.level === l);
  return known ? `<span class="pill pill-${l}">${known.label} exposure</span>` : '<span class="pill pill-none">Not scored</span>';
}
const bar = (pct) => `<span class="bar" aria-hidden="true"><i style="width:${Math.max(0, Math.min(100, +pct || 0))}%"></i></span>`;
function blockPopupHTML(p) {
  const name = p.name ? esc(p.name) : 'Unnamed street';
  const len = p.length_ft != null ? `${fmtInt(p.length_ft)} ft block` : '';
  const crit = p.crit_label ? `${esc(p.crit_label)} (criticality ${esc(p.crit_rank)} of 5)` : '';
  const pct = (v) => (v == null ? '–' : ordinal(v));
  return `<div class="pop">
    <h3>${name}</h3>
    <p class="muted">${[crit, len].filter(Boolean).join(' · ')}</p>
    <div>${levelPill(p.total_level)} ${p.total_pct != null ? `<span class="muted">${pct(p.total_pct)} percentile</span>` : ''}</div>
    <table>
      <thead><tr><th>Watch for</th><th class="num">Amount</th><th class="num">Percentile</th></tr></thead>
      <tbody>
        <tr><td>Trees that can reach</td><td class="num">${fmtNum(p.tree_exp)} /100 ft</td><td class="num">${pct(p.tree_pct)}${bar(p.tree_pct)}</td></tr>
        <tr><td>Flood zones</td><td class="num">${fmtNum(p.flood_exp, 2)} of 3</td><td class="num">${pct(p.flood_pct)}${bar(p.flood_pct)}</td></tr>
        <tr><td>Power poles</td><td class="num">${fmtNum(p.pole_exp)} /100 ft</td><td class="num">${pct(p.pole_pct)}${bar(p.pole_pct)}</td></tr>
      </tbody>
    </table>
    ${+p.on_route === 1 ? '<p class="foot">Part of at least one home’s way out.</p>' : ''}
    <p class="foot">Percentile: share of scored blocks with less exposure. Weights: trees 45%, flood 45%, poles 10%. Possible, not certain.</p>
  </div>`;
}

// ---------------------------------------------------------------- info
// Dates in meta.json come in several shapes: ISO strings, plain YYYY-MM-DD inside text, and
// (from ArcGIS) epoch milliseconds as numbers or numeric strings. Format all of them defensively.
const DATE_FMT = { year: 'numeric', month: 'long', day: 'numeric' };
function plausible(d) { const y = d.getUTCFullYear(); return !Number.isNaN(d.getTime()) && y >= 1990 && y <= new Date().getUTCFullYear() + 1; }
function fmtEpoch(n) {
  const d = new Date(n > 1e11 ? n : n * 1000);
  return plausible(d) ? d.toLocaleDateString('en-US', { ...DATE_FMT, timeZone: 'UTC' }) : 'date unavailable';
}
function fmtTimestamp(v) {
  if (v == null || v === '') return '';
  if (typeof v === 'number' || /^\d{9,13}(\.\d+)?$/.test(String(v).trim())) return fmtEpoch(+v);
  const str = String(v);
  const iso = str.match(/^\d{4}-\d{2}-\d{2}T[\d:.]+(Z|[+-]\d{2}:?\d{2})?/);
  if (iso) {
    const d = new Date(iso[0]);
    if (plausible(d)) return d.toLocaleString('en-US', { ...DATE_FMT, hour: 'numeric', minute: '2-digit', timeZone: 'America/Chicago', timeZoneName: 'short' }) + str.slice(iso[0].length);
  }
  return fmtDateText(str);
}
function fmtDateText(v) {
  if (v == null) return '';
  if (typeof v === 'number') return fmtEpoch(v);
  return String(v)
    .replace(/\b\d{12,13}(\.\d+)?\b/g, (m) => fmtEpoch(+m))
    .replace(/\b(\d{4})-(\d{2})-(\d{2})\b(?![.\d])/g, (m, y, mo, d) => {
      const dt = new Date(Date.UTC(+y, +mo - 1, +d));
      return plausible(dt) ? dt.toLocaleDateString('en-US', { ...DATE_FMT, timeZone: 'UTC' }) : m;
    });
}
function fillInfo() {
  const m = state.meta;
  const built = m ? [m.built_at && `Built ${fmtTimestamp(m.built_at)}`, m.scoring_extent && `Scoring extent: ${m.scoring_extent}`].filter(Boolean).join(' · ') : 'Data details not available.';
  $('info-built').textContent = built + (state.fixture ? ' · Showing FIXTURE data (invented, for testing).' : '') + (m && m.note ? ` · ${m.note}` : '');
  const srcs = (m && m.sources) || [];
  $('info-sources').innerHTML = srcs.map((s) => `<li>
      <div class="src-name">${s.url ? `<a href="${esc(s.url)}" target="_blank" rel="noopener">${esc(s.name)}</a>` : esc(s.name)}</div>
      <div class="src-meta">${[s.provider, s.date != null && s.date !== '' && `Date: ${fmtDateText(s.date)}`, s.license && `License: ${s.license}`].filter(Boolean).map(esc).join(' · ')}</div>
      ${s.note ? `<div class="src-meta">${esc(s.note)}</div>` : ''}
    </li>`).join('') || '<li class="muted">No source list in meta.json.</li>';
}

// ---------------------------------------------------------------- PDF field map
let restoreAfterPrint = null;
function prepareExport() {
  const map = state.map;
  const prev = { paint: state.paint, center: map.getCenter(), zoom: map.getZoom(), poles: map.getLayoutProperty('poles', 'visibility'),
    flood: map.getLayer('flood-fill') ? map.getLayoutProperty('flood-fill', 'visibility') : 'none' };
  setRoadPaint('exposure');
  setRouteStyle(state.selected ? 'solid' : 'off');
  setVis('poles', false);
  setVis('flood-fill', false); // the PDF is meant to be shared: never put private flood polygons in it
  state.exporting = true; // full exit name on the printed map, also from a phone
  setPoints(state.selected ? ['exit', 'nearest'] : ['allplaces']);
  state.exporting = false;
  // Render the snapshot on a smaller, page-shaped canvas at 3x pixel ratio with larger labels,
  // so the printed labels are legible (about 8-9 pt on Letter paper).
  const prevRatio = map.getPixelRatio();
  document.body.classList.add('exporting');
  map.resize();
  map.setPixelRatio(3);
  if (map.getLayer('pts-label')) { for (const id of ['pts-label', 'exit-label']) map.setLayoutProperty(id, 'text-size', 16); map.setLayoutProperty('home-label', 'text-size', 17); }
  // Fit what is drawn: home, route and nearest places; or, with no home, the places box. Wide side
  // padding keeps every label (they sit beside their point) inside the snapshot.
  const box = state.selected ? nearestBbox() : (state.storyArea ? placesBbox() : null);
  if (box) {
    const [w, s, e, n] = box;
    map.fitBounds([[w - 0.0004, s - 0.0004], [e + 0.0004, n + 0.0004]], { padding: { top: 46, bottom: 46, left: 175, right: 175 }, maxZoom: 16.5, duration: 0 });
  }
  const restore = () => {
    document.body.classList.remove('exporting');
    map.setPixelRatio(prevRatio);
    map.resize();
    if (map.getLayer('pts-label')) { for (const id of ['pts-label', 'exit-label']) map.setLayoutProperty(id, 'text-size', 12.5); map.setLayoutProperty('home-label', 'text-size', 14); }
    setRoadPaint(prev.paint);
    setVis('poles', prev.poles === 'visible');
    setVis('flood-fill', prev.flood === 'visible');
    if (state.phase === 'free') applyFreeLayers();
    else if (state.phase === 'story' && state.activeStep) { const st = state.activeStep; state.activeStep = null; activateStep(st); }
    map.jumpTo({ center: prev.center, zoom: prev.zoom });
  };
  restoreAfterPrint = null;
  const a = state.selected;
  $('print-sub').textContent = [a ? a.label : (state.storyArea ? areaShort(state.storyArea) : ''),
    'Roads colored by exposure (possible, not certain)', state.meta?.built_at ? `Data built ${fmtTimestamp(state.meta.built_at).replace(/,?( at)? \d{1,2}:\d{2}.*$/, '')}` : ''].filter(Boolean).join(' · ');
  const lines = nearestLines();
  $('print-directions').innerHTML = lines.length
    ? lines.map((l) => `<li><strong>${esc(l.title)}</strong>: ${esc(l.text)}</li>`).join('')
    : '<li>Search an address to add your way out and the nearest gas, groceries and on-ramp.</li>';
  const pr = a && state.routes[a.route_id];
  const c = pr && !zeroRoute(pr) ? pr.counts : null;
  if (c) {
    $('print-directions').insertAdjacentHTML('beforeend', `<li><strong>Watch for along your way out</strong>: ${plural(c.trees, 'tree')}, ${plural(c.poles, 'power pole')}${c.flood_worst ? `, and part of it is in ${FLOOD_WORDS[c.flood_worst]}. ${FLOOD_ADVICE[c.flood_worst]}` : '.'}</li>`);
  }
  $('print-legend').innerHTML = `<ul>${legendItems([...EXPO].reverse().map((x) => ({ ...x, label: `${x.label} exposure` })))}` +
    `${pr && !zeroRoute(pr) ? routeSwatch() : ''}${a ? homeSwatch() : ''}${placeSwatches(state.ptsKinds)}</ul>`;
  return new Promise((res) => map.once('idle', () => {
    try { $('print-map').src = map.getCanvas().toDataURL('image/png'); } catch (e) { console.warn('[print] snapshot failed', e); }
    restore();
    res();
  }));
}
async function exportPDF() {
  await prepareExport();
  window.print();
}
window.__prepareExport = prepareExport; // used by the automated render check
window.addEventListener('afterprint', () => { if (restoreAfterPrint) { restoreAfterPrint(); restoreAfterPrint = null; } });

// ---------------------------------------------------------------- misc
let toastTimer;
function toast(msg, ms = 4500) {
  const t = $('toast');
  t.textContent = msg; t.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { t.hidden = true; }, ms);
}
function pilotArea() {
  const f = state.areas.features;
  return f.find((x) => x.properties.built && x.properties.kind === 'civic_club' && PILOT_NAME.test(x.properties.name))
    || f.find((x) => x.properties.built && x.properties.kind === 'civic_club') || f.find((x) => x.properties.built);
}
function setupPanelToggle() {
  const btn = $('panel-toggle');
  const panel = $('panel');
  btn.addEventListener('click', () => {
    const collapsed = !panel.classList.contains('collapsed');
    panel.classList.toggle('collapsed', collapsed);
    btn.setAttribute('aria-expanded', String(!collapsed));
    btn.querySelector('.sr-only').textContent = collapsed ? 'Show panel' : 'Hide panel';
  });
}

// ---------------------------------------------------------------- main
async function main() {
  const protocol = new pmtiles.Protocol();
  maplibregl.addProtocol('pmtiles', protocol.tile);

  const [style] = await Promise.all([loadBasemapStyle(), loadData()]);
  $('fixture-banner').hidden = !state.fixture;
  fillInfo();
  if (state.addresses.length) $('search').placeholder = `Your address, e.g. ${state.addresses[Math.floor(state.addresses.length / 3)].label}`;

  const map = new maplibregl.Map({
    container: 'map', style, center: [-95.37, 29.76], zoom: 10.2, minZoom: 8, maxZoom: 18.5,
    attributionControl: { compact: true },
    canvasContextAttributes: { preserveDrawingBuffer: true }, // lets the PDF export snapshot the map
  });
  state.map = map;
  window.__map = map;
  window.__state = state; // read-only use by the automated render checks
  map.addControl(new maplibregl.NavigationControl({ showCompass: false }), 'top-right');
  map.addControl(new maplibregl.ScaleControl({ unit: 'imperial' }), 'bottom-left');
  // Keep the compact attribution folded on phones (it would cover the bottom-center button).
  // Keep the compact attribution folded to its (i) button so it never sits under the bottom-center button.
  const foldAttrib = () => document.querySelector('.maplibregl-ctrl-attrib')?.classList.remove('maplibregl-compact-show');
  map.on('resize', () => setTimeout(foldAttrib, 0));
  map.on('error', (e) => {
    const sid = e.sourceId || e.source?.id;
    const ours = ['roads', 'poles', 'pts', 'areas', 'all-areas', 'buildings'].includes(sid);
    (ours ? console.error : console.warn)(`[map${sid ? ':' + sid : ''}]`, e.error?.message || e.error || e);
  });
  await new Promise((res) => (map.loaded() ? res() : map.once('load', res)));
  addLayers(map);
  foldAttrib();
  map.once('idle', foldAttrib);

  // Wire UI
  setupSearch('search', 'search-list', (a) => startStoryForAddress(a));
  setupSearch('search2', 'search-list2', (a) => { selectAddress(a); applyFreeLayers(); fit(nearestBbox()); });
  setupAreaPicker();
  renderLayerList();
  setupPanelToggle();
  setupStoryObserver();
  document.querySelectorAll('input[name=mode]').forEach((r) => r.addEventListener('change', () => setMode(r.value)));
  $('browse-btn').addEventListener('click', enterBrowse);
  $('story').addEventListener('click', (e) => { if (e.target.closest('[data-action="search"]')) enterLanding(); });
  renderBuiltList();
  $('browse-built').addEventListener('click', (e) => { const b = e.target.closest('[data-area]'); if (b) startStoryForArea(b.dataset.area); });
  $('browse-back').addEventListener('click', enterLanding);
  $('explore-btn').addEventListener('click', enterFree);
  $('replay-btn').addEventListener('click', () => (state.selected || state.storyArea ? startStory() : enterLanding()));
  $('route-clear').addEventListener('click', () => {
    state.selected = null; setRouteFilter(null); fillRouteCard(); applyFreeLayers(); $('search2').value = '';
    const url = new URL(location.href); url.searchParams.delete('addr'); history.replaceState(null, '', url);
  });
  $('action-btn').addEventListener('click', () => {
    if (state.phase === 'free' || (state.phase === 'story' && state.activeStep === 'end')) exportPDF();
    else enterFree();
  });
  $('info-btn').addEventListener('click', () => { if (!$('info').open) $('info').showModal(); });
  $('info-close').addEventListener('click', () => $('info').close());
  $('info').addEventListener('click', (e) => { if (e.target === $('info')) $('info').close(); });

  // Browse map interactions
  let hoverId = null;
  map.on('mousemove', 'all-areas-fill', (e) => {
    if (state.phase !== 'browse') return;
    const f = e.features.find((x) => x.properties.built) || e.features[0];
    if (hoverId !== null) map.setFeatureState({ source: 'all-areas', id: hoverId }, { hover: false });
    hoverId = f.properties.area_id;
    map.setFeatureState({ source: 'all-areas', id: hoverId }, { hover: true });
    map.getCanvas().style.cursor = 'pointer';
    $('browse-hover').textContent = f.properties.name + (f.properties.built ? '' : ' (no scores yet)');
  });
  map.on('mouseleave', 'all-areas-fill', () => {
    if (hoverId !== null) map.setFeatureState({ source: 'all-areas', id: hoverId }, { hover: false });
    hoverId = null; map.getCanvas().style.cursor = ''; $('browse-hover').textContent = '';
  });

  const popup = new maplibregl.Popup({ closeButton: true, maxWidth: '360px' });
  map.on('click', (e) => {
    if (state.phase === 'browse') {
      const hits = map.queryRenderedFeatures(e.point, { layers: ['built-pts', 'all-areas-fill'] });
      const f = hits.find((x) => x.layer.id === 'built-pts') || hits.find((x) => x.properties.built === true || x.properties.built === 'true') || hits[0];
      if (f) startStoryForArea(f.properties.area_id);
      return;
    }
    if (state.phase === 'landing') return;
    const pole = map.getLayoutProperty('poles', 'visibility') === 'visible' && map.queryRenderedFeatures(e.point, { layers: ['poles'] })[0];
    if (pole) {
      const corner = pole.properties.corner === true || pole.properties.corner === 'true';
      popup.setLngLat(pole.geometry.coordinates).setHTML(`<div class="pop"><h3>Power pole</h3><p class="muted">${corner ? 'Corner pole · ' : ''}source: ${esc(pole.properties.source)}</p><p class="foot">Watch for: downed lines may be live. Stay well back and report them to CenterPoint. A pole never changes the route.</p></div>`).addTo(map);
      return;
    }
    const f = map.queryRenderedFeatures(e.point, { layers: ['roads-hit'] })[0];
    if (f) popup.setLngLat(e.lngLat).setHTML(blockPopupHTML(f.properties)).addTo(map);
  });
  for (const id of ['roads-hit', 'poles']) {
    map.on('mouseenter', id, () => { if (state.phase !== 'landing') map.getCanvas().style.cursor = 'pointer'; });
    map.on('mouseleave', id, () => { map.getCanvas().style.cursor = ''; });
  }

  // Initial phase from the URL: ?addr=<id>, ?area=<id>, ?view=free|browse; else the landing page.
  const view = params.get('view');
  const addr = params.get('addr') && state.addresses.find((x) => x.id === params.get('addr'));
  const areaParam = params.get('area') && state.areaById.get(params.get('area'));
  if (addr) selectAddress(addr);
  else if (areaParam) { state.storyArea = areaParam; showAreaOutline(areaParam.properties.area_id); }
  if (view === 'free') enterFree();
  else if (view === 'browse') enterBrowse();
  else if (addr) startStory();
  else if (areaParam && areaParam.properties.built) startStory();
  else { setPhase('landing'); setRoadPaint('crit'); setTimeout(() => $('search').focus(), 50); }

  if (!state.basemapOk) toast('Basemap unavailable: showing streets on a plain background.', 6000);
  if (!state.addresses.length) toast('Address list not available yet; browse the neighborhood map instead.', 6000);
  document.body.dataset.ready = '1';
}

main().catch((e) => {
  console.error('[app] failed to start:', e);
  toast('The map could not start. See the browser console for details.', 15000);
});

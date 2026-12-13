// Houston Post-Storm Route Planner: MapLibre GL JS app. Plain ES module, no build step.
// Flow (docs/redesign-plan.md): landing search -> scroll story (Starting point, route, flood, utility poles,
// trees, total exposure, fuel and food) -> free map with a segmented control. Data contract: docs/contract.md.
// Data comes from data/ (pipeline output) or fixtures/ (?fixtures=1, or when data/ is missing).
import * as maplibregl from './vendor/maplibre-gl.mjs';

const params = new URLSearchParams(location.search);
// Tiled data files end in this extension. The artifact preview build swaps it (web/tools/build_artifact_preview.py).
const TILE_PROBE_EXT = '.pmtiles';
const BASEMAP_STYLE = 'basemap/style.json';
const BASEMAP_TIMEOUT_MS = 8000;
const PILOT_NAME = /lindale/i;
const REDUCED_MOTION = matchMedia('(prefers-reduced-motion: reduce)').matches;
const COARSE_POINTER = matchMedia('(pointer: coarse)').matches;
const isPhone = () => window.innerWidth <= 640;

// ---------------------------------------------------------------- palette ("Drafting table")
// Checked for color-vision deficiencies with web/tools/check_colors.py (DECISIONS D86).
const PAPER = '#F4ECDD';
const COFFEE = '#3B2A20';
const PENCIL = '#8A8175';
const GLOW = '#F5D9A0';      // pale honey halo: apart from paper and from the ochre "moderate" streets (D119)
const CASING = '#6B6256';    // thin dark edge on colored streets: >= 3:1 on paper even for pale colors
const GROCERY = '#4F7A4A';
const QUIET = '#CFC2AB';      // streets when no hazard is shown
const DIM = '#DCD1BE';        // streets behind a hazard layer
const NO_SCORE = '#B9AE9C';
const HIER = [
  { rank: 1, label: 'Side streets (residential)', color: '#DCD2C2' },
  { rank: 2, label: 'Collector', color: '#B4A48D' },
  { rank: 3, label: 'Secondary road', color: '#8A7B66' },
  { rank: 4, label: 'Main road', color: '#5C4838' },
  { rank: 5, label: 'Freeway access', color: '#3B2A20' },
];
const EXPO = [
  { level: 'low', label: 'Low', color: '#9DB38A' },
  { level: 'moderate', label: 'Moderate', color: '#D9A62E' },
  { level: 'high', label: 'High', color: '#A6432D' },
];
const FLOOD_ZONES = [
  { zone: 'Extreme', color: '#732B5B', label: 'Floodway (extreme risk)' },
  { zone: 'High', color: '#D43125', label: '100-year zone (high risk)' },
  { zone: 'Moderate', color: '#DFC662', label: '500-year zone (moderate risk)' },
  { zone: 'Community', color: '#9C907C', label: 'Community flooding' },
];
const TREE_RAMP = [0, '#E3E6CF', 50, '#A9BE8C', 80, '#5E7D4A', 100, '#2F4A2A'];
const CANOPY = 'rgba(79,122,58,.45)';
const TREE_DOT = '#2F4A2A';
const POLE_DOT = '#D9A62E';
const FLOOD_ADVICE = {
  Extreme: 'Turn Around, Don’t Drown.',
  High: 'If water is on the road, find another way.',
  Moderate: 'Check conditions first.',
  Community: 'Check conditions first.',
};
const FLOOD_WORDS = {
  Extreme: 'a floodway (extreme-risk zone)',
  High: 'a 100-year (high-risk) flood zone',
  Moderate: 'a 500-year (moderate-risk) flood zone',
  Community: 'an area known for community flooding',
};
const ZONE_SHORT = { Extreme: 'the floodway', High: 'a 100-year zone', Moderate: 'a 500-year zone', Community: 'community flooding' };
const FONT_BOLD = ['Work Sans SemiBold'];

const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const fmtInt = (n) => Math.round(n).toLocaleString('en-US');
const fmtNum = (n, d = 1) => (n == null || Number.isNaN(+n) ? '–' : (+n).toFixed(d));
const ordinal = (n) => { const v = Math.round(n); const s = ['th', 'st', 'nd', 'rd']; const m = v % 100; return v + (s[(m - 20) % 10] || s[m] || s[0]); };
const plural = (n, one, many = one + 's') => `${fmtInt(n)} ${n === 1 ? one : many}`;
const dist = (ft) => (ft >= 0.2 * 5280 ? `${(ft / 5280).toFixed(1)} mi` : `${fmtInt(Math.round(ft / 10) * 10)} ft`);
const emptyFC = () => ({ type: 'FeatureCollection', features: [] });
const absUrl = (p) => new URL(p, location.href).href;

const state = {
  base: 'data/', fixture: false, meta: null,
  areas: null, areaById: new Map(),
  addresses: [], routes: {}, poles: null, places: null, routeTrees: null,
  have: { buildings: false, flood: false, floodPieces: false, canopy: false, basemap: true },
  phase: 'loading', mode: 'exposure', paint: 'quiet',
  selected: null, activeStep: null, map: null, camToken: 0,
  route: { ids: [], lines: [], complete: false, poles: emptyFC(), trees: emptyFC() },
  routePoles: null,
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
  if (s !== s.toUpperCase()) return s;
  return s.toLowerCase().split(/(\s+|\/|-)/).map((w, i) => {
    if (!w.trim() || w === '/' || w === '-') return w;
    if (i > 0 && SMALL_WORDS.has(w)) return w;
    if (/^(inc|llc)\.?,?$/.test(w)) return w.charAt(0).toUpperCase() + w.slice(1);
    if (/^[ivx]+$/.test(w) && w.length <= 4 && w !== 'vi') return w.toUpperCase();
    return w.replace(/(^|[.'(])([a-z])/g, (m, p, c) => p + c.toUpperCase());
  }).join('');
}
const areaShort = (f) => (f ? f.properties.name.replace(/\s+civic (club|association)(,?\s+inc\.?)?$/i, '') : 'your neighborhood');

async function loadData() {
  Object.assign(state, await pickDataSource());
  const b = state.base;
  const [meta, areas, addresses, routes, poles, places, routeTrees, routePoles, hasBuildings, hasFlood, hasPieces, hasCanopy] = await Promise.all([
    state.meta ? state.meta : getJSON(b + 'meta.json', { optional: true }),
    getJSON(b + 'areas.geojson', { optional: true }),
    getJSON(b + 'addresses.json', { optional: true }),
    getJSON(b + 'routes.json', { optional: true }),
    getJSON(b + 'poles.geojson', { optional: true }),
    getJSON(b + 'places.geojson', { optional: true }),
    getJSON(b + 'route_trees.geojson', { optional: true }),
    getJSON(b + 'route_poles.geojson', { optional: true }),
    exists(b + 'buildings' + TILE_PROBE_EXT),
    exists(b + 'flood' + TILE_PROBE_EXT),
    exists(b + 'flood_pieces' + TILE_PROBE_EXT),
    exists(b + 'canopy' + TILE_PROBE_EXT),
  ]);
  state.meta = meta;
  if (meta && meta.fixture) state.fixture = true;
  state.areas = areas || emptyFC();
  for (const f of state.areas.features) {
    if (f.properties.official === undefined) { f.properties.official = f.properties.name; f.properties.name = titleCase(f.properties.name); }
    state.areaById.set(f.properties.area_id, f);
  }
  state.addresses = (addresses && addresses.addresses) || [];
  for (const a of state.addresses) a._norm = normalize(a.label);
  state.routes = (routes && routes.routes) || {};
  state.poles = poles || emptyFC();
  state.places = places || emptyFC();
  state.routeTrees = routeTrees || emptyFC();
  state.routePoles = routePoles || emptyFC();
  Object.assign(state.have, { buildings: hasBuildings, flood: hasFlood, floodPieces: hasPieces, canopy: hasCanopy });
}
const tileUrl = (name) => 'pmtiles://' + absUrl(state.base + name + '.pmtiles');

// ---------------------------------------------------------------- basemap
// Our own style (web/basemap/style.json, from web/tools/make_basemap.py): OpenFreeMap vector tiles
// recolored to the palette, labels in self-hosted Work Sans glyphs. If the tiles are unreachable, keep
// only the paper background (the glyphs are local, so our own labels still work).
async function loadBasemapStyle() {
  const style = await getJSON(BASEMAP_STYLE);
  style.glyphs = absUrl('fonts/glyphs/') + '{fontstack}/{range}.pbf';
  const src = style.sources && style.sources.openmaptiles;
  const ctrl = new AbortController();
  const t = setTimeout(() => ctrl.abort(), BASEMAP_TIMEOUT_MS);
  try {
    const r = await fetch(src.url, { signal: ctrl.signal });
    if (!r.ok) throw new Error(`tiles ${r.status}`);
    await r.json();
  } catch (e) {
    console.warn('[basemap] tiles unavailable, using the plain paper background:', e.message || e);
    state.have.basemap = false;
    style.sources = {};
    delete style.sprite;
    style.layers = style.layers.filter((l) => l.type === 'background');
  } finally { clearTimeout(t); }
  return style;
}

// ---------------------------------------------------------------- icons
const ICONS = { house: 'icons/house.svg', pump: 'icons/pump.svg', basket: 'icons/basket.svg', arrow: 'icons/arrow.svg', offmap: 'icons/offmap.svg' };
async function loadIcons(map) {
  await Promise.all(Object.entries(ICONS).map(([name, url]) => new Promise((res) => {
    const img = new Image();
    img.onload = () => {
      const c = document.createElement('canvas');
      c.width = img.naturalWidth * 2; c.height = img.naturalHeight * 2;
      const ctx = c.getContext('2d');
      ctx.drawImage(img, 0, 0, c.width, c.height);
      map.addImage('rp-' + name, ctx.getImageData(0, 0, c.width, c.height), { pixelRatio: 2 }); // prefixed: the basemap sprite has its own 'arrow'
      res();
    };
    img.onerror = () => { console.warn('[icons] not loaded:', url); res(); };
    img.src = url;
  })));
  // A paper box behind the route-end text (icon-text-fit), so no street line shows between its words.
  const c = document.createElement('canvas');
  c.width = c.height = 32;
  const ctx = c.getContext('2d');
  ctx.fillStyle = PAPER;
  ctx.beginPath(); ctx.roundRect(1, 1, 30, 30, 9); ctx.fill();
  ctx.strokeStyle = 'rgba(59,42,32,0.35)'; ctx.lineWidth = 1.5; ctx.stroke();
  map.addImage('rp-box', ctx.getImageData(0, 0, 32, 32), { pixelRatio: 2, stretchX: [[10, 22]], stretchY: [[10, 22]] });
}

// ---------------------------------------------------------------- street paint
const num = (k, d = 0) => ['to-number', ['get', k], d];
const NONE = ['in', ['get', 'block_id'], ['literal', []]];
const onRoute = () => ['in', ['get', 'block_id'], ['literal', state.route.ids]];
function roadColor(paint) {
  switch (paint) {
    case 'hierarchy': { const e = ['match', num('crit_rank')]; for (const c of HIER) e.push(c.rank, c.color); e.push(NO_SCORE); return e; }
    case 'exposure': { const e = ['match', ['downcase', ['to-string', ['get', 'total_level']]]]; for (const c of EXPO) e.push(c.level, c.color); e.push(NO_SCORE); return e; }
    case 'trees': return ['interpolate', ['linear'], num('tree_pct'), ...TREE_RAMP];
    case 'flood': case 'poles': return DIM;
    default: return QUIET;
  }
}
function roadWidth(paint) {
  const zw = (lo, mid, hi) => ['interpolate', ['linear'], ['zoom'], 11, lo, 14, mid, 17, hi];
  if (paint === 'hierarchy') {
    const r = num('crit_rank', 1);
    return ['interpolate', ['linear'], ['zoom'],
      11, ['interpolate', ['linear'], r, 1, 0.5, 5, 2.4],
      14, ['interpolate', ['linear'], r, 1, 1.6, 5, 4.6],
      17, ['interpolate', ['linear'], r, 1, 4.5, 5, 10]];
  }
  // Route streets are drawn wider in the hazard color, so the hazard shows on both sides of the route line.
  const routeBoost = state.selected && ['exposure', 'trees'].includes(paint) ? onRoute() : false;
  const base = paint === 'quiet' || paint === 'flood' || paint === 'poles' ? zw(0.7, 2, 5) : zw(1, 3, 7);
  if (!routeBoost || !state.route.ids.length) return base;
  return boosted(routeBoost, [3, 8, 16], base);
}
/** Zoom curve [11, 14, 17] where features matching `cond` get `wide` widths (zoom must be the outer expression). */
function boosted(cond, wide, base) {
  const stops = base.slice(3);
  const out = ['interpolate', ['linear'], ['zoom']];
  for (let i = 0; i < stops.length; i += 2) out.push(stops[i], ['case', cond, wide[i / 2], stops[i + 1]]);
  return out;
}
/** Same width expression, every output widened by k px (for the dark street edges). */
function plus(e, k) {
  if (typeof e === 'number') return e + k;
  if (!Array.isArray(e)) return e;
  if (e[0] === 'interpolate') return [...e.slice(0, 3), ...e.slice(3).map((v, i) => (i % 2 ? plus(v, k) : v))];
  if (e[0] === 'case') return ['case', ...e.slice(1).map((v, i, a) => (i % 2 || i === a.length - 1 ? plus(v, k) : v))];
  return e;
}
const EDGED = new Set(['exposure', 'trees']);
function setRoadPaint(paint) {
  const map = state.map;
  state.paint = paint;
  if (!map.getLayer('roads')) return;
  map.setPaintProperty('roads', 'line-color', roadColor(paint));
  map.setPaintProperty('roads', 'line-width', roadWidth(paint));
  const zw0 = (lo, mid, hi) => ['interpolate', ['linear'], ['zoom'], 11, lo, 14, mid, 17, hi];
  map.setPaintProperty('roads-casing', 'line-color', EDGED.has(paint) ? CASING : PAPER);
  map.setPaintProperty('roads-casing', 'line-opacity', EDGED.has(paint) ? ['interpolate', ['linear'], ['zoom'], 12, 0.25, 14, 0.6, 15.5, 0.9] : 0.85);
  map.setPaintProperty('roads-casing', 'line-width', EDGED.has(paint) ? plus(roadWidth(paint), 1.4) : zw0(1.4, 4, 10));
  // Overlays that belong to a hazard.
  setVis('flood-fill', paint === 'flood');
  setVis('flood-pieces', paint === 'flood');
  // Trees: full canopy. 3D story views (state.drape): the canopy as a subtle green drape over the ground.
  setVis('canopy', paint === 'trees' || state.drape);
  if (map.getLayer('canopy')) map.setPaintProperty('canopy', 'raster-opacity', paint === 'trees' ? 0.6 : 0.32);
  setVis('route-trees', paint === 'trees' && !!state.selected);
  setVis('poles-all', paint === 'poles');
  setVis('poles-route', paint === 'poles' && !!state.selected);
  setVis('flood-pieces-casing', paint === 'flood');
  if (map.getLayer('flood-pieces')) {
    const zw = (lo, mid, hi) => ['interpolate', ['linear'], ['zoom'], 11, lo, 14, mid, 17, hi];
    const w = state.selected && state.route.ids.length
      ? boosted(['in', ['get', 'block_id'], ['literal', state.route.ids]], [3, 8, 16], zw(1.2, 3.4, 8)) : zw(1.2, 3.4, 8);
    map.setPaintProperty('flood-pieces', 'line-width', w);
    map.setPaintProperty('flood-pieces-casing', 'line-width', plus(w, 1.4));
  }
}

// ---------------------------------------------------------------- layers
function firstSymbolLayer(map) {
  const l = (map.getStyle().layers || []).find((x) => x.type === 'symbol');
  return l ? l.id : undefined;
}
function setVis(id, on) {
  const map = state.map;
  if (map && map.getLayer(id)) map.setLayoutProperty(id, 'visibility', on ? 'visible' : 'none');
}
/** Is a layer drawn at the current zoom? (scale-aware legends list only these) */
function layerShown(id) {
  const map = state.map;
  const l = map && map.getLayer(id);
  if (!l || map.getLayoutProperty(id, 'visibility') === 'none') return false;
  const z = map.getZoom();
  return z >= (l.minzoom ?? 0) && z < (l.maxzoom ?? 24);
}

function addLayers(map) {
  const before = firstSymbolLayer(map);
  const hidden = { visibility: 'none' };
  const zw = (lo, mid, hi) => ['interpolate', ['linear'], ['zoom'], 11, lo, 14, mid, 17, hi];
  const rl = { 'line-cap': 'round', 'line-join': 'round' };

  if (state.have.canopy) {
    map.addSource('canopy', { type: 'raster', url: tileUrl('canopy'), tileSize: 256, attribution: 'Tree canopy: Meta/WRI (CC BY 4.0)' });
    map.addLayer({ id: 'canopy', type: 'raster', source: 'canopy', minzoom: 12, layout: hidden,
      paint: { 'raster-opacity': 0.6, 'raster-resampling': 'linear', 'raster-fade-duration': 0 } }, before);
  }
  if (state.have.flood) {
    map.addSource('flood', { type: 'vector', url: tileUrl('flood'), attribution: 'Flood zones: HCFCD MAAPNext (terms pending)' });
    const fc = ['match', ['get', 'zone']];
    for (const z of FLOOD_ZONES) fc.push(z.zone, z.color);
    fc.push('#DFC662');
    map.addLayer({ id: 'flood-fill', type: 'fill', source: 'flood', 'source-layer': 'flood', layout: hidden,
      paint: { 'fill-color': fc, 'fill-opacity': ['match', ['get', 'zone'], 'Moderate', 0.38, 'Extreme', 0.22, 0.28], 'fill-antialias': false } }, before);
  }

  map.addSource('areas', { type: 'geojson', data: state.areas });
  map.addLayer({ id: 'area-line', type: 'line', source: 'areas', filter: ['==', ['get', 'area_id'], ''],
    paint: { 'line-color': PENCIL, 'line-width': 1.6, 'line-dasharray': [3, 2], 'line-opacity': 0.8 } }, before);

  map.addSource('roads', { type: 'vector', url: tileUrl('roads'),
    attribution: 'Scores: Houston Post-Storm Route Planner (Overture Maps, City of Houston, Meta/WRI, HCFCD, Mapillary, OSM)' });
  map.addSource('leg', { type: 'geojson', data: emptyFC() });
  // Route glow: a soft pale-honey halo BELOW the street colors (D97, D119), so hazard colors stay readable on top of it.
  const glow = { 'line-color': GLOW, 'line-width': zw(12, 24, 42), 'line-blur': zw(2, 4, 7), 'line-opacity': 0.9 };
  map.addLayer({ id: 'route-glow', type: 'line', source: 'roads', 'source-layer': 'blocks', filter: NONE, layout: rl, paint: glow }, before);
  map.addLayer({ id: 'leg-glow', type: 'line', source: 'leg', layout: rl, paint: glow }, before);

  map.addLayer({ id: 'roads-casing', type: 'line', source: 'roads', 'source-layer': 'blocks', layout: rl,
    paint: { 'line-color': PAPER, 'line-opacity': 0.85, 'line-width': zw(1.4, 4, 10) } }, before);
  map.addLayer({ id: 'roads', type: 'line', source: 'roads', 'source-layer': 'blocks', layout: rl,
    paint: { 'line-color': roadColor('quiet'), 'line-width': roadWidth('quiet') } }, before);
  if (state.have.floodPieces) {
    map.addSource('flood-pieces', { type: 'vector', url: tileUrl('flood_pieces') });
    const pc = ['match', ['get', 'zone']];
    for (const z of FLOOD_ZONES) pc.push(z.zone, z.color);
    pc.push(DIM);
    map.addLayer({ id: 'flood-pieces-casing', type: 'line', source: 'flood-pieces', 'source-layer': 'flood_pieces', layout: { ...rl, visibility: 'none' },
      paint: { 'line-color': CASING, 'line-width': zw(2.6, 4.8, 9.4) } }, before);
    map.addLayer({ id: 'flood-pieces', type: 'line', source: 'flood-pieces', 'source-layer': 'flood_pieces', layout: { ...rl, visibility: 'none' },
      paint: { 'line-color': pc, 'line-width': zw(1.2, 3.4, 8) } }, before);
  }
  map.addLayer({ id: 'roads-hit', type: 'line', source: 'roads', 'source-layer': 'blocks',
    paint: { 'line-color': '#000', 'line-opacity': 0, 'line-width': 14 } }, before);

  // Route line: 3 px coffee on top of everything street-shaped.
  const line = { 'line-color': COFFEE, 'line-width': ['interpolate', ['linear'], ['zoom'], 11, 2, 14, 3, 17, 4] };
  map.addLayer({ id: 'route-line', type: 'line', source: 'roads', 'source-layer': 'blocks', filter: NONE, layout: rl, paint: line }, before);
  map.addLayer({ id: 'leg-line', type: 'line', source: 'leg', layout: rl, paint: line }, before);

  if (state.have.buildings) {
    // 3D buildings in paper tones: height_m (pipeline: Overture height, else floors x 3.5 m, else 6 m).
    map.addSource('buildings', { type: 'vector', url: tileUrl('buildings') });
    const h = ['to-number', ['coalesce', ['get', 'height_m'], ['get', 'height'], 6], 6];
    map.addLayer({ id: 'buildings-3d', type: 'fill-extrusion', source: 'buildings', 'source-layer': 'buildings', minzoom: 14,
      paint: { 'fill-extrusion-color': ['interpolate', ['linear'], h, 3, '#EDE3D1', 12, '#E2D5BE', 40, '#CDBDA2'],
        'fill-extrusion-height': h, 'fill-extrusion-base': 0,
        'fill-extrusion-opacity': ['interpolate', ['linear'], ['zoom'], 14, 0, 14.6, 0.88] } });
  }

  map.addSource('poles', { type: 'geojson', data: state.poles });
  map.addLayer({ id: 'poles-all', type: 'circle', source: 'poles', minzoom: 14, layout: hidden,
    paint: { 'circle-radius': ['interpolate', ['linear'], ['zoom'], 14, 1.6, 16, 2.6, 18, 4.5],
      'circle-color': PENCIL, 'circle-stroke-color': PAPER, 'circle-stroke-width': 0.8 } });
  map.addSource('route-poles', { type: 'geojson', data: emptyFC() });
  // Counted poles and trees sit UNDER the route line, so they never hide it.
  map.addLayer({ id: 'poles-route', type: 'circle', source: 'route-poles', layout: hidden,
    paint: { 'circle-radius': ['interpolate', ['linear'], ['zoom'], 12, 2.2, 15, 3.8, 18, 6.5],
      'circle-color': POLE_DOT, 'circle-stroke-color': COFFEE, 'circle-stroke-width': 1.2 } }, 'route-line');
  map.addSource('route-trees', { type: 'geojson', data: emptyFC() });
  map.addLayer({ id: 'route-trees', type: 'circle', source: 'route-trees', layout: hidden,
    paint: { 'circle-radius': ['interpolate', ['linear'], ['zoom'], 12, 2.2, 15, 3.8, 18, 6.5],
      'circle-color': TREE_DOT, 'circle-stroke-color': PAPER, 'circle-stroke-width': 1.2 } }, 'route-line');

  // Homes you can click (browse and free map): small coffee dots from zoom 14.5.
  map.addSource('homes', { type: 'geojson', data: { type: 'FeatureCollection', features: state.addresses.map((a) => ({
    type: 'Feature', properties: { id: a.id, label: a.label }, geometry: { type: 'Point', coordinates: [a.lon, a.lat] } })) } });
  map.addLayer({ id: 'homes', type: 'circle', source: 'homes', minzoom: 14.5, layout: hidden,
    paint: { 'circle-radius': ['interpolate', ['linear'], ['zoom'], 14.5, 2.6, 17, 5.5], 'circle-color': COFFEE,
      'circle-opacity': 0.75, 'circle-stroke-color': PAPER, 'circle-stroke-width': 1.2 } });

  // Points drawn in the canvas (so they also appear in the PDF): home, route end, gas, groceries.
  map.addSource('pts', { type: 'geojson', data: emptyFC() });
  const kind = (k) => ['==', ['get', 'kind'], k];
  // Place names in their own layer below the icons: MapLibre places upper layers first, so every name
  // gives way to every icon (house, route end, pumps, baskets) and to the route-end text (D122).
  const placeKinds = ['all', ['!', kind('home')], ['!', kind('exit')], ['!', kind('edge')]];
  map.addLayer({ id: 'pts-label', type: 'symbol', source: 'pts', filter: placeKinds,
    layout: { 'symbol-sort-key': ['get', 'prio'],
      'text-field': ['get', 'label'], 'text-font': FONT_BOLD, 'text-size': 12.5, 'text-max-width': isPhone() ? 9 : 12,
      'text-variable-anchor': isPhone() ? ['top', 'bottom', 'left', 'right', 'top-left', 'top-right', 'bottom-left', 'bottom-right']
        : ['left', 'right', 'top', 'bottom', 'top-left', 'top-right', 'bottom-left', 'bottom-right'],
      'text-radial-offset': 1.45, 'text-justify': 'auto', 'text-padding': 1 },
    paint: { 'text-color': COFFEE, 'text-halo-color': PAPER, 'text-halo-width': 3 } });
  map.addLayer({ id: 'pts-icon', type: 'symbol', source: 'pts', filter: placeKinds,
    layout: { 'icon-image': ['match', ['get', 'kind'], 'grocery', 'rp-basket', 'rp-pump'], 'icon-size': 0.8,
      'icon-pitch-alignment': 'viewport', 'icon-allow-overlap': true, 'symbol-sort-key': ['get', 'prio'] } });
  // Route end (circled arrow) and, in the PDF, supermarkets off the map (green pointer, D123).
  map.addLayer({ id: 'exit-icon', type: 'symbol', source: 'pts', filter: ['any', kind('exit'), kind('edge')],
    layout: { 'icon-image': ['match', ['get', 'kind'], 'edge', 'rp-offmap', 'rp-arrow'], 'icon-size': 0.95,
      'icon-rotate': ['coalesce', ['get', 'rot'], 0], 'icon-rotation-alignment': 'map',
      'icon-pitch-alignment': 'viewport', 'icon-allow-overlap': true } });
  // Their text sits in a paper box, on the side chosen in declutter() (fewest streets, icons and labels
  // under it, D121/D122); it always shows and is placed before the places, whose labels give way to it.
  map.addLayer({ id: 'exit-label', type: 'symbol', source: 'pts', filter: ['any', kind('exit'), kind('edge')],
    layout: { 'text-field': ['get', 'label'], 'text-font': FONT_BOLD, 'text-size': 12.5, 'text-allow-overlap': true, 'text-max-width': 30,
      'text-anchor': ['coalesce', ['get', 'anchor'], 'left'], 'text-offset': ['coalesce', ['get', 'off'], ['literal', [1.2, 0]]],
      'icon-image': 'rp-box', 'icon-text-fit': 'both', 'icon-text-fit-padding': [2, 5, 1, 5], 'icon-allow-overlap': true,
      'icon-pitch-alignment': 'viewport', 'text-pitch-alignment': 'viewport' },
    paint: { 'text-color': COFFEE } });
  map.addLayer({ id: 'home-icon', type: 'symbol', source: 'pts', filter: kind('home'),
    layout: { 'icon-image': 'rp-house', 'icon-size': 1, 'icon-allow-overlap': true, 'icon-anchor': 'bottom', 'icon-offset': [0, 4],
      'text-field': ['coalesce', ['get', 'hlabel'], 'Your home'], 'text-font': FONT_BOLD, 'text-max-width': 12, 'text-size': 14, 'text-allow-overlap': true,
      'text-anchor': ['coalesce', ['get', 'anchor'], 'top'], 'text-offset': ['coalesce', ['get', 'off'], ['literal', [0, 0.5]]] },
    paint: { 'text-color': COFFEE, 'text-halo-color': PAPER, 'text-halo-width': 3 } });
}

// ---------------------------------------------------------------- route geometry
const metres = (p, q) => Math.hypot((p[0] - q[0]) * 111_320 * Math.cos((p[1] * Math.PI) / 180), (p[1] - q[1]) * 110_570);
/** Whole blocks actually driven. Round-3 contract: the last element of `blocks` is the exit block
 *  (== exit_id), the destination, not driven road; the route stops at `exit_lonlat`. */
function drivenBlocks(r) {
  const b = [...((r && r.blocks) || [])];
  if (b.length && r.exit_id && b[b.length - 1] === r.exit_id) b.pop();
  return b;
}
const legHasLength = (r) => !!(r && Array.isArray(r.first_leg) && r.first_leg.length >= 2 && metres(r.first_leg[0], r.first_leg.at(-1)) > 1);
function routeBlockIds(r, { withEnds = true } = {}) {
  if (!r) return [];
  const ids = drivenBlocks(r);
  if (withEnds && r.first_block && legHasLength(r) && r.first_block !== r.exit_id && !ids.includes(r.first_block)) ids.unshift(r.first_block);
  return ids;
}
const routeBlockCount = (r) => routeBlockIds(r).length;
/** Home already on the feeder: no street to drive (empty blocks, first leg without length). */
const zeroRoute = (r) => !!r && !drivenBlocks(r).length && !legHasLength(r);
const exitShort = (name) => (String(name || '').match(/\(([^)]+)\)\s*$/) || [null, name])[1];
const exitPlain = (name) => { const m = String(name || '').match(/^(.*?)\s*\(([^)]+)\)\s*$/); return m ? `${m[1]}, the ${m[2]}` : name; };
/** Route-end label: "North Loop East Frontage Road (I-610 feeder)" -> "To I-610". */
const exitTo = (name) => `To ${String(exitShort(name) || '').replace(/\s+(feeder|frontage( road)?)$/i, '')}`;
const curRoute = () => (state.selected ? state.routes[state.selected.route_id] || null : null);

function setRoute(r) {
  const ids = r ? drivenBlocks(r) : [];
  state.route = { ids, lines: [], complete: !ids.length, poles: emptyFC(), trees: emptyFC() };
  const f = ids.length ? ['in', ['get', 'block_id'], ['literal', ids]] : NONE;
  for (const id of ['route-glow', 'route-line']) state.map.setFilter(id, f);
  const feats = [];
  const line = (coords) => feats.push({ type: 'Feature', properties: {}, geometry: { type: 'LineString', coordinates: coords } });
  if (r && !zeroRoute(r)) {
    const a = state.selected;
    const fl = legHasLength(r) ? r.first_leg : null;
    if (a && fl && metres([a.lon, a.lat], fl[0]) > 1) line([[a.lon, a.lat], fl[0]]);
    if (fl) line(fl);
  }
  state.map.getSource('leg')?.setData({ type: 'FeatureCollection', features: feats });
  // Exactly the counted trees and poles (pipeline route_trees / route_poles: `route_ids` lists).
  const rid = state.selected && r && !zeroRoute(r) ? state.selected.route_id : null;
  const onThis = (f) => { const p = f.properties; return (Array.isArray(p.route_ids) ? p.route_ids : [p.route_id]).includes(rid); };
  state.route.trees = { type: 'FeatureCollection', features: rid ? state.routeTrees.features.filter(onThis) : [] };
  state.route.poles = { type: 'FeatureCollection', features: rid ? state.routePoles.features.filter(onThis) : [] };
  state.map.getSource('route-trees')?.setData(state.route.trees);
  state.map.getSource('route-poles')?.setData(state.route.poles);
  refreshRouteGeometry();
}
/** Read the driven blocks' geometry from the loaded road tiles (framing, route-end arrow direction). */
function refreshRouteGeometry() {
  const r = curRoute();
  if (!r || state.route.complete && state.route.lines.length) return;
  const lines = [];
  if (legHasLength(r)) lines.push(r.first_leg);
  const found = new Set();
  if (state.route.ids.length && state.map.getSource('roads')) {
    for (const f of state.map.querySourceFeatures('roads', { sourceLayer: 'blocks', filter: ['in', ['get', 'block_id'], ['literal', state.route.ids]] })) {
      found.add(f.properties.block_id);
      const g = f.geometry;
      for (const l of g.type === 'LineString' ? [g.coordinates] : g.type === 'MultiLineString' ? g.coordinates : []) lines.push(l);
    }
  }
  state.route.lines = lines;
  state.route.complete = found.size >= state.route.ids.length;
}
// ---------------------------------------------------------------- points
function bearing(from, to) {
  const dx = (to[0] - from[0]) * Math.cos((from[1] * Math.PI) / 180), dy = to[1] - from[1];
  return ((Math.atan2(dx, dy) * 180) / Math.PI + 360) % 360;
}
function bearingWord(from, to) {
  return ['north', 'northeast', 'east', 'southeast', 'south', 'southwest', 'west', 'northwest'][Math.round(bearing(from, to) / 45) % 8];
}
/** Direction the route arrives at its end: last two points of the drawn route nearest the exit. */
function exitBearing(r) {
  const end = r.exit_lonlat;
  let best = null, bd = Infinity;
  for (const l of state.route.lines) for (let i = 0; i < l.length; i++) {
    const d = metres(l[i], end);
    if (d < bd && d > 3) { bd = d; best = l[i]; }
  }
  if (!best) best = state.selected ? [state.selected.lon, state.selected.lat] : end;
  return bearing(best, end);
}
const asList = (v) => (Array.isArray(v) ? v : v ? [v] : []);
function setPoints(kinds) {
  const a = state.selected;
  const feats = [];
  const add = (kind, c, props = {}) => feats.push({ type: 'Feature', properties: { kind, ...props }, geometry: { type: 'Point', coordinates: c } });
  const r = curRoute();
  const places = a && kinds.includes('nearest') && a.nearest
    ? [...asList(a.nearest.grocery).map((g) => ['grocery', g]), ...asList(a.nearest.gas).slice(0, 3).map((g) => ['gas', g])] : [];
  // A place right at the home (e.g. the home is the station's own address) is named in the home label
  // instead of drawing its icon on top of the house.
  const nextDoor = places.filter(([, g]) => metres([a.lon, a.lat], [g.lon, g.lat]) < 45);
  if (a) {
    const hp = homeLabelPlacement(a, r, places.filter((p) => !nextDoor.includes(p)).map(([, g]) => [g.lon, g.lat]));
    const k = state.iconScale || 1; // label offsets follow the house size (smaller in print)
    hp.off = hp.anchor === 'top' ? hp.off : hp.anchor === 'bottom' ? [0, -(0.5 + 2.4 * k)] : [hp.off[0] * (0.4 + 0.6 * k), hp.off[1] * k];
    add('home', [a.lon, a.lat], { prio: 0, hlabel: nextDoor.length ? `Your home\n(${nextDoor[0][1].name} next door)` : 'Your home',
      ...hp });
  }
  if (a && r && kinds.includes('exit') && Array.isArray(r.exit_lonlat) && !zeroRoute(r)) add('exit', r.exit_lonlat, { label: exitTo(r.exit).replace(/ /g, '\u00a0'), prio: 1, rot: exitBearing(r) });
  const far = new Set(state.printFar || []); // print only: supermarkets too far out to frame get an edge arrow (D120)
  places.forEach(([kind, g], i) => {
    if (nextDoor.includes(places[i])) return;
    if (far.has(g)) {
      const e = edgePoint([a.lon, a.lat], [g.lon, g.lat]);
      // "2nd Fiesta Mart" when a nearer store of the same name is on the map, so it is not read as its label.
      const twin = places.some(([k2, g2]) => k2 === 'grocery' && g2 !== g && !far.has(g2) && g2.name === g.name);
      const d = dist(g.dist_ft ?? metres([a.lon, a.lat], [g.lon, g.lat]) * 3.281).replace(/ /g, '\u00a0');
      if (e) add('edge', e.c, { label: `${twin ? '2nd ' : ''}${g.name}, ${d}`, prio: 1.5, rot: e.rot });
      return;
    }
    add(kind, [g.lon, g.lat], { label: g.name, prio: 2 + i });
  });
  // Same brand at (nearly) the same spot: draw one.
  const out = feats.filter((f, i) => !feats.slice(0, i).some((g) => g.properties.kind === f.properties.kind && metres(g.geometry.coordinates, f.geometry.coordinates) < 25));
  state.ptsArgs = kinds;
  declutter(out);
  state.map.getSource('pts').setData({ type: 'FeatureCollection', features: out });
  state.ptsKinds = new Set(out.map((f) => f.properties.kind));
}
/** Where the line from the home toward an off-map place leaves the view: the pointer sits at the map's
 *  very edge in the store's direction, and its bearing. */
function edgePoint(home, place) {
  const map = state.map, cv = map.getCanvas();
  const W = cv.clientWidth, H = cv.clientHeight, m = 14;
  const h = map.project(home), p = map.project(place);
  const dx = p.x - h.x, dy = p.y - h.y;
  let t = 1;
  if (dx > 0) t = Math.min(t, (W - m - h.x) / dx); else if (dx < 0) t = Math.min(t, (m - h.x) / dx);
  if (dy > 0) t = Math.min(t, (H - m - h.y) / dy); else if (dy < 0) t = Math.min(t, (m - h.y) / dy);
  if (!(t > 0)) return null;
  const ll = map.unproject([h.x + dx * t, h.y + dy * t]);
  return { c: [ll.lng, ll.lat], rot: (bearing(home, place) - map.getBearing() + 360) % 360 };
}
const iconSize = (id, d) => { const v = state.map.getLayoutProperty(id, 'icon-size'); return typeof v === 'number' ? v : d; };
const overlaps = (a, b) => !(a[2] <= b[0] || a[0] >= b[2] || a[3] <= b[1] || a[1] >= b[3]);
const circleHitsBox = (o, b) => Math.hypot(o.x - Math.max(b[0], Math.min(o.x, b[2])), o.y - Math.max(b[1], Math.min(o.y, b[3]))) < o.r;
/** Route-end (and off-map pointer) text: of eight sides of the icon, take the one whose text box covers
 *  the fewest drawn streets, icons and labels (the house's real footprint and the "Your home" box
 *  included) and stays on the map, clear of the story card; the box then becomes an obstacle (D121, D122). */
function placeEndLabel(f, at, r, placed) {
  const map = state.map, cv = map.getCanvas();
  const W = cv.clientWidth, H = cv.clientHeight;
  const pad = state.phase === 'story' && !state.exporting ? padding() : { top: 0, bottom: 0, left: 0, right: 0 };
  // Keep off the story card: left of the map on desktop, below it on the phone.
  const view = [pad.left > 100 ? pad.left - 40 : 0, 0, W, H - (pad.bottom > 150 ? pad.bottom - 30 : 0)];
  const fs = state.exporting ? 15 : 12.5;
  const tw = String(f.properties.label || '').length * fs * 0.6 + 10, th = fs * 1.2 + 3;
  const g = (r + 6) / fs, d = (r * 0.75 + 5) / fs;
  const cands = [['left', [g, 0]], ['right', [-g, 0]], ['top', [0, g]], ['bottom', [0, -g]],
    ['top-left', [d, d]], ['bottom-left', [d, -d]], ['top-right', [-d, d]], ['bottom-right', [-d, -d]]];
  const lineLayers = ['roads', 'route-line', 'leg-line', 'flood-pieces'].filter((id) => map.getLayer(id) && map.getLayoutProperty(id, 'visibility') !== 'none');
  let best = null;
  cands.forEach(([an, off], i) => {
    const ax = at.x + off[0] * fs, ay = at.y + off[1] * fs;
    const x0 = an.endsWith('left') ? ax : an.endsWith('right') ? ax - tw : ax - tw / 2;
    const y0 = an.startsWith('top') ? ay : an.startsWith('bottom') ? ay - th : ay - th / 2;
    const box = [x0 - 2, y0 - 2, x0 + tw + 2, y0 + th + 2];
    const outside = Math.max(0, view[0] - box[0]) + Math.max(0, box[2] - view[2]) + Math.max(0, view[1] - box[1]) + Math.max(0, box[3] - view[3]);
    const hits = placed.filter((o) => (o.box ? overlaps(o.box, box) : circleHitsBox(o, box))).length;
    let streets = 0;
    try { streets = new Set(map.queryRenderedFeatures([[box[0], box[1]], [box[2], box[3]]], { layers: lineLayers }).map((q) => q.properties?.block_id ?? q.layer.id)).size; } catch { /* layers not ready */ }
    const score = (outside > 0 ? 200 + outside : 0) + hits * 400 + streets * 6 + i * 0.5;
    if (!best || score < best.score) best = { score, an, off, box };
  });
  f.properties.anchor = best.an;
  f.properties.off = best.off;
  placed.push({ box: best.box });
}
/** Icons and labels never sit on each other. In screen space, at the current view: the house (its real
 *  footprint, drawn above its point) and its "Your home" box go first; then the route end and its text,
 *  then places by priority, each displaced just enough to clear everything placed before it.
 *  Re-run after every camera move. */
function declutter(feats) {
  const map = state.map;
  const sh = iconSize('home-icon', 1), sp = iconSize('pts-icon', 0.8), se = state.exporting ? 0.6 : iconSize('exit-icon', 0.95);
  const rad = { exit: 13 * se, edge: 13 * (state.exporting ? 0.95 : se), gas: 17 * sp, grocery: 16 * sp };
  const placed = [];
  const order = [...feats].sort((a, b) => (a.properties.prio ?? 9) - (b.properties.prio ?? 9));
  for (const f of order) {
    const kind = f.properties.kind;
    const p0 = map.project(f.geometry.coordinates);
    if (kind === 'home') {
      // House: drawn 40 px tall (x icon-size) with its bottom 4 px below the point; body x +-16.5, y -32..-1.
      placed.push({ box: [p0.x - 17 * sh, p0.y - 33 * sh, p0.x + 17 * sh, p0.y] });
      const fs = state.exporting ? 16 : 14;
      const lines = String(f.properties.hlabel || 'Your home').split('\n');
      const tw = Math.max(...lines.map((l) => l.length)) * fs * 0.58 + 6, th = fs * 1.2 * lines.length + 4;
      const [ox, oy] = (f.properties.off || [0, 0.5]).map((v) => v * fs);
      const ax = p0.x + ox, ay = p0.y + oy;
      const an = f.properties.anchor || 'top';
      const x0 = an === 'left' ? ax : an === 'right' ? ax - tw : ax - tw / 2;
      const y0 = an === 'top' ? ay : an === 'bottom' ? ay - th : ay - th / 2;
      placed.push({ box: [x0 - 3, y0 - 2, x0 + tw + 3, y0 + th + 2] });
      continue;
    }
    const r = rad[kind] || 13;
    const clear = (q) => placed.every((o) => (o.box
      ? Math.hypot(q.x - Math.max(o.box[0], Math.min(q.x, o.box[2])), q.y - Math.max(o.box[1], Math.min(q.y, o.box[3]))) >= r + 2
      : Math.hypot(o.x - q.x, o.y - q.y) >= o.r + r + 3));
    let best = p0;
    if (!clear(p0)) {
      best = null;
      for (let step = 1; step <= 10 && !best; step++) {
        for (let i = 0; i < 16; i++) {
          const ang = (i / 16) * 2 * Math.PI;
          const q = { x: p0.x + Math.cos(ang) * step * 6, y: p0.y + Math.sin(ang) * step * 6 };
          if (clear(q)) { best = q; break; }
        }
      }
      best ||= p0;
      const ll = map.unproject([best.x, best.y]);
      f.geometry = { type: 'Point', coordinates: [ll.lng, ll.lat] };
    }
    placed.push({ x: best.x, y: best.y, r });
    if (kind === 'exit' || kind === 'edge') placeEndLabel(f, best, r, placed);
  }
}
/** Put "Your home" on the side of the house that points away from the start of the route. */
function homeLabelPlacement(a, r, others = []) {
  const home = [a.lon, a.lat];
  const path = [home, ...(r && Array.isArray(r.first_leg) ? r.first_leg : []), ...(r && Array.isArray(r.exit_lonlat) ? [r.exit_lonlat] : [])];
  const dirs = [];
  let along = 0;
  for (let i = 1; i < path.length && along < 250; i++) {
    const seg = metres(path[i - 1], path[i]);
    for (const t of [0.25, 0.5, 0.75, 1]) {
      const p = [path[i - 1][0] + (path[i][0] - path[i - 1][0]) * t, path[i - 1][1] + (path[i][1] - path[i - 1][1]) * t];
      const dx = (p[0] - home[0]) * Math.cos((home[1] * Math.PI) / 180), dy = p[1] - home[1];
      const len = Math.hypot(dx, dy);
      if (len > 1e-7) dirs.push([dx / len, dy / len, 1 / (1 + (along + seg * t) / 60)]);
    }
    along += seg;
  }
  // Nearby places (gas, supermarkets) also push the label away, so it does not sit on a pump.
  for (const p of others) {
    const d = metres(home, p);
    if (d < 1 || d > 300) continue;
    const dx = (p[0] - home[0]) * Math.cos((home[1] * Math.PI) / 180), dy = p[1] - home[1];
    const len = Math.hypot(dx, dy);
    dirs.push([dx / len, dy / len, 1.5 / (1 + d / 60)]);
  }
  // The house icon sits above its point; labels go below it, or beside it.
  const cands = [['top', [0, -1], [0, 0.5]], ['left', [1, 0], [1.3, -1.1]], ['right', [-1, 0], [-1.3, -1.1]], ['bottom', [0, 1], [0, -2.9]]];
  let best = cands[0], bestScore = Infinity;
  for (const c of cands) {
    const score = dirs.reduce((acc, d) => acc + Math.max(0, d[0] * c[1][0] + d[1] * c[1][1]) * d[2], 0);
    if (score < bestScore - 1e-9) { best = c; bestScore = score; }
  }
  return { anchor: best[0], off: best[2] };
}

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
const unionBbox = (...bs) => { const v = bs.filter(Boolean); return v.length ? [Math.min(...v.map((b) => b[0])), Math.min(...v.map((b) => b[1])), Math.max(...v.map((b) => b[2])), Math.max(...v.map((b) => b[3]))] : null; };
function padding() {
  const W = window.innerWidth, H = window.innerHeight;
  if (state.phase === 'story') {
    const cardEl = document.querySelector('.step.active .card');
    if (isPhone()) {
      const stepPadBottom = cardEl ? parseFloat(getComputedStyle(cardEl.parentElement).paddingBottom) || 74 : 74;
      const cardH = cardEl ? cardEl.getBoundingClientRect().height : H * 0.45;
      const top = 60;
      let bottom = Math.round(cardH + stepPadBottom + 26);
      bottom = Math.min(bottom, H - top - 150);
      return { top, bottom, left: 28, right: 28 };
    }
    const card = cardEl?.getBoundingClientRect();
    return { top: 80, bottom: 90, left: Math.min((card ? card.right : 414) + 50, W * 0.5), right: Math.min(160, W * 0.12) };
  }
  if (state.phase === 'free') {
    const p = $('panel').getBoundingClientRect();
    return isPhone() ? { top: Math.min(p.bottom + 24, H * 0.6), bottom: 120, left: 50, right: 50 } : { top: 70, bottom: 110, left: p.right + 50, right: Math.min(160, W * 0.12) };
  }
  return isPhone() ? { top: 160, bottom: 60, left: 20, right: 20 } : { top: 140, bottom: 60, left: 380, right: 60 };
}
/** Fit a box with a pitch and bearing. Zoom is fitted flat, then eased out a little for steep pitches. */
function fitView(bbox, { maxZoom = 16.5, pitch = 0, bearing: br = 0, duration = 1200 } = {}) {
  if (!bbox) return;
  const map = state.map;
  const [w, s, e, n] = bbox;
  const pad = 0.0003;
  if (REDUCED_MOTION) { pitch = 0; br = 0; }
  let cam;
  try { cam = map.cameraForBounds([[w - pad, s - pad], [e + pad, n + pad]], { padding: padding(), maxZoom, bearing: br }); } catch { cam = null; }
  if (!cam) return;
  const zoom = cam.zoom - (pitch > 30 ? pitch / 110 : 0);
  map.easeTo({ center: cam.center, zoom, bearing: br, pitch, duration: REDUCED_MOTION ? 0 : duration, essential: true });
}
function routeBbox() {
  const a = state.selected;
  if (!a) return pilotBbox();
  const r = curRoute();
  const pts = [[a.lon, a.lat], ...state.route.lines.flat()];
  if (r && Array.isArray(r.exit_lonlat)) pts.push(r.exit_lonlat);
  return bboxOf(pts);
}
/** Home + route + places. print: the nearest supermarket always sets the frame; another one joins it only
 *  if it is within ~1 mile of that frame, otherwise it gets an arrow at the map edge pointing to it with
 *  its distance (state.printFar), so every supermarket listed is also drawn (D120). */
function nearestBbox({ print = false } = {}) {
  const a = state.selected;
  if (!a) return pilotBbox();
  const pts = [[a.lon, a.lat]];
  const r = curRoute();
  if (r && Array.isArray(r.exit_lonlat)) pts.push(r.exit_lonlat);
  const groc = asList(a.nearest?.grocery);
  for (const g of [...asList(a.nearest?.gas).slice(0, 3), ...groc.slice(0, print ? 1 : 2)]) pts.push([g.lon, g.lat]);
  let box = unionBbox(bboxOf(pts), routeBbox());
  if (print) {
    state.printFar = [];
    for (const g of groc.slice(1)) {
      const near = [Math.max(box[0], Math.min(g.lon, box[2])), Math.max(box[1], Math.min(g.lat, box[3]))];
      if (metres(near, [g.lon, g.lat]) <= 1609) box = unionBbox(box, [g.lon, g.lat, g.lon, g.lat]);
      else state.printFar.push(g);
    }
  }
  return box;
}
function pilotBbox() { const p = pilotArea(); return p ? areaBbox(p) : null; }
/** Starting point: a 60 degree view from the home toward the route end. */
function startCamera() {
  const a = state.selected;
  if (!a) return;
  const r = curRoute();
  const home = [a.lon, a.lat];
  const end = r && Array.isArray(r.exit_lonlat) && !zeroRoute(r) ? r.exit_lonlat : null;
  const br = end ? bearing(home, end) : 0;
  // A box from ~90 m behind the home to ~260 m ahead of it (toward the exit).
  const k = Math.cos((home[1] * Math.PI) / 180) * 111_320, m = 110_570;
  const dir = [Math.sin((br * Math.PI) / 180), Math.cos((br * Math.PI) / 180)];
  const at = (d, side = 0) => [home[0] + (dir[0] * d + dir[1] * side) / k, home[1] + (dir[1] * d - dir[0] * side) / m];
  fitView(bboxOf([at(-60, -70), at(-60, 70), at(200, -70), at(200, 70)]), { maxZoom: 17.6, pitch: 60, bearing: br, duration: 1500 });
}
const easeP = (opts) => new Promise((res) => { state.map.once('moveend', res); state.map.easeTo({ ...opts, essential: true }); });
/** Route summary: fly along the route from home to the exit, then show the whole route. */
async function flyAlong(token) {
  const a = state.selected;
  const r = curRoute();
  if (!a || !r || zeroRoute(r) || REDUCED_MOTION || !Array.isArray(r.exit_lonlat)) { fitView(routeBbox(), { pitch: 0 }); return; }
  const home = [a.lon, a.lat];
  const keys = [home];
  if (legHasLength(r)) keys.push(r.first_leg.at(-1));
  keys.push(r.exit_lonlat);
  const span = metres(home, r.exit_lonlat);
  const zoom = span > 900 ? 16.2 : 16.8;
  for (let i = 0; i < keys.length; i++) {
    const next = keys[Math.min(i + 1, keys.length - 1)];
    const br = i < keys.length - 1 ? bearing(keys[i], next) : bearing(keys[Math.max(0, i - 1)], keys[i]);
    const d = i ? metres(keys[i - 1], keys[i]) : 0;
    await easeP({ center: keys[i], zoom, pitch: 58, bearing: br, duration: i ? Math.min(3200, 900 + d * 4) : 1100, easing: (t) => t });
    if (token !== state.camToken) return;
  }
  fitView(routeBbox(), { pitch: isPhone() ? 25 : 40, bearing: bearing(home, r.exit_lonlat), maxZoom: 17, duration: 1400 });
}

// ---------------------------------------------------------------- search
const ABBR = { street: 'st', avenue: 'ave', boulevard: 'blvd', drive: 'dr', road: 'rd', lane: 'ln',
  court: 'ct', place: 'pl', parkway: 'pkwy', north: 'n', south: 's', east: 'e', west: 'w', circle: 'cir' };
const rawTokens = (s) => String(s || '').toLowerCase().replace(/[.,#]/g, ' ').split(/\s+/).filter(Boolean);
function normalize(s) { return rawTokens(s).map((t) => ABBR[t] || t).join(' '); }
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
function setUrl(fn) { const url = new URL(location.href); fn(url.searchParams); history.replaceState(null, '', url); }
function setPhase(phase) {
  state.phase = phase;
  state.drape = false;
  document.body.className = `phase-${phase}` + (phase === 'free' ? ' export-ready' : '');
  const map = state.map;
  $('landing').setAttribute('aria-hidden', String(phase !== 'landing'));
  $('landing').inert = phase !== 'landing';
  $('story').hidden = phase !== 'story';
  $('panel').hidden = phase !== 'free';
  // Story: the page scrolls, so the wheel scrolls the story instead of zooming the map.
  if (phase === 'story') { map.scrollZoom.disable(); if (COARSE_POINTER) map.dragPan.disable(); else map.dragPan.enable(); }
  else { map.scrollZoom.enable(); map.dragPan.enable(); }
  setVis('homes', phase === 'free');
  setUrl((p) => { if (phase === 'free') p.set('view', 'free'); else p.delete('view'); });
}

function enterLanding() {
  state.camToken++;
  state.selected = null;
  setRoute(null);
  setPoints([]);
  showAreaOutline('');
  setPhase('landing');
  setRoadPaint('quiet');
  window.scrollTo(0, 0);
  setUrl((p) => { p.delete('addr'); p.delete('mode'); });
  $('search').value = ''; $('search2').value = '';
  const pb = pilotBbox();
  state.map.easeTo({ center: pb ? [(pb[0] + pb[2]) / 2, (pb[1] + pb[3]) / 2] : [-95.365, 29.81], zoom: 13.2, pitch: 0, bearing: 0, duration: REDUCED_MOTION ? 0 : 800 });
  setTimeout(() => $('search').focus(), 50);
}
function showAreaOutline(areaId) { state.map.setFilter('area-line', ['==', ['get', 'area_id'], areaId || '']); }

function selectAddress(a) {
  state.selected = a;
  setUrl((p) => p.set('addr', a.id));
  setRoute(curRoute());
  const area = state.areaById.get(a.area_id);
  showAreaOutline(area ? area.properties.area_id : '');
  fillRouteCard();
}
function startStoryForAddress(a) { selectAddress(a); startStory(); }

function startStory() {
  setPhase('story');
  fillStoryText();
  window.scrollTo(0, 0);
  state.activeStep = null;
  activateStep('start');
  document.querySelector('.step[data-step="start"] .card').focus({ preventScroll: true });
  const jump = params.get('step');
  if (jump) { params.delete('step'); setTimeout(() => document.querySelector(`.step[data-step="${jump}"]`)?.scrollIntoView({ block: 'center' }), REDUCED_MOTION ? 0 : 1600); }
}

function enterFree() {
  state.camToken++;
  setPhase('free');
  window.scrollTo(0, 0);
  $('fixture-banner-2').hidden = !state.fixture;
  const m = params.get('mode');
  setMode(['exposure', 'flood', 'trees', 'poles', 'hierarchy'].includes(m) ? m : state.mode || 'exposure');
  if (isPhone() && !state.panelSeen && state.selected) $('panel-toggle').click(); // phones: fold the panel once a home is shown
  state.panelSeen = true;
  if (!state.selected) {
    const pilot = pilotArea();
    if (pilot) showAreaOutline(pilot.properties.area_id);
  }
  $('pick-hint').textContent = state.selected ? 'Click another home to plan its route out.' : 'Click a home to plan its route out.';
  setPoints(state.selected ? ['exit', 'nearest'] : []);
  if (state.selected) {
    $('search2').value = state.selected.label;
    fitView(nearestBbox(), { maxZoom: 16 });
    state.map.once('idle', () => { if (state.phase !== 'free') return; refreshRouteGeometry(); setPoints(['exit', 'nearest']); renderLegend(); });
  }
  else fitView(pilotBbox(), { maxZoom: 16 });
}

// ---------------------------------------------------------------- story
const FLAT = 10; // near-flat pitch for the hazard steps
const STEPS = {
  start: { paint: 'quiet', route: false, points: [], cam: startCamera, drape: true },
  route: { paint: 'quiet', route: true, points: ['exit'], cam: (tok) => flyAlong(tok), drape: true },
  flood: { paint: 'flood', route: true, points: ['exit'], cam: () => fitView(routeBbox(), { pitch: FLAT }) },
  poles: { paint: 'poles', route: true, points: ['exit'], cam: () => fitView(routeBbox(), { pitch: FLAT, maxZoom: 17 }) },
  trees: { paint: 'trees', route: true, points: ['exit'], cam: () => fitView(routeBbox(), { pitch: FLAT, maxZoom: 17 }) },
  total: { paint: 'exposure', route: true, points: ['exit'], cam: () => fitView(routeBbox(), { pitch: FLAT }) },
  finale: { paint: 'quiet', route: true, points: ['exit', 'nearest'], cam: () => fitView(nearestBbox(), { pitch: 0, maxZoom: 16 }) },
  end: { paint: 'quiet', route: true, points: ['exit', 'nearest'], cam: () => fitView(nearestBbox(), { pitch: 0, maxZoom: 16 }) },
};
function setRouteVisible(on) {
  const r = curRoute();
  const show = on && !!r && !zeroRoute(r);
  for (const id of ['route-glow', 'leg-glow', 'route-line', 'leg-line']) setVis(id, show);
}
function activateStep(name) {
  if (state.activeStep === name) return;
  state.activeStep = name;
  const cfg = STEPS[name];
  state.drape = !!cfg.drape;
  document.querySelectorAll('.step').forEach((s) => s.classList.toggle('active', s.dataset.step === name));
  setRoadPaint(cfg.paint);
  setRouteVisible(cfg.route);
  setPoints(cfg.points);
  document.body.classList.toggle('export-ready', name === 'end');
  const tok = ++state.camToken;
  cfg.cam(tok);
  state.map.once('idle', () => {
    if (state.phase !== 'story' || state.activeStep !== name) return;
    const had = state.route.complete && state.route.lines.length;
    refreshRouteGeometry();
    if (!had && state.route.complete) { setRoadPaint(cfg.paint); setPoints(cfg.points); }
    fillStoryText();
    renderStoryLegends();
  });
  renderStoryLegends();
}
function refitStep() {
  if (state.phase !== 'story' || !state.activeStep || state.activeStep === 'route') return;
  STEPS[state.activeStep].cam(++state.camToken);
}
function setupStoryObserver() {
  document.querySelectorAll('.step .card').forEach((c) => c.addEventListener('focusin', () => {
    const st = c.closest('.step');
    if (state.phase !== 'story' || st.classList.contains('active')) return;
    st.scrollIntoView({ block: isPhone() ? 'end' : 'center' });
  }));
  // Phones: map keys start folded so the card stays short. Opening one scrolls the card so the key's
  // first rows are in view (they were hidden below the card's fold until the reader scrolled).
  document.querySelectorAll('.map-key').forEach((d) => {
    if (isPhone()) d.open = false;
    d.addEventListener('toggle', () => {
      if (!d.open) return;
      const card = d.closest('.card');
      if (!card || card.scrollHeight <= card.clientHeight) return;
      const top = d.getBoundingClientRect().top - card.getBoundingClientRect().top + card.scrollTop - 8;
      card.scrollTo({ top, behavior: 'instant' });
    });
  });
  if ('ResizeObserver' in window) {
    let t;
    const ro = new ResizeObserver((entries) => {
      if (!isPhone() || !entries.some((e) => e.target.closest('.step')?.classList.contains('active'))) return;
      clearTimeout(t); t = setTimeout(refitStep, 150);
    });
    document.querySelectorAll('.step .card').forEach((c) => ro.observe(c));
    window.addEventListener('resize', () => { clearTimeout(t); t = setTimeout(refitStep, 200); });
  }
  const io = new IntersectionObserver((entries) => {
    if (state.phase !== 'story' || !entries.some((e) => e.isIntersecting)) return;
    const mid = window.innerHeight / 2;
    const now = [...document.querySelectorAll('.step')].find((st) => { const r = st.getBoundingClientRect(); return r.top <= mid && r.bottom >= mid; });
    if (now) activateStep(now.dataset.step);
  }, { rootMargin: '-45% 0px -45% 0px', threshold: 0 });
  document.querySelectorAll('.step').forEach((s) => io.observe(s));
}

// ---------------------------------------------------------------- legends (scale-aware)
const li = (sw, label) => `<li>${sw}${esc(label)}</li>`;
const swLine = (c, w = 4, edge = false) => `<span class="sw-line${edge ? ' edged' : ''}" style="border-top-color:${c};border-top-width:${w}px"></span>`;
const swDot = (c, s) => `<span class="sw-dot" style="--c:${c}${s ? `;--s:${s}` : ''}"></span>`;
const swFill = (c, o = 1) => `<span class="sw-fill" style="background:${c};opacity:${o}"></span>`;
const swIcon = (name) => `<span class="sw-icon"><img src="${ICONS[name]}" alt=""></span>`;
const swRoute = () => '<span class="sw-route"></span>';
/** Legend rows for what is drawn right now, at this zoom. */
function legendRows({ forPrint = false } = {}) {
  const rows = [];
  const p = state.paint;
  const vis = (id) => forPrint || layerShown(id);
  if (p === 'exposure') for (const x of [...EXPO].reverse()) rows.push(li(swLine(x.color, x.level === 'high' ? 6 : 4, true), `${x.label} exposure`));
  if (p === 'hierarchy') for (const x of [...HIER].reverse()) rows.push(li(swLine(x.color, 1 + x.rank), x.label));
  if (p === 'trees') {
    rows.push(li(swLine('#2F4A2A', 5, true), 'Street with many tall trees'), li(swLine('#A9BE8C', 3, true), 'Street with few trees'));
    if (vis('canopy')) rows.push(li(swFill(CANOPY), 'Tree canopy (taller is darker)'));
    if (vis('route-trees') && state.route.trees.features.length) rows.push(li(swDot(TREE_DOT), 'Tree counted along your route'));
  }
  if (p === 'flood' || (forPrint && state.have.flood)) {
    if (p === 'flood') for (const z of FLOOD_ZONES) rows.push(li(swLine(z.color, 5, true), `Street in a ${z.label.replace(/^Community flooding$/, 'community flooding area')}`.replace('in a Floodway', 'in the floodway')));
    if (forPrint) for (const z of FLOOD_ZONES) rows.push(li(swFill(z.color, 0.4), `Flood area: ${z.label}`));
    else if (vis('flood-fill')) rows.push(li(swFill(FLOOD_ZONES[1].color, 0.35), 'Shaded: flood zone area (color by zone)'));
    if (p === 'flood') rows.push(li(swLine(DIM, 3), 'Not in a flood zone'));
  }
  if (p === 'poles') {
    if (vis('poles-route') && state.route.poles.features.length) rows.push(li(swDot(POLE_DOT, COFFEE), 'Utility pole counted along your route'));
    if (vis('poles-all')) rows.push(li(swDot(PENCIL), 'Other utility pole'));
    else if (!forPrint) rows.push(`<li class="muted">${swDot(PENCIL)}Zoom in to see all utility poles</li>`);
  }
  if (forPrint && state.route.poles.features.length) rows.push(li(swDot(POLE_DOT, COFFEE), 'Utility pole counted along your route'));
  if (forPrint && state.have.canopy) rows.push(li(swFill(CANOPY), 'Tree canopy'));
  const r = curRoute();
  if (state.selected) rows.push(li(swIcon('house'), 'Your home'));
  if (r && !zeroRoute(r) && vis('route-line')) rows.push(li(swRoute(), 'Your route out'));
  const k = state.ptsKinds || new Set();
  if (k.has('exit')) rows.push(li(swIcon('arrow'), `${exitTo(r && r.exit)}: where your route meets the freeway`));
  if (k.has('gas')) rows.push(li(swIcon('pump'), 'Gas station'));
  if (k.has('grocery') || k.has('edge')) rows.push(li(swIcon('basket'), 'Supermarket'));
  if (k.has('edge')) rows.push(li(swIcon('offmap'), 'Supermarket off this map (pointer at the edge)'));
  if (!forPrint && vis('homes')) rows.push(li(swDot(COFFEE), 'Home: click to plan its route out'));
  return rows.join('');
}
function renderStoryLegends() {
  if (state.phase !== 'story') return;
  const name = state.activeStep;
  const el = $(`s-${name}-legend`);
  if (el) el.innerHTML = legendRows();
}
const MODE_TITLES = {
  exposure: 'Total exposure: flood zones, trees, utility poles',
  flood: 'Flood: streets by flood zone',
  trees: 'Trees: tall trees that can reach the street',
  poles: 'Utility poles',
  hierarchy: 'Road hierarchy: importance for getting out',
};
function renderLegend() {
  if (state.phase !== 'free') return;
  const hint = {
    exposure: 'Tap a street to see flood, trees and poles separately. Exposure is possible, not certain; this map never marks a road closed.',
    flood: 'Mapped flood zones from HCFCD MAAPNext. Darker red means higher risk. If water covers the road: Turn Around, Don’t Drown.',
    trees: 'Greener streets have more tall trees close enough to reach the road in high winds.',
    poles: 'From street-level imagery (Mapillary): power, phone or cable poles. Downed lines may be live; stay well back.',
    hierarchy: 'Darker, wider streets matter most for getting a whole neighborhood out to a freeway.',
  }[state.mode];
  $('legend').innerHTML = `<h3>${esc(MODE_TITLES[state.mode])}</h3><ul>${legendRows()}</ul><p class="hint">${esc(hint)}</p>`;
}

// ---------------------------------------------------------------- story text
function watchItems(c) {
  const ft = c.flood_ft || {};
  const total = Object.values(ft).reduce((s, v) => s + (+v || 0), 0);
  return [
    total > 0 ? `${dist(total)} in mapped flood zones${c.flood_worst ? `, at worst ${ZONE_SHORT[c.flood_worst] || 'a flood zone'}` : ''}` : 'No mapped flood zones',
    `${plural(c.poles, 'utility pole')} within reach`,
    `${plural(c.trees, 'tree')} that could reach the road`,
  ];
}
function fillStoryText() {
  const a = state.selected;
  if (!a) return;
  const area = state.areaById.get(a.area_id);
  const areaName = areaShort(area);
  const rr = curRoute();
  const zero = zeroRoute(rr);
  const r = zero ? null : rr;
  const c = (r && r.counts) || null;
  const onFeeder = zero ? `Your home is right on ${exitPlain(rr.exit)}, so you are already at freeway access.` : '';
  const noStreet = '<small>No street to drive before the freeway</small>';

  $('s-start-title').textContent = a.label;

  // Route summary
  $('s-route-title').textContent = zero ? `On the ${exitShort(rr.exit)}` : 'Your route out';
  $('s-route-text').innerHTML = zero
    ? esc(onFeeder)
    : r
    ? `Your route out of ${esc(areaName)} runs <strong>${dist(r.length_ft)}</strong> (${plural(routeBlockCount(r), 'block')}) to <strong>${esc(exitPlain(r.exit))}</strong>. Here is what to watch for along it:`
    : 'No route out is available for this address yet.';
  $('s-route-watch').innerHTML = c ? watchItems(c).map((t) => `<li>${esc(t)}</li>`).join('') : '';

  // Flood
  if (c) {
    const ft = c.flood_ft || {};
    const total = Object.values(ft).reduce((s, v) => s + (+v || 0), 0);
    if (c.flood_worst && total > 0) {
      $('s-flood-count').innerHTML = `${dist(total)} <small>of your route out</small>`;
      const worstFt = +ft[c.flood_worst] || total;
      const zone = FLOOD_WORDS[c.flood_worst] || 'a mapped flood zone';
      const part = worstFt >= total * 0.98 ? null
        : worstFt >= total * 0.75 ? `Most of it (about ${fmtInt(Math.round(worstFt / 10) * 10)} ft) is in ${zone}.`
        : `The highest-risk part, about ${fmtInt(Math.round(worstFt / 10) * 10)} ft, is in ${zone}.`;
      $('s-flood-text').textContent = (part || `All of it is in ${zone}.`)
        + ' Streets are colored by flood zone; the soft shading shows the zones themselves.';
      $('s-flood-advice').textContent = FLOOD_ADVICE[c.flood_worst] || FLOOD_ADVICE.Moderate;
    } else {
      $('s-flood-count').innerHTML = '0 ft <small>in mapped flood zones</small>';
      $('s-flood-text').textContent = 'Your route out does not cross a mapped flood zone. Heavy rain can still pond on any street.';
      $('s-flood-advice').textContent = 'After heavy rain, check conditions first.';
    }
  } else {
    $('s-flood-count').innerHTML = noStreet;
    $('s-flood-text').textContent = `${onFeeder} Streets nearby are colored by flood zone; the soft shading shows the zones themselves.`;
    $('s-flood-advice').textContent = 'After heavy rain, check conditions on the feeder first.';
  }

  // Utility poles
  if (c) {
    $('s-poles-count').innerHTML = `${fmtInt(c.poles)} <small>${c.poles === 1 ? 'utility pole' : 'utility poles'} within reach</small>`;
    $('s-poles-text').textContent = c.poles
      ? `${plural(c.poles, 'utility pole')} ${c.poles === 1 ? 'stands' : 'stand'} close enough to your route out to reach it if ${c.poles === 1 ? 'it leans or falls' : 'they lean or fall'}. They come from street-level photos, which cannot tell power poles from phone or cable poles.`
      : 'No mapped utility poles stand within reach of your route out.';
  } else {
    $('s-poles-count').innerHTML = noStreet;
    $('s-poles-text').textContent = onFeeder;
  }

  // Trees
  const treeHope = 'Neighbors with the right tools can often clear these quickly.';
  if (c) {
    $('s-trees-count').innerHTML = `${fmtInt(c.trees)} <small>${c.trees === 1 ? 'tree' : 'trees'} along your route out</small>`;
    $('s-trees-text').textContent = c.trees
      ? `${plural(c.trees, 'tall tree')} along your route out could reach the road if ${c.trees === 1 ? 'it falls' : 'they fall'} in high winds; each is a dot on the map. The green shading is the tree canopy. ${treeHope}`
      : 'No tall trees are close enough to reach your route out. The green shading is the tree canopy around it.';
  } else {
    $('s-trees-count').innerHTML = noStreet;
    $('s-trees-text').textContent = `${onFeeder} Trees along the feeder can still fall in high winds. ${treeHope}`;
  }

  // Total exposure
  let totalText = 'Putting flood zones, trees and utility poles together, each street gets a low, moderate or high exposure. Exposure means something is possible, not that it will happen; this map never marks a road closed.';
  if (r) {
    const ids = routeBlockIds(r);
    const seen = new Map();
    for (const f of state.map.querySourceFeatures('roads', { sourceLayer: 'blocks', filter: ['in', ['get', 'block_id'], ['literal', ids]] })) seen.set(f.properties.block_id, f.properties.total_level);
    const hi = [...seen.values()].filter((l) => l === 'high').length;
    if (seen.size && seen.size === ids.length) totalText = `${hi ? `${plural(hi, 'block')} of your route out ${hi === 1 ? 'has' : 'have'} high exposure.` : 'Your route out has no high-exposure blocks.'} ` + totalText;
  }
  $('s-total-text').textContent = totalText;

  // Fuel and food
  const lines = nearestLines();
  $('s-finale-list').innerHTML = lines.map((l) => `<li><img src="${ICONS[l.icon]}" alt=""><span><span class="nm">${esc(l.title)}</span><br><span class="ds">${esc(l.text)}</span></span></li>`).join('');
}
function nearestLines() {
  const a = state.selected;
  if (!a) return [];
  const r = curRoute();
  const howOf = (k) => (/network|by road|along the route/i.test(state.meta?.distances?.[k] || state.meta?.nearest_distance || '') ? 'by road' : 'straight line');
  const out = [];
  const home = [a.lon, a.lat];
  if (r && zeroRoute(r)) out.push({ icon: 'arrow', title: `${exitTo(r.exit)}: ${exitPlain(r.exit)}`, text: 'your home is right on it' });
  else if (r) out.push({ icon: 'arrow', title: `${exitTo(r.exit)}: ${exitPlain(r.exit)}`, text: `${dist(r.length_ft)} along your route out, ${bearingWord(home, r.exit_lonlat || home)} of home` });
  const n = a.nearest || {};
  for (const g of asList(n.gas).slice(0, 3)) out.push({ icon: 'pump', title: `Gas: ${g.name}`, text: `${dist(g.dist_ft)} ${bearingWord(home, [g.lon, g.lat])} (${howOf('gas')})` });
  for (const g of asList(n.grocery)) out.push({ icon: 'basket', title: `Supermarket: ${g.name}`, text: `${dist(g.dist_ft)} ${bearingWord(home, [g.lon, g.lat])} (${howOf('grocery')})${(state.printFar || []).includes(g) ? '; off this map, the green pointer at its edge aims at it' : ''}` });
  return out;
}

// ---------------------------------------------------------------- free mode
function setMode(mode) {
  state.mode = mode;
  const el = $(`mode-${mode}`);
  if (el) el.checked = true;
  setRoadPaint(mode);
  setRouteVisible(true);
  renderLegend();
  setUrl((p) => { if (mode !== 'exposure') p.set('mode', mode); else p.delete('mode'); });
}
function fillRouteCard() {
  const a = state.selected;
  $('route-card').hidden = !a;
  if (!a) return;
  const area = state.areaById.get(a.area_id);
  const r = curRoute();
  $('route-address').textContent = a.label + (area ? ` · ${areaShort(area)}` : '');
  $('route-summary').innerHTML = zeroRoute(r)
    ? `Your home is right on <strong>${esc(exitPlain(r.exit))}</strong>: already at freeway access.`
    : r
    ? `<strong>${dist(r.length_ft)}</strong> to <strong>${esc(exitPlain(r.exit))}</strong> <span class="muted">(${plural(routeBlockCount(r), 'block')})</span>`
    : 'No route out is available for this address yet.';
  const c = r && !zeroRoute(r) && r.counts;
  $('route-watch').textContent = c ? `Watch for: ${watchItems(c).join('; ')}.` : '';
}
function chooseHomeFree(a) {
  // From the free map, a new home plays its story (the plan: "Click a home to plan its route out").
  $('search2').value = '';
  startStoryForAddress(a);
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
  const hier = p.crit_label ? `${esc(p.crit_label)} (road hierarchy ${esc(p.crit_rank)} of 5)` : '';
  const pct = (v) => (v == null ? '–' : ordinal(v));
  return `<div class="pop">
    <h3>${name}</h3>
    <p class="muted">${[hier, len].filter(Boolean).join(' · ')}</p>
    <div>${levelPill(p.total_level)} ${p.total_pct != null ? `<span class="muted">${pct(p.total_pct)} percentile</span>` : ''}</div>
    <table>
      <thead><tr><th>Watch for</th><th class="num">Amount</th><th class="num">Percentile</th></tr></thead>
      <tbody>
        <tr><td>Flood zones</td><td class="num">${fmtNum(p.flood_exp, 2)} of 3</td><td class="num">${pct(p.flood_pct)}${bar(p.flood_pct)}</td></tr>
        <tr><td>Trees that can reach</td><td class="num">${fmtNum(p.tree_exp)} /100 ft</td><td class="num">${pct(p.tree_pct)}${bar(p.tree_pct)}</td></tr>
        <tr><td>Utility poles</td><td class="num">${fmtNum(p.pole_exp)} /100 ft</td><td class="num">${pct(p.pole_pct)}${bar(p.pole_pct)}</td></tr>
      </tbody>
    </table>
    ${+p.on_route === 1 ? '<p class="foot">Part of at least one home’s route out.</p>' : ''}
    <p class="foot">Percentile: share of scored blocks with less exposure. Weights: flood 45%, trees 45%, utility poles 10%. Possible, not certain.</p>
  </div>`;
}

// ---------------------------------------------------------------- info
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
/** Public text: no raw "null" dates; no retired sources (meta.json wording comes from the pipeline). */
const publicText = (t) => String(t ?? '');
const nullish = (v) => v == null || v === '' || /^null$/i.test(String(v).trim());
function fillInfo() {
  const m = state.meta;
  const built = m ? [m.built_at && `Built ${fmtTimestamp(m.built_at)}`, m.scoring_extent && `Scoring extent: ${m.scoring_extent}`].filter(Boolean).join(' · ') : 'Data details not available.';
  $('info-built').textContent = built + (state.fixture ? ' · Showing FIXTURE data (invented, for testing).' : '') + (m && m.note ? ` · ${publicText(m.note)}` : '');
  // Old OpenStreetMap "Power poles" row (replaced by the Mapillary utility poles) is not listed when it has no date.
  const srcs = ((m && m.sources) || []).filter((s) => !(/^power poles/i.test(s.name || '') && nullish(s.date)));
  $('info-sources').innerHTML = srcs.map((s) => `<li>
      <div class="src-name">${s.url ? `<a href="${esc(s.url)}" target="_blank" rel="noopener">${esc(publicText(s.name))}</a>` : esc(publicText(s.name))}</div>
      <div class="src-meta">${[s.provider, !nullish(s.date) && `Date: ${fmtDateText(s.date)}`, s.license && `License: ${s.license}`].filter(Boolean).map(esc).join(' · ')}</div>
      ${s.note ? `<div class="src-meta">${esc(publicText(s.note))}</div>` : ''}
    </li>`).join('') || '<li class="muted">No source list in meta.json.</li>';
}

// ---------------------------------------------------------------- PDF field map
function prepareExport() {
  const map = state.map;
  const prev = { paint: state.paint, center: map.getCenter(), zoom: map.getZoom(), pitch: map.getPitch(), bearing: map.getBearing() };
  state.camToken++;
  map.stop();
  // One flat page: total exposure, soft flood areas, canopy tint, poles along the route, house, route end,
  // 3 gas stations and the supermarkets.
  setRoadPaint('exposure');
  setVis('flood-fill', true);
  setVis('canopy', true);
  if (map.getLayer('canopy')) map.setPaintProperty('canopy', 'raster-opacity', 0.35);
  setVis('poles-route', !!state.selected);
  setRouteVisible(true);
  setVis('homes', false);
  setPoints(['exit', 'nearest']);
  const prevRatio = map.getPixelRatio();
  document.body.classList.add('exporting');
  map.resize();
  map.setPixelRatio(3);
  // Print sizes: labels larger, house / arrow / dots smaller, so a short route stays readable.
  map.setLayoutProperty('pts-label', 'text-size', 15);
  map.setLayoutProperty('exit-label', 'text-size', 15);
  map.setLayoutProperty('home-icon', 'text-size', 16);
  map.setLayoutProperty('home-icon', 'icon-size', 0.6);
  map.setLayoutProperty('exit-icon', 'icon-size', ['match', ['get', 'kind'], 'edge', 0.95, 0.6]); // the off-map pointer stays easy to see
  map.setLayoutProperty('pts-icon', 'icon-size', 0.7);
  map.setPaintProperty('poles-route', 'circle-radius', 2.4);
  map.setPaintProperty('poles-route', 'circle-stroke-width', 0.8);
  // Frame home + route + places; the padding leaves room for the house and its label on every side.
  const box = state.selected ? nearestBbox({ print: true }) : pilotBbox();
  if (box) {
    const [w, s, e, n] = box;
    map.jumpTo({ pitch: 0, bearing: 0 });
    map.fitBounds([[w - 0.0004, s - 0.0004], [e + 0.0004, n + 0.0004]], { padding: { top: 84, bottom: 64, left: 175, right: 175 }, maxZoom: 16.5, duration: 0 });
  }
  state.iconScale = 0.65;
  state.exporting = true; // no re-placement on the restoring camera jump
  setPoints(['exit', 'nearest']);
  const restore = () => {
    document.body.classList.remove('exporting');
    map.setPixelRatio(prevRatio);
    map.resize();
    map.setLayoutProperty('pts-label', 'text-size', 12.5);
    map.setLayoutProperty('exit-label', 'text-size', 12.5);
    map.setLayoutProperty('home-icon', 'text-size', 14);
    map.setLayoutProperty('home-icon', 'icon-size', 1);
    map.setLayoutProperty('exit-icon', 'icon-size', 0.95);
    map.setLayoutProperty('pts-icon', 'icon-size', 0.8);
    map.setPaintProperty('poles-route', 'circle-radius', ['interpolate', ['linear'], ['zoom'], 12, 2.2, 15, 3.8, 18, 6.5]);
    map.setPaintProperty('poles-route', 'circle-stroke-width', 1.2);
    state.iconScale = 1;
    state.exporting = false;
    state.printFar = null;
    if (map.getLayer('canopy')) map.setPaintProperty('canopy', 'raster-opacity', 0.6);
    setRoadPaint(prev.paint);
    if (state.phase === 'free') { setVis('homes', true); setPoints(state.selected ? ['exit', 'nearest'] : []); }
    else if (state.phase === 'story' && state.activeStep) setPoints(STEPS[state.activeStep].points);
    map.jumpTo({ center: prev.center, zoom: prev.zoom, pitch: prev.pitch, bearing: prev.bearing });
  };
  const a = state.selected;
  $('print-sub').textContent = [a ? a.label : areaShort(pilotArea()),
    'Streets colored by total exposure (possible, not certain)', state.meta?.built_at ? `Data built ${fmtTimestamp(state.meta.built_at).replace(/,?( at)? \d{1,2}:\d{2}.*$/, '')}` : ''].filter(Boolean).join(' · ');
  const lines = nearestLines();
  $('print-directions').innerHTML = lines.length
    ? lines.map((l) => `<li><strong>${esc(l.title)}</strong>: ${esc(l.text)}</li>`).join('')
    : '<li>Choose a home to add its route out and the nearest gas and supermarkets.</li>';
  const pr = curRoute();
  const c = pr && !zeroRoute(pr) ? pr.counts : null;
  if (c) {
    $('print-directions').insertAdjacentHTML('beforeend', `<li><strong>Watch for along your route out</strong>: ${esc(watchItems(c).join('; '))}.${c.flood_worst ? ` ${esc(FLOOD_ADVICE[c.flood_worst])}` : ''}</li>`);
  }
  $('print-legend').innerHTML = `<ul>${legendRows({ forPrint: true })}</ul>`;
  // Place the labels again once the print view's tiles are drawn (route-end text avoids drawn streets).
  return new Promise((res) => map.once('idle', () => { setPoints(['exit', 'nearest']); map.once('idle', () => {
    try { $('print-map').src = map.getCanvas().toDataURL('image/png'); } catch (e) { console.warn('[print] snapshot failed', e); }
    restore();
    res();
  }); }));
}
async function exportPDF() {
  await prepareExport();
  window.print();
}
window.__prepareExport = prepareExport; // used by the automated render check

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

  const pb = pilotBbox();
  const map = new maplibregl.Map({
    container: 'map', style, center: pb ? [(pb[0] + pb[2]) / 2, (pb[1] + pb[3]) / 2] : [-95.365, 29.81], zoom: 13.2, minZoom: 9, maxZoom: 18.5,
    maxPitch: 70, attributionControl: { compact: true },
    canvasContextAttributes: { preserveDrawingBuffer: true }, // lets the PDF export snapshot the map
  });
  state.map = map;
  window.__map = map;
  window.__state = state; // read-only use by the automated render checks
  map.addControl(new maplibregl.NavigationControl({ visualizePitch: true }), 'top-right');
  map.addControl(new maplibregl.ScaleControl({ unit: 'imperial' }), 'bottom-left');
  const foldAttrib = () => document.querySelector('.maplibregl-ctrl-attrib')?.classList.remove('maplibregl-compact-show');
  map.on('resize', () => setTimeout(foldAttrib, 0));
  map.on('error', (e) => {
    const sid = e.sourceId || e.source?.id;
    const ours = ['roads', 'poles', 'pts', 'areas', 'buildings', 'flood', 'flood-pieces', 'canopy', 'homes'].includes(sid);
    (ours ? console.error : console.warn)(`[map${sid ? ':' + sid : ''}]`, e.error?.message || e.error || e);
  });
  await new Promise((res) => (map.loaded() ? res() : map.once('load', res)));
  await loadIcons(map);
  addLayers(map);
  foldAttrib();
  map.once('idle', foldAttrib);
  map.on('zoomend', () => { renderLegend(); renderStoryLegends(); });
  map.on('moveend', () => { if (state.ptsArgs && !state.exporting && state.phase !== 'landing') setPoints(state.ptsArgs); });

  // Wire UI
  setupSearch('search', 'search-list', (a) => startStoryForAddress(a));
  setupSearch('search2', 'search-list2', chooseHomeFree);
  setupPanelToggle();
  setupStoryObserver();
  document.querySelectorAll('input[name=mode]').forEach((r) => r.addEventListener('change', () => setMode(r.value)));
  $('browse-btn').addEventListener('click', () => { state.selected = null; setRoute(null); fillRouteCard(); setUrl((p) => p.delete('addr')); enterFree(); });
  $('explore-btn').addEventListener('click', enterFree);
  $('skip-btn').addEventListener('click', enterFree);
  $('restart-btn').addEventListener('click', enterLanding);
  $('export-btn').addEventListener('click', exportPDF);
  $('info-btn').addEventListener('click', () => { if (!$('info').open) $('info').showModal(); });
  $('info-close').addEventListener('click', () => $('info').close());
  $('info').addEventListener('click', (e) => { if (e.target === $('info')) $('info').close(); });

  const popup = new maplibregl.Popup({ closeButton: true, maxWidth: '360px' });
  const hitBox = (p, r) => [[p.x - r, p.y - r], [p.x + r, p.y + r]];
  map.on('click', (e) => {
    if (state.phase === 'landing' || state.phase === 'loading') return;
    if (state.phase === 'free' && layerShown('homes')) {
      const home = map.queryRenderedFeatures(hitBox(e.point, COARSE_POINTER ? 12 : 6), { layers: ['homes'] })[0];
      const a = home && state.addresses.find((x) => x.id === home.properties.id);
      if (a) { popup.remove(); chooseHomeFree(a); return; }
    }
    const poleLayers = ['poles-route', 'poles-all'].filter(layerShown);
    const pole = poleLayers.length && map.queryRenderedFeatures(hitBox(e.point, 5), { layers: poleLayers })[0];
    if (pole) {
      const near = pole.layer.id === 'poles-route';
      popup.setLngLat(pole.geometry.coordinates).setHTML(`<div class="pop"><h3>Utility pole</h3><p class="muted">${near ? 'Counted along your route · ' : ''}from street-level imagery (${esc(pole.properties.source || 'Mapillary')})</p><p class="foot">It may carry power, phone or cable lines. Downed lines may be live: stay well back and report them to CenterPoint. A pole never changes the route.</p></div>`).addTo(map);
      return;
    }
    const f = map.queryRenderedFeatures(e.point, { layers: ['roads-hit'] })[0];
    if (f) popup.setLngLat(e.lngLat).setHTML(blockPopupHTML(f.properties)).addTo(map);
  });
  for (const id of ['roads-hit', 'poles-all', 'poles-route', 'homes']) {
    map.on('mouseenter', id, () => { if (state.phase === 'free' || state.phase === 'story') map.getCanvas().style.cursor = 'pointer'; });
    map.on('mouseleave', id, () => { map.getCanvas().style.cursor = ''; });
  }

  // Initial phase from the URL: ?addr=<id>, ?view=free; else the landing page.
  const view = params.get('view');
  const addr = params.get('addr') && state.addresses.find((x) => x.id === params.get('addr'));
  if (addr) selectAddress(addr);
  if (view === 'free') enterFree();
  else if (addr) startStory();
  else { setPhase('landing'); setRoadPaint('quiet'); setTimeout(() => $('search').focus(), 50); }

  if (!state.have.basemap) toast('Basemap unavailable: showing streets on a plain background.', 6000);
  if (!state.addresses.length) toast('Address list not available yet.', 6000);
  document.body.dataset.ready = '1';
}

main().catch((e) => {
  console.error('[app] failed to start:', e);
  toast('The map could not start. See the browser console for details.', 15000);
});

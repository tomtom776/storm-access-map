// Houston Post-Storm Route Planner: MapLibre GL JS app. Plain ES module, no build step.
// Flow (docs/history/redesign-plan.md): landing search -> scroll story (Starting point, route, flood, utility poles,
// trees, total exposure, fuel and food) -> free map with a segmented control. Data contract: docs/contract.md.
// Data comes from data/ (pipeline output) or fixtures/ (?fixtures=1, or when data/ is missing).
import * as maplibregl from './vendor/maplibre-gl.mjs';

const params = new URLSearchParams(location.search);
// Tiled data files end in this extension. The artifact preview build swaps it (web/tools/build_artifact_preview.py).
const TILE_PROBE_EXT = '.pmtiles';
const BASEMAP_STYLE = 'basemap/style.json';
const BASEMAP_TIMEOUT_MS = 8000;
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
  areas: emptyFC(), areaById: new Map(), index: null,
  have: { flood: false, floodPieces: false, canopy: false, basemap: true },
  phase: 'loading', mode: 'exposure', paint: 'quiet',
  selected: null, activeStep: null, map: null, camToken: 0,
  route: { ids: [], lines: [], complete: true, poles: emptyFC(), trees: emptyFC() },
  routeInfo: null, selToken: 0, // the selected home's walked route (walkRoute), or { none: 'far' | 'cut' }
  look: null, blend: null, lookKey: '', fades: new Map(), // what the map shows (showLooks)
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
    return w.replace(/(^|[.'(])([a-z])/g, (m, p, c, i) => (p === "'" && c === 's' && i + 2 === w.length ? m : p + c.toUpperCase())); // "Owner's", "O'Neil"
  }).join('');
}
// Area names in the text read as places, not organisations (D184): "Lakewood Heights Committee" ->
// "Lakewood Heights", "Bell Haven Civic Assn. Inc." -> "Bell Haven". The official name stays in
// properties.official. Trailing ", Inc." first, then a run of organisation words ending in club,
// association, committee, council, HOA etc.; repeated; kept as is if too little would be left, or if
// it would end on a dangling word ("Briarhills Poa and", "Greenway Council Co"; R18-2).
const ORG_TAIL = new RegExp('[\\s,]+[\\s,-]*((civic|community|comm|neighborhood|neighbourhood|improvements?|homeowner\'s|owner\'s|homeowners?\'?|home owners?\'?|property owners?\'?|property|owners?\'?|ownes|owbers|co-owners|condominium|condo|townhouses?|townhomes?|patio homes|maintenance|residents?|garden and civic|womens?|super neighborhood|home|residence|citizens|municipal|merchants|action)\\s+)*'
  + '(club|association|assn\\.?|assoc\\.?|organization|organisation|council|committee|fund|corp\\.?|corporation|hoa|poa|cai|owners|co-owners|citizens|league|assocation|associates|group)$', 'i');
const DANGLING = /\s(and|of|&|the|for|in|at|co|comm|home|owbers)$/i; // a cut must not end on these
const TOO_GENERIC = new Set(['park', 'parkway', 'model', 'place', 'village', 'oaks', 'heights']);
function placeName(name) {
  let n = String(name || '').trim(), prev;
  do {
    prev = n;
    n = n.replace(/[\s,]+(inc|incorporated)\.?$/i, '').replace(/\s+of\s+co-owners$/i, '').replace(ORG_TAIL, '').replace(/\s+(and|of)$/i, '').replace(/[\s,&-]+$/, '').trim();
  } while (n !== prev);
  // Keep the full name when too little, or nothing place-like, would be left ("276", "Park", "Mlk").
  const one = !/\s/.test(n);
  return n.length < 3 || /\d/.test(n) || DANGLING.test(n) || (one && (n.length <= 4 || TOO_GENERIC.has(n.toLowerCase()))) ? String(name || '').trim() : n;
}
const areaShort = (f) => (f ? placeName(f.properties.name) : 'your neighborhood');

async function loadData() {
  Object.assign(state, await pickDataSource());
  const b = state.base;
  // First paint needs only meta + index (small). Search, areas and places load in the background
  // (search.json as soon as the page is up, areas and places when a home is chosen) (D151).
  const [meta, index, hasFlood, hasPieces, hasCanopy] = await Promise.all([
    state.meta ? state.meta : getJSON(b + 'meta.json', { optional: true }),
    getJSON(b + 'index.json'),
    exists(b + 'flood' + TILE_PROBE_EXT),
    exists(b + 'flood_pieces' + TILE_PROBE_EXT),
    exists(b + 'canopy' + TILE_PROBE_EXT),
  ]);
  state.meta = meta;
  if (meta && meta.fixture) state.fixture = true;
  state.index = index;
  Object.assign(state.have, { flood: hasFlood, floodPieces: hasPieces, canopy: hasCanopy });
}
const tileUrl = (name) => 'pmtiles://' + absUrl(state.base + name + '.pmtiles');
/** Lazily loaded files, each fetched once: search index, areas, places. */
const lazy = {};
function once(name, fn) { return (lazy[name] ||= fn().catch((e) => { delete lazy[name]; throw e; })); }
const loadSearch = () => once('search', async () => {
  const s = await getJSON(state.base + 'search.json');
  s.list = s.streets.map(([label, cells]) => ({ label, cells, toks: labelTokens(label), norm: normalize(label) }));
  return s;
});
const loadAreas = () => once('areas', async () => {
  const fc = (await getJSON(state.base + 'all_areas.geojson', { optional: true })) || emptyFC();
  for (const f of fc.features) {
    if (f.properties.official === undefined) { f.properties.official = f.properties.name; f.properties.name = titleCase(f.properties.name); }
    state.areaById.set(f.properties.area_id, f);
  }
  state.areas = fc;
  state.map?.getSource('areas')?.setData(fc);
  return fc;
});
const loadPlaces = () => once('places', async () => (await getJSON(state.base + 'places.geojson', { optional: true })) || emptyFC());

// ---------------------------------------------------------------- city data (contract v2: docs/contract.md "v2 citywide")
// Homes and the block graph come as grid shards (homes/<cx_cy>.json, blocks/<cx_cy>.json), fetched on
// demand and cached. A route is built in the browser by walking next hops from the home's block (D152).
const shards = { blocks: new Map(), homes: new Map() };
function cellKey(lon, lat) {
  const g = state.index.grid;
  return `${Math.floor((lon - g.lon0) / g.d)}_${Math.floor((lat - g.lat0) / g.d)}`;
}
function cellOrigin(key) {
  const g = state.index.grid;
  const [cx, cy] = key.split('_').map(Number);
  return [g.lon0 + cx * g.d, g.lat0 + cy * g.d];
}
function loadShard(kind, key) {
  const m = shards[kind];
  if (!m.has(key)) {
    const cell = state.index.cells[key];
    const n = cell ? (kind === 'blocks' ? cell.nb : cell.nh) : 0;
    m.set(key, (n > 0 ? getJSON(`${state.base}${kind}/${key}.json`) : Promise.resolve(null)).catch((e) => { m.delete(key); throw e; }));
  }
  return m.get(key);
}
/** Shard key of a global block id: the last block_ranges entry with id0 <= id (binary search). */
function blockCell(id) {
  const br = state.index.block_ranges;
  let lo = 0, hi = br.length - 1;
  while (lo < hi) { const mid = (lo + hi + 1) >> 1; if (br[mid][0] <= id) lo = mid; else hi = mid - 1; }
  return br[lo][1];
}
async function blockAt(id) {
  const sh = await loadShard('blocks', blockCell(id));
  if (!sh) throw new Error(`block ${id}: shard missing`);
  return { sh, k: id - sh.id0, id };
}
/** Google encoded polyline (lat, lon pairs) with `prec` decimals -> [[lon, lat], ...]. */
function decodeLine(str, prec = 6) {
  const f = 10 ** prec, out = [];
  let i = 0, lat = 0, lon = 0;
  const next = () => { let r = 0, s = 0, c; do { c = str.charCodeAt(i++) - 63; r |= (c & 31) << s; s += 5; } while (c >= 32); return r & 1 ? ~(r >> 1) : r >> 1; };
  while (i < str.length) { lat += next(); lon += next(); out.push([lon / f, lat / f]); }
  return out;
}
function geomOf({ sh, k }) {
  sh._g ||= [];
  return (sh._g[k] ||= decodeLine(sh.g[k], state.index.line_precision || 6));
}
/** Points (trees or poles) of a shard by id: {lon, lat, h?, corner?}. */
function pointsOf(sh, kind) {
  const key = '_' + kind;
  if (sh[key]) return sh[key];
  const [ox, oy] = cellOrigin(sh.cell);
  const u = state.index.point_units || 1e6;
  const m = new Map();
  const ids = sh[kind === 't' ? 't_id' : 'p_id'] || [];
  ids.forEach((id, i) => m.set(id, kind === 't'
    ? { lon: ox + sh.t_x[i] / u, lat: oy + sh.t_y[i] / u, h: sh.t_h[i] }
    : { lon: ox + sh.p_x[i] / u, lat: oy + sh.p_y[i] / u, corner: sh.p_c[i] }));
  return (sh[key] = m);
}
function homeOf(sh, k) {
  const ar = sh.ar[k];
  return {
    id: `${sh.cell}/${k}`, label: `${sh.num[k]} ${sh.streets[sh.st[k]]}`, num: sh.num[k], street: sh.streets[sh.st[k]], zip: sh.pc[k],
    lon: sh.lon[k], lat: sh.lat[k], area_id: ar == null ? null : sh.areas[ar],
    blk: sh.blk[k], t: sh.t[k], d: sh.d[k], rlen: sh.rlen[k], xb: sh.xb[k],
  };
}
async function homeById(id) {
  const [cell, k] = String(id).split('/');
  const sh = await loadShard('homes', cell);
  return sh && sh.n > +k ? homeOf(sh, +k) : null;
}

// Flat local projection in feet (as pipeline/report.py), for "within reach of the first leg".
const FT = 3.2808;
const toFt = (p, lat0) => [p[0] * 111319.49 * Math.cos((lat0 * Math.PI) / 180) * FT, p[1] * 110946 * FT];
function distToLineFt(pt, line, lat0) {
  const p = toFt(pt, lat0);
  let best = Infinity;
  for (let i = 1; i < line.length; i++) {
    const a = toFt(line[i - 1], lat0), b = toFt(line[i], lat0);
    const dx = b[0] - a[0], dy = b[1] - a[1], L = dx * dx + dy * dy;
    const t = L ? Math.max(0, Math.min(1, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / L)) : 0;
    best = Math.min(best, Math.hypot(p[0] - a[0] - t * dx, p[1] - a[1] - t * dy));
  }
  return line.length === 1 ? Math.hypot(...toFt(line[0], lat0).map((v, i) => v - p[i])) : best;
}
/** The part of a line from fraction t (of its length) to its end (dir 1) or back to its start (dir -1),
 *  starting at the point at t. */
function sliceLine(line, t, dir) {
  const seg = [];
  let total = 0;
  for (let i = 1; i < line.length; i++) { const d = metres(line[i - 1], line[i]); seg.push(d); total += d; }
  const at = total * t;
  let acc = 0, i = 0;
  while (i < seg.length - 1 && acc + seg[i] < at) acc += seg[i++];
  const f = seg[i] ? (at - acc) / seg[i] : 0;
  const p = [line[i][0] + (line[i + 1][0] - line[i][0]) * f, line[i][1] + (line[i + 1][1] - line[i][1]) * f];
  return dir === 1 ? [p, ...line.slice(i + 1)] : [p, ...line.slice(0, i + 1).reverse()];
}
/** Walk a home's route through the block graph (contract v2 "Route"). Returns a route object, or
 *  { none: 'far' | 'cut' } when the home has no route. */
async function walkRoute(h) {
  if (h.blk == null) return { none: 'far' };
  if (h.d == null) return { none: 'cut' };
  const first = await blockAt(h.blk);
  const fs = first.sh, fk = first.k;
  // A street can carry several names ("South Kirkwood Road;Nguyễn Khoa Nam"): use the first.
  const nameOf = (sh, k) => String(sh.names[sh.nm[k]] || '').split(';')[0].trim();
  const fname = nameOf(fs, fk);
  const fgeo = geomOf(first);
  const lat0 = h.lat;
  const r = { first_block: h.blk, first_leg: [], blocks: [], legs: [], length_ft: 0, exit_id: null, exit: '', exitHwy: '', exitKind: '' };
  const exitInfo = (b) => (b.sh.exits && b.sh.exits[String(b.k)]) || [nameOf(b.sh, b.k) || 'the freeway', '', 'feeder'];
  const setExit = (b, lastName) => {
    const [name, hwy, kind] = exitInfo(b);
    r.exit_id = b.id; r.exitHwy = String(hwy || '').split(';').filter(Boolean).join(' / ');
    r.exitKind = kind; r.exitName = name; r.exit = kind === 'ramp' && lastName ? `${name} from ${lastName}` : name;
  };
  if (h.d === 0) { // already on a freeway entry block
    setExit(first, fname);
    r.exit_lonlat = sliceLine(fgeo, h.t, 1)[0];
    r.counts = { trees: 0, poles: 0, flood_ft: { Extreme: 0, High: 0, Moderate: 0, Community: 0 }, flood_worst: null };
    r.trees = emptyFC(); r.poles = emptyFC(); r.levels = [];
    return r;
  }
  const leg = sliceLine(fgeo, h.t, h.d);
  r.first_leg = leg;
  const legFt = fs.len[fk] * (h.d === 1 ? 1 - h.t : h.t);
  r.legs.push({ name: fname, coords: leg, ft: legFt });
  const trees = new Map(), poles = new Map();
  const zones = state.index.zones || ['Extreme', 'High', 'Moderate', 'Community'];
  const fz = [0, 0, 0, 0];
  // First block: only what is within reach of the leg (contract: trees within their height, poles 35 ft).
  const ftp = pointsOf(fs, 't'), fpp = pointsOf(fs, 'p');
  for (const id of fs.tr[fk] || []) { const p = ftp.get(id); if (p && distToLineFt([p.lon, p.lat], leg, lat0) <= p.h * FT) trees.set(id, p); }
  for (const id of fs.pl[fk] || []) { const p = fpp.get(id); if (p && distToLineFt([p.lon, p.lat], leg, lat0) <= 35) poles.set(id, p); }
  const [t0, t1] = h.d === 1 ? [h.t, 1] : [0, h.t];
  for (const [a, b, z] of fs.fl[fk] || []) fz[z] += Math.max(0, Math.min(b, t1) - Math.max(a, t0)) * fs.len[fk];
  r.levels = [fs.sc[fk] ? fs.lvl[fk] : null];
  let node = h.d === 1 ? fs.b[fk] : fs.a[fk];
  let next = h.d === 1 ? fs.nb[fk] : fs.na[fk];
  let lastName = fname, len = legFt;
  // The pipeline checks every walk (contract); a chain that breaks or never ends means a bad build: say so
  // instead of drawing part of a route (R17-5).
  const broken = (why) => { console.warn(`[route] ${h.label}: ${why}`); return { none: 'broken' }; };
  for (let guard = 0; ; guard++) {
    if (guard >= 20000) return broken('no freeway entry after 20,000 blocks');
    if (next == null) return broken(`no next block after block ${r.blocks.at(-1) ?? h.blk}`);
    const e = await blockAt(next);
    const { sh, k } = e;
    const g = geomOf(e);
    if (sh.x[k] === 1) {
      setExit(e, lastName);
      r.exit_lonlat = node === sh.a[k] ? g[0] : g[g.length - 1];
      break;
    }
    r.blocks.push(e.id);
    const fwd = node === sh.a[k];
    const name = nameOf(sh, k);
    if (name) lastName = name;
    r.legs.push({ name, coords: fwd ? g : [...g].reverse(), ft: sh.len[k] });
    len += sh.len[k];
    const tp = pointsOf(sh, 't'), pp = pointsOf(sh, 'p');
    for (const id of sh.tr[k] || []) if (!trees.has(id)) trees.set(id, tp.get(id));
    for (const id of sh.pl[k] || []) if (!poles.has(id)) poles.set(id, pp.get(id));
    (sh.fz[k] || []).forEach((v, i) => { fz[i] += v || 0; });
    r.levels.push(sh.sc[k] ? sh.lvl[k] : null);
    if (fwd) { node = sh.b[k]; next = sh.nb[k]; } else { node = sh.a[k]; next = sh.na[k]; }
  }
  r.length_ft = h.rlen ?? Math.round(len);
  const flood_ft = Object.fromEntries(zones.map((z, i) => [z, Math.round(fz[i])]));
  r.counts = { trees: trees.size, poles: poles.size, flood_ft, flood_worst: zones.find((z) => flood_ft[z] > 0) || null };
  const pt = (m, kind) => ({ type: 'FeatureCollection', features: [...m].filter(([, p]) => p).map(([id, p]) => ({ type: 'Feature', properties: { id, kind }, geometry: { type: 'Point', coordinates: [p.lon, p.lat] } })) });
  r.trees = pt(trees, 'tree');
  r.poles = pt(poles, 'pole');
  return r;
}
/** Nearest 3 gas stations and 2 supermarkets, straight line (as v1, now in the browser). */
async function nearestPlaces(h) {
  const fc = await loadPlaces();
  const home = [h.lon, h.lat];
  const all = fc.features.map((f) => {
    const [lon, lat] = f.geometry.coordinates;
    return { kind: f.properties.kind, name: f.properties.name || f.properties.brand || 'Store', brand: f.properties.brand, lon, lat, dist_ft: Math.round(metres(home, [lon, lat]) * FT) };
  }).sort((a, b) => a.dist_ft - b.dist_ft);
  return { gas: all.filter((p) => p.kind === 'gas').slice(0, 3), grocery: all.filter((p) => p.kind === 'grocery').slice(0, 2) };
}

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
const onRoute = () => ['in', ['get', 'id'], ['literal', state.route.ids]];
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
const zw = (lo, mid, hi) => ['interpolate', ['linear'], ['zoom'], 11, lo, 14, mid, 17, hi];
// ---------------------------------------------------------------- looks (what the map shows) and cross-fades
// A "look" is a street paint plus the overlays that go with it: { paint, route, points, drape, print }.
// The story cross-fades two looks as the next card scrolls in (D126): the street colors use two road
// layer pairs (ROADS.a for the outgoing look, ROADS.b for the incoming one) and every overlay fades by its
// paint opacity. Free map, landing and PDF show a single look.
const ROADS = { a: ['roads-casing', 'roads'], b: ['roads-b-casing', 'roads-b'] };
const ROUTE_LAYERS = ['leg-glow', 'leg-line'];
const FLOOD_FILL_OPACITY = ['match', ['get', 'zone'], 'Moderate', 0.38, 'Extreme', 0.22, 0.28];
const DOTS = { 'circle-opacity': 1, 'circle-stroke-opacity': 1 };
/** Paint opacities at full strength; an overlay at strength k gets k times these. */
const FADE = {
  'flood-fill': { 'fill-opacity': FLOOD_FILL_OPACITY },
  'flood-pieces': { 'line-opacity': 1 }, 'flood-pieces-casing': { 'line-opacity': 1 },
  canopy: { 'raster-opacity': 1 },
  'route-trees': DOTS, 'poles-all': DOTS, 'poles-route': DOTS,
  'leg-glow': { 'line-opacity': 0.9 }, 'leg-line': { 'line-opacity': 1 },
  'exit-icon': { 'icon-opacity': 1 }, 'exit-label': { 'icon-opacity': 1, 'text-opacity': 1 },
  'pts-icon': { 'icon-opacity': 1 }, 'pts-label': { 'text-opacity': 1 },
};
const freeLook = (paint) => ({ paint, route: true, points: ['exit', 'nearest'] });
const PRINT_LOOK = { paint: 'exposure', route: true, points: ['exit', 'nearest'], print: true };
/** Strength (0-1) of each overlay in a look; for the canopy it is its raster opacity. */
function overlays(look) {
  const p = look.paint, sel = !!state.selected, r = curRoute();
  const pts = look.points || [];
  const on = (c) => (c ? 1 : 0);
  const o = {
    'flood-fill': on(p === 'flood' || look.print),
    'flood-pieces': on(p === 'flood'), 'flood-pieces-casing': on(p === 'flood'),
    // Trees: full canopy. 3D story views (drape): the canopy as a subtle green drape over the ground (D115).
    canopy: look.print ? 0.35 : p === 'trees' ? 0.6 : look.drape ? 0.32 : 0,
    'route-trees': on(p === 'trees' && sel),
    'poles-all': on(p === 'poles'),
    'poles-route': on((p === 'poles' || look.print) && sel),
    'exit-icon': on(pts.includes('exit')), 'exit-label': on(pts.includes('exit')),
    'pts-icon': on(pts.includes('nearest')), 'pts-label': on(pts.includes('nearest')),
  };
  for (const id of ROUTE_LAYERS) o[id] = on(look.route && !!r && !zeroRoute(r));
  return o;
}
function paintRoads([casing, line], paint) {
  const map = state.map;
  if (!map.getLayer(line)) return;
  map.setPaintProperty(line, 'line-color', roadColor(paint));
  map.setPaintProperty(line, 'line-width', roadWidth(paint));
  map.setPaintProperty(casing, 'line-color', EDGED.has(paint) ? CASING : PAPER);
  map.setPaintProperty(casing, 'line-width', EDGED.has(paint) ? plus(roadWidth(paint), 1.4) : zw(1.4, 4, 10));
}
const casingOpacity = (paint, k) => (EDGED.has(paint) ? ['interpolate', ['linear'], ['zoom'], 12, 0.25 * k, 14, 0.6 * k, 15.5, 0.9 * k] : 0.85 * k);
/** Set a layer's fade paint properties to strength k (cached: only changes reach the map). */
function fadeLayer(id, k, props = FADE[id]) {
  const map = state.map;
  if (!map.getLayer(id) || !props) return;
  const q = Math.round(k * 100) / 100;
  if (state.fades.get(id) === q) return;
  state.fades.set(id, q);
  for (const [prop, full] of Object.entries(props)) {
    if (typeof full === 'function') map.setPaintProperty(id, prop, full(q));
    else map.setPaintProperty(id, prop, typeof full === 'number' ? full * q : ['*', q, full]);
  }
}
/** Show look a cross-faded toward look b by t (0 = all a, 1 = all b). Colors and visibility are set when
 *  the pair changes; each scroll frame only changes paint opacities. */
function showLooks(a, b = a, t = 0, { force = false } = {}) {
  const map = state.map;
  if (!map || !map.getLayer('roads')) return;
  state.blend = { a, b, t };
  const key = JSON.stringify([a, b, state.selected?.id || '', state.route.ids.length, state.route.complete]);
  const oa = overlays(a), ob = overlays(b);
  const same = a.paint === b.paint;
  if (force || key !== state.lookKey) {
    state.lookKey = key;
    state.fades = new Map();
    paintRoads(ROADS.a, a.paint);
    if (!same) paintRoads(ROADS.b, b.paint);
    for (const id of ROADS.b) setVis(id, !same);
    for (const id of Object.keys(oa)) setVis(id, oa[id] > 0 || ob[id] > 0);
    if (map.getLayer('flood-pieces')) {
      const w = state.selected && state.route.ids.length
        ? boosted(onRoute(), [3, 8, 16], zw(1.2, 3.4, 8)) : zw(1.2, 3.4, 8);
      map.setPaintProperty('flood-pieces', 'line-width', w);
      map.setPaintProperty('flood-pieces-casing', 'line-width', plus(w, 1.4));
    }
  }
  // Both street layers stay at full strength through the middle of the fade, so streets never wash out.
  const ka = same ? 1 : Math.min(1, 2 * (1 - t)), kb = same ? 0 : Math.min(1, 2 * t);
  fadeLayer(ROADS.a[1], ka, { 'line-opacity': 1 });
  fadeLayer(ROADS.a[0], ka, { 'line-opacity': (k) => casingOpacity(a.paint, k) });
  if (!same) {
    fadeLayer(ROADS.b[1], kb, { 'line-opacity': 1 });
    fadeLayer(ROADS.b[0], kb, { 'line-opacity': (k) => casingOpacity(b.paint, k) });
  }
  for (const id of Object.keys(oa)) fadeLayer(id, oa[id] + (ob[id] - oa[id]) * t);
}
/** Show the current look (or cross-fade) again, e.g. after the route geometry or the selection changed. */
function reshow() { if (state.blend) showLooks(state.blend.a, state.blend.b, state.blend.t, { force: true }); }
/** One look, no fade: free map, landing. */
function setRoadPaint(paint) {
  state.paint = paint;
  state.look = freeLook(paint);
  showLooks(state.look);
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
      paint: { 'fill-color': fc, 'fill-opacity': FLOOD_FILL_OPACITY, 'fill-antialias': false } }, before);
  }

  map.addSource('areas', { type: 'geojson', data: state.areas });
  map.addLayer({ id: 'area-line', type: 'line', source: 'areas', filter: ['==', ['get', 'area_id'], ''],
    paint: { 'line-color': PENCIL, 'line-width': 1.6, 'line-dasharray': [3, 2], 'line-opacity': 0.8 } }, before);

  map.addSource('roads', { type: 'vector', url: tileUrl('roads'),
    attribution: 'Scores: Houston Post-Storm Route Planner (Overture Maps, City of Houston, Meta/WRI, HCFCD, Mapillary, OSM)' });
  // The route is drawn from the block shards (walkRoute), not from tiles, so it is whole at every zoom (D153).
  map.addSource('leg', { type: 'geojson', data: emptyFC() });
  // Route glow: a soft pale-honey halo BELOW the street colors (D97, D119), so hazard colors stay readable on top of it.
  const glow = { 'line-color': GLOW, 'line-width': zw(12, 24, 42), 'line-blur': zw(2, 4, 7), 'line-opacity': 0.9 };
  map.addLayer({ id: 'leg-glow', type: 'line', source: 'leg', layout: rl, paint: glow }, before);

  map.addLayer({ id: 'roads-casing', type: 'line', source: 'roads', 'source-layer': 'blocks', layout: rl,
    paint: { 'line-color': PAPER, 'line-opacity': 0.85, 'line-width': zw(1.4, 4, 10) } }, before);
  map.addLayer({ id: 'roads', type: 'line', source: 'roads', 'source-layer': 'blocks', layout: rl,
    paint: { 'line-color': roadColor('quiet'), 'line-width': roadWidth('quiet') } }, before);
  // The incoming look's streets while the story cross-fades two steps (showLooks, D126).
  map.addLayer({ id: 'roads-b-casing', type: 'line', source: 'roads', 'source-layer': 'blocks', layout: { ...rl, visibility: 'none' },
    paint: { 'line-color': PAPER, 'line-opacity': 0, 'line-width': zw(1.4, 4, 10) } }, before);
  map.addLayer({ id: 'roads-b', type: 'line', source: 'roads', 'source-layer': 'blocks', layout: { ...rl, visibility: 'none' },
    paint: { 'line-color': roadColor('quiet'), 'line-width': roadWidth('quiet'), 'line-opacity': 0 } }, before);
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
  map.addLayer({ id: 'leg-line', type: 'line', source: 'leg', layout: rl, paint: line }, before);

  if (state.have.basemap && map.getSource('openmaptiles')) {
    // 3D buildings in paper tones from the basemap's own building layer (OpenMapTiles render_height, D157).
    const h = ['to-number', ['coalesce', ['get', 'render_height'], 6], 6];
    map.addLayer({ id: 'buildings-3d', type: 'fill-extrusion', source: 'openmaptiles', 'source-layer': 'building', minzoom: 14,
      filter: ['!=', ['get', 'hide_3d'], true],
      paint: { 'fill-extrusion-color': ['interpolate', ['linear'], h, 3, '#EDE3D1', 12, '#E2D5BE', 40, '#CDBDA2'],
        'fill-extrusion-height': h, 'fill-extrusion-base': ['to-number', ['coalesce', ['get', 'render_min_height'], 0], 0],
        'fill-extrusion-opacity': ['interpolate', ['linear'], ['zoom'], 14, 0, 14.6, 0.88] } });
  }

  map.addSource('poles', { type: 'vector', url: tileUrl('poles') });
  map.addLayer({ id: 'poles-all', type: 'circle', source: 'poles', 'source-layer': 'poles', minzoom: 14, layout: hidden,
    paint: { 'circle-radius': ['interpolate', ['linear'], ['zoom'], 14, 1.6, 16, 2.6, 18, 4.5],
      'circle-color': PENCIL, 'circle-stroke-color': PAPER, 'circle-stroke-width': 0.8 } });
  map.addSource('route-poles', { type: 'geojson', data: emptyFC() });
  // Counted poles and trees sit UNDER the route line, so they never hide it.
  map.addLayer({ id: 'poles-route', type: 'circle', source: 'route-poles', layout: hidden,
    paint: { 'circle-radius': ['interpolate', ['linear'], ['zoom'], 12, 2.2, 15, 3.8, 18, 6.5],
      'circle-color': POLE_DOT, 'circle-stroke-color': COFFEE, 'circle-stroke-width': 1.2 } }, 'leg-line');
  map.addSource('route-trees', { type: 'geojson', data: emptyFC() });
  map.addLayer({ id: 'route-trees', type: 'circle', source: 'route-trees', layout: hidden,
    paint: { 'circle-radius': ['interpolate', ['linear'], ['zoom'], 12, 2.2, 15, 3.8, 18, 6.5],
      'circle-color': TREE_DOT, 'circle-stroke-color': PAPER, 'circle-stroke-width': 1.2 } }, 'leg-line');

  // Homes you can click (browse and free map): small coffee dots from zoom 14.5.
  // Every home of the city as vector tiles (z15, over-zoomed above): c = shard cell, k = index in it (D156).
  map.addSource('homes', { type: 'vector', url: tileUrl('homes') });
  map.addLayer({ id: 'homes', type: 'circle', source: 'homes', 'source-layer': 'homes', minzoom: 15, layout: hidden,
    paint: { 'circle-radius': ['interpolate', ['linear'], ['zoom'], 15, 2.6, 17, 5.5], 'circle-color': COFFEE,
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
/** Whole blocks driven (walkRoute never includes the exit block itself). */
const drivenBlocks = (r) => [...((r && r.blocks) || [])];
const legHasLength = (r) => !!(r && Array.isArray(r.first_leg) && r.first_leg.length >= 2 && metres(r.first_leg[0], r.first_leg.at(-1)) > 1);
function routeBlockIds(r, { withEnds = true } = {}) {
  if (!r) return [];
  const ids = drivenBlocks(r);
  if (withEnds && r.first_block != null && legHasLength(r) && r.first_block !== r.exit_id && !ids.includes(r.first_block)) ids.unshift(r.first_block);
  return ids;
}
const routeBlockCount = (r) => routeBlockIds(r).length;
/** Home already on the feeder: no street to drive (empty blocks, first leg without length). */
const zeroRoute = (r) => !!r && !drivenBlocks(r).length && !legHasLength(r);
/** Exit wording from the walked route: name ("North Freeway Frontage Road (I-45 feeder)", or
 *  "I-610 on-ramp from Fulton Street"), highway ("I-45") and kind (feeder | ramp). */
const exitShort = (r) => (r.exitKind === 'feeder' ? `${r.exitHwy || 'freeway'} feeder` : r.exitName || r.exit);
const exitPlain = (r) => { const m = String(r.exit || '').match(/^(.*?)\s*\(([^)]+)\)\s*$/); return m ? `${m[1]}, the ${m[2]}` : `the ${r.exit}`; };
/** Route-end label: "To I-610". */
const exitTo = (r) => `To ${r && r.exitHwy ? r.exitHwy : 'the freeway'}`;
const curRoute = () => (state.selected && state.routeInfo && !state.routeInfo.none ? state.routeInfo : null);
const noRoute = () => (state.selected && state.routeInfo && state.routeInfo.none ? state.routeInfo : null);

/** Show the selected home's route: the first leg and every driven block from the shard data (no tiles
 *  needed, so it is complete at any zoom), plus the counted trees and poles. */
function setRoute(r) {
  const ids = r ? drivenBlocks(r) : [];
  const lines = r && !zeroRoute(r) ? r.legs.map((l) => l.coords).filter((c) => c.length >= 2) : [];
  state.route = { ids, lines, complete: true, poles: (r && r.poles) || emptyFC(), trees: (r && r.trees) || emptyFC() };
  const feats = [];
  const line = (coords) => feats.push({ type: 'Feature', properties: {}, geometry: { type: 'LineString', coordinates: coords } });
  if (r && !zeroRoute(r)) {
    const a = state.selected;
    if (a && lines.length && metres([a.lon, a.lat], lines[0][0]) > 1) line([[a.lon, a.lat], lines[0][0]]);
    for (const l of lines) line(l);
  }
  state.map.getSource('leg')?.setData({ type: 'FeatureCollection', features: feats });
  state.map.getSource('route-trees')?.setData(state.route.trees);
  state.map.getSource('route-poles')?.setData(state.route.poles);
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
  if (a && r && kinds.includes('exit') && Array.isArray(r.exit_lonlat) && !zeroRoute(r)) add('exit', r.exit_lonlat, { label: exitTo(r).replace(/ /g, '\u00a0'), prio: 1, rot: exitBearing(r) });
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
  const lineLayers = ['roads', 'leg-line', 'flood-pieces'].filter((id) => map.getLayer(id) && map.getLayoutProperty(id, 'visibility') !== 'none');
  let best = null;
  cands.forEach(([an, off], i) => {
    const ax = at.x + off[0] * fs, ay = at.y + off[1] * fs;
    const x0 = an.endsWith('left') ? ax : an.endsWith('right') ? ax - tw : ax - tw / 2;
    const y0 = an.startsWith('top') ? ay : an.startsWith('bottom') ? ay - th : ay - th / 2;
    const box = [x0 - 2, y0 - 2, x0 + tw + 2, y0 + th + 2];
    const outside = Math.max(0, view[0] - box[0]) + Math.max(0, box[2] - view[2]) + Math.max(0, view[1] - box[1]) + Math.max(0, box[3] - view[3]);
    const hits = placed.filter((o) => (o.box ? overlaps(o.box, box) : circleHitsBox(o, box))).length;
    let streets = 0;
    try { streets = new Set(map.queryRenderedFeatures([[box[0], box[1]], [box[2], box[3]]], { layers: lineLayers }).map((q) => q.properties?.id ?? q.layer.id)).size; } catch { /* layers not ready */ }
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
      let bottom = Math.round(cardH + stepPadBottom + 40); // the card's resting top, plus a margin for resting a little past the step (R13-1)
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
/** Fit a box with a pitch and bearing. Zoom is fitted flat, then eased out a little for steep pitches.
 *  Reduced motion means no animation (a jump), never a flat map: pitch and bearing are kept (D125). */
function fitView(bbox, { maxZoom = 16.5, pitch = 0, bearing: br = 0, duration = 1200 } = {}) {
  if (!bbox) return;
  const map = state.map;
  const [w, s, e, n] = bbox;
  const pad = 0.0003;
  const box = [[w - pad, s - pad], [e + pad, n + pad]];
  const pd = padding();
  let cam;
  try { cam = map.cameraForBounds(box, { padding: pd, maxZoom, bearing: br }); } catch { cam = null; }
  if (!cam) return;
  let { center, zoom } = cam;
  if (pitch > 0) ({ center, zoom } = pitchedFit([[w - pad, s - pad], [e + pad, s - pad], [e + pad, n + pad], [w - pad, n + pad]], center, zoom, pitch, br, pd, maxZoom));
  map.easeTo({ center, zoom, bearing: br, pitch, duration: REDUCED_MOTION ? 0 : duration, essential: true });
}
/** MapLibre fits a box flat; tilted, the near side grows and the far side shrinks, so a flat fit can put
 *  the route under a phone's card (review R12-1). Try the tilted camera with synchronous jumps (nothing is
 *  drawn in between; the view is put back before returning), measure where the box corners land on screen,
 *  and move the centre and zoom until the box fills the free area inside the padding. */
function pitchedFit(corners, center, zoom, pitch, br, pd, maxZoom) {
  const map = state.map, cv = map.getCanvas();
  const W = cv.clientWidth, H = cv.clientHeight;
  const area = [pd.left, pd.top, W - pd.right, H - pd.bottom];
  const ax = (area[0] + area[2]) / 2, ay = (area[1] + area[3]) / 2;
  const prev = { center: map.getCenter(), zoom: map.getZoom(), pitch: map.getPitch(), bearing: map.getBearing() };
  state.fitting = true;
  zoom -= pitch / 110;
  try {
    for (let i = 0; i < 6; i++) {
      map.jumpTo({ center, zoom, pitch, bearing: br });
      const ps = corners.map((c) => map.project(c));
      const xs = ps.map((q) => q.x), ys = ps.map((q) => q.y);
      const bx0 = Math.min(...xs), bx1 = Math.max(...xs), by0 = Math.min(...ys), by1 = Math.max(...ys);
      const k = Math.min((area[2] - area[0]) / Math.max(1, bx1 - bx0), (area[3] - area[1]) / Math.max(1, by1 - by0));
      const dx = (bx0 + bx1) / 2 - ax, dy = (by0 + by1) / 2 - ay;
      const c = map.unproject([W / 2 + dx, H / 2 + dy]);
      center = [c.lng, c.lat];
      const nz = Math.min(maxZoom, zoom + Math.log2(k));
      const done = Math.abs(nz - zoom) < 0.01 && Math.hypot(dx, dy) < 1.5;
      zoom = nz;
      if (done) break;
    }
  } catch { /* keep the last estimate */ } finally {
    map.jumpTo(prev);
    state.fitting = false;
  }
  return { center, zoom };
}
function routeBbox() {
  const a = state.selected;
  if (!a) return cityBbox();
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
  if (!a) return cityBbox();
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
/** The whole city: the cells that have homes (index.json). */
function cityBbox() {
  if (state._city) return state._city;
  const g = state.index.grid;
  let b = null;
  for (const [key, c] of Object.entries(state.index.cells)) {
    if (!(c.nh > 0)) continue;
    const [x, y] = cellOrigin(key);
    b = unionBbox(b, [x, y, x + g.d, y + g.d]);
  }
  return (state._city = b || [-95.6, 29.6, -95.1, 30.0]);
}
/** Starting point: a tilted view (START_PITCH) from the home toward the route end. */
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
  fitView(bboxOf([at(-60, -70), at(-60, 70), at(200, -70), at(200, 70)]), { maxZoom: 17.6, pitch: START_PITCH, bearing: br, duration: 1500 });
}
/** Average of two bearings, the shorter way round. */
const mixBearing = (b1, b2) => (b1 + ((((b2 - b1 + 540) % 360) - 180) / 2) + 360) % 360;
const easeP = (opts) => new Promise((res) => { state.map.once('moveend', res); state.map.easeTo({ ...opts, essential: true }); });
/** Route summary: fly along the route from home to the exit, then show the whole route. */
async function flyAlong(token) {
  const a = state.selected;
  const r = curRoute();
  const home = a ? [a.lon, a.lat] : null;
  // Reduced motion: no flight, but the same tilted end view (D125).
  // Reduced motion, or the flight already shown for this home (scrolling back and forth): the end view only.
  if (!a || !r || zeroRoute(r) || REDUCED_MOTION || !Array.isArray(r.exit_lonlat) || state.flown === a.id) { summaryView(); return; }
  state.flown = a.id;
  const keys = [home];
  // A short first leg would swing the camera one way and straight back (review R12-4): skip it.
  if (legHasLength(r) && metres(home, r.first_leg.at(-1)) > 80) keys.push(r.first_leg.at(-1));
  // Long routes (citywide, up to ~16 mi): follow the route through points at 1/3 and 2/3 of its length,
  // higher up, so the flight stays over the route instead of cutting across (D160).
  const path = r.legs.flatMap((l) => l.coords);
  let total = 0;
  for (let i = 1; i < path.length; i++) total += metres(path[i - 1], path[i]);
  if (total > 2000) {
    let acc = 0, j = 1;
    for (const f of [1 / 3, 2 / 3]) {
      while (j < path.length - 1 && acc + metres(path[j - 1], path[j]) < f * total) acc += metres(path[j - 1], path[j++]);
      if (metres(keys.at(-1), path[j]) > 300) keys.push(path[j]);
    }
  }
  keys.push(r.exit_lonlat);
  const span = Math.max(metres(home, r.exit_lonlat), total / 2);
  const zoom = span > 6000 ? 14.2 : span > 2500 ? 15.2 : span > 900 ? 16.2 : 16.8;
  // Look-ahead bearings: each key faces the rest of the route (half its next leg, half the route end), and
  // the camera turns at most 60 degrees between keys, the shorter way.
  let last = null;
  for (let i = 0; i < keys.length; i++) {
    const next = keys[Math.min(i + 1, keys.length - 1)];
    let br = i < keys.length - 1 ? mixBearing(bearing(keys[i], next), bearing(keys[i], r.exit_lonlat)) : bearing(keys[Math.max(0, i - 1)], keys[i]);
    if (last != null) { const d = ((br - last + 540) % 360) - 180; br = last + Math.max(-60, Math.min(60, d)); }
    last = br;
    const d = i ? metres(keys[i - 1], keys[i]) : 0;
    await easeP({ center: keys[i], zoom, pitch: 58, bearing: br, duration: i ? Math.min(3200, 900 + d * 4) : 1100, easing: (t) => t });
    if (token !== state.camToken) return;
  }
  summaryView(1400);
}
/** Route summary end view: the whole route, tilted, looking from the home toward the route end. */
function summaryView(duration = 1200) {
  const a = state.selected;
  const r = curRoute();
  const end = a && r && !zeroRoute(r) && Array.isArray(r.exit_lonlat) ? r.exit_lonlat : null;
  fitView(routeBbox(), { pitch: isPhone() ? SUMMARY_PITCH_PHONE : SUMMARY_PITCH, bearing: end ? bearing([a.lon, a.lat], end) : 0, maxZoom: 17, duration });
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
const NUM_RE = /^\d+[a-z]?$/;
/** A typed word matches a label word it starts ("oak" -> "oaks"); a known long form also matches its
 *  abbreviation, but only as a whole word ("south" -> "s", never "sage"; R17-2). */
const tokMatch = (toks, t) => { const f = ABBR[t]; return toks.some((w) => w.startsWith(t) || (f && w === f)); };
// Words before a number that make it part of a road name ("FM 1960", "SH 6", "US 90"), not a house number (R17-3).
const SHORT_ROAD = new Set(['i', 'ih', 'loop', 'spur']);
const ROAD_PREFIX = new Set(['fm', 'sh', 'us', 'cr', 'hwy', 'highway', 'spur', 'i', 'ih', 'loop', 'state', 'county', 'rm', 'rr', 'farm-to-market']);
/** Possible house numbers in the query: a number token, alone or with up to 3 short tokens after it
 *  ("2407 b", "412 8", "1234 1/2", "911 a&b"), since 8,000+ homes have such numbers (R17-1). Each comes
 *  with the other tokens, which must name the street. */
function numberCandidates(qt, roadNumbers = true) {
  const out = [];
  qt.forEach((t, i) => {
    // After "I", "Loop" or "Spur" only a short number is the road's ("I 45", "Loop 610"); "Ave I 7140" is a house.
    const road = roadNumbers && i > 0 && ROAD_PREFIX.has(qt[i - 1]) && !(SHORT_ROAD.has(qt[i - 1]) && t.length > 3);
    if (!NUM_RE.test(t) || road) return;
    for (let j = i; j < Math.min(qt.length, i + 4); j++) {
      if (j > i && !/^<\w+>$/.test(qt[j]) && (qt[j].length > 3 || (qt[j].length > 1 && ROAD_PREFIX.has(qt[j])))) break; // "2810 I" is a number, "<Null>" a data oddity
      out.push({ n: qt.slice(i, j + 1).join(' '), rest: [...qt.slice(0, i), ...qt.slice(j + 1)] });
    }
  });
  return out;
}
const numKey = (num) => rawTokens(num).join(' ');
/** Cells of a street whose house-number range can hold a number starting with `n` (the user may still
 *  be typing it: "48" can become 4810). */
function cellsForNumber(ranges, n) {
  const p = parseInt(n, 10);
  return ranges.filter(([, lo, hi]) => {
    for (let m = 1, k = 0; k < 7 && p * m <= hi; m *= 10, k++) if (p * m + m - 1 >= lo) return true;
    return false;
  });
}
const SEARCH_SHARDS = 6; // homes shards fetched per query at most (~140 KB each, cached)
/** Address search over the whole city (D154): street names from search.json, then the homes shards of
 *  the cells whose number range fits. Tokens in any order ("oaks 4810 avenue"). Without a house
 *  number it suggests streets. Returns { homes, streets, more }. */
async function searchAddresses(q, limit = 8) {
  const s = await loadSearch();
  const qt = rawTokens(q);
  if (!qt.length) return { homes: [], streets: [] };
  const streetsFor = (rest) => {
    if (!rest.length) return [];
    const nq = normalize(rest.join(' '));
    const out = [];
    for (const st of s.list) if (rest.every((t) => tokMatch(st.toks, t))) out.push({ st, starts: st.norm.startsWith(nq) ? 0 : 1 });
    out.sort((x, y) => x.starts - y.starts || x.st.label.length - y.st.label.length || x.st.label.localeCompare(y.st.label));
    return out;
  };
  // Every number-looking token (and the short tokens after it) could be the house number.
  let plans = [], streetHit = false;
  const planFor = (cands) => {
    for (const { n, rest } of cands) {
      for (const { st, starts } of streetsFor(rest)) {
        streetHit = true;
        const cells = cellsForNumber(st.cells, n).map(([ci]) => s.cells[ci]);
        if (cells.length) plans.push({ n, st, starts, cells, words: rest.length });
      }
    }
  };
  planFor(numberCandidates(qt));
  // Street first, with a street ending in a road word: "Mystic Trail Loop 438", "Beaumont Highway 12000".
  // When reading the number as the road's names no street, read it as the house number (R18-1).
  if (!plans.length && !streetsFor(qt).length) planFor(numberCandidates(qt, false));
  if (!plans.length) {
    // No house number found: list the streets (road-name numbers such as "FM 1960" are part of them).
    const streets = streetHit ? [] : streetsFor(qt).slice(0, limit).map((x) => x.st);
    return { homes: [], streets, streetHit };
  }
  // Streets that use more of the typed words first ("100 n main": North Main before Main with number "100 n").
  plans.sort((x, y) => y.words - x.words || x.starts - y.starts || x.st.label.length - y.st.label.length);
  const want = new Set();
  const used = [];
  for (const pl of plans) {
    const add = pl.cells.filter((c) => !want.has(c));
    if (want.size + add.length > SEARCH_SHARDS && used.length) break;
    add.forEach((c) => want.add(c));
    used.push(pl);
  }
  const sh = new Map(await Promise.all([...want].map(async (c) => [c, await loadShard('homes', c)])));
  const found = new Map(); // id -> best match (a home can match "1106" and, better, "1106 p")
  for (const pl of used) {
    const n = pl.n;
    for (const c of pl.cells) {
      const h = sh.get(c);
      if (!h) continue;
      const si = h._st ||= new Map(h.streets.map((x, i) => [x, i]));
      const st = si.get(pl.st.label);
      if (st == null) continue;
      for (let k = 0; k < h.n; k++) {
        if (h.st[k] !== st) continue;
        const num = numKey(h.num[k]);
        if (!num.startsWith(n)) continue;
        const id = `${c}/${k}`, exact = num === n ? 0 : 1, prev = found.get(id);
        if (!prev || exact < prev.exact || (exact === prev.exact && pl.starts < prev.starts)) found.set(id, { h: prev ? prev.h : homeOf(h, k), exact, starts: pl.starts });
      }
    }
  }
  const out = [...found.values()];
  out.sort((x, y) => x.exact - y.exact || x.starts - y.starts || x.h.label.localeCompare(y.h.label, 'en', { numeric: true }) || x.h.zip.localeCompare(y.h.zip));
  return { homes: out.slice(0, limit).map((x) => x.h), streets: [], streetHit: true, more: out.length > limit };
}
/** A home by its label (deep links: ?addr=4810 Avenue of Oaks Street[&zip=77009]). */
async function homeByLabel(label, zip) {
  const { homes } = await searchAddresses(label, 40);
  const L = String(label).trim().toLowerCase();
  const m = homes.filter((h) => h.label.toLowerCase() === L);
  return m.find((h) => !zip || h.zip === zip) || m[0] || null;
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
  const close = () => { shownQ = null; list.hidden = true; input.setAttribute('aria-expanded', 'false'); input.removeAttribute('aria-activedescendant'); active = -1; };
  const paint = () => {
    [...list.children].forEach((li, i) => li.setAttribute('aria-selected', i === active ? 'true' : 'false'));
    if (active >= 0 && list.children[active]) { input.setAttribute('aria-activedescendant', list.children[active].id); list.children[active].scrollIntoView({ block: 'nearest' }); }
  };
  let seq = 0;
  let timer = 0;
  let shownQ = null;
  const show = (html) => { list.innerHTML = html; list.hidden = false; input.setAttribute('aria-expanded', 'true'); };
  const render = async () => {
    const q = input.value;
    const my = ++seq;
    if (!q.trim()) { items = []; close(); return; }
    let res;
    input.setAttribute('aria-busy', 'true');
    try { res = await searchAddresses(q); } catch (e) {
      console.warn('[search]', e);
      if (my === seq) { items = []; show('<li class="empty" role="option" aria-disabled="true">Search is not available right now. Check your connection and try again.</li>'); input.removeAttribute('aria-busy'); }
      return;
    }
    if (my !== seq) return;
    input.removeAttribute('aria-busy');
    shownQ = q;
    items = [...res.homes.map((h) => ({ home: h })), ...res.streets.map((st) => ({ street: st.label }))];
    const opt = (i, body) => `<li id="${listId}-o${i}" role="option" data-i="${i}">${body}</li>`;
    show(items.length
      ? items.map((it, i) => {
        if (it.street) return opt(i, `<span>${highlight(it.street, q)}</span><span class="area">add a house number</span>`);
        const area = state.areaById.get(it.home.area_id);
        return opt(i, `<span>${highlight(it.home.label, q)}</span>${area ? `<span class="area">${esc(areaShort(area))}</span>` : it.home.zip ? `<span class="area">${esc(it.home.zip)}</span>` : ''}`);
      }).join('')
      : `<li class="empty" role="option" aria-disabled="true">${!rawTokens(q).some((t) => !NUM_RE.test(t)) ? 'Type a house number and a street name'
        : res.streetHit ? 'No home with that house number on this street in the map data.'
        : 'No matching street in the map data. Check the spelling.'}</li>`);
    active = items.length ? 0 : -1;
    paint();
  };
  const schedule = () => { clearTimeout(timer); timer = setTimeout(render, 90); };
  const choose = (i) => {
    const it = items[i];
    if (!it) return;
    if (it.street) { input.value = `${it.street} `; input.focus(); render(); return; } // street chosen: now the number
    input.value = it.home.label; close(); input.blur(); onChoose(it.home);
  };
  input.addEventListener('input', schedule);
  input.addEventListener('keydown', (e) => {
    if (e.key === 'ArrowDown') { e.preventDefault(); if (list.hidden) render(); else { active = Math.min(items.length - 1, active + 1); paint(); } }
    else if (e.key === 'ArrowUp') { e.preventDefault(); active = Math.max(0, active - 1); paint(); }
    else if (e.key === 'Enter') {
      e.preventDefault();
      clearTimeout(timer);
      // Enter right after typing: wait for this query's results, then take the first.
      if (!list.hidden && shownQ === input.value) choose(active >= 0 ? active : 0);
      else render().then(() => choose(active >= 0 ? active : 0));
    }
    else if (e.key === 'Escape') close();
  });
  list.addEventListener('mousedown', (e) => { const li = e.target.closest('li[data-i]'); if (li) { e.preventDefault(); choose(+li.dataset.i); } });
  input.addEventListener('blur', () => setTimeout(close, 150));
}

// ---------------------------------------------------------------- phases
function setUrl(fn) { const url = new URL(location.href); fn(url.searchParams); history.replaceState(null, '', url); }
function setPhase(phase) {
  state.phase = phase;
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
  fitView(cityBbox(), { maxZoom: 12, duration: REDUCED_MOTION ? 0 : 800 });
  setTimeout(() => $('search').focus(), 50);
}
function showAreaOutline(areaId) { state.map.setFilter('area-line', ['==', ['get', 'area_id'], areaId || '']); }

/** Choose a home: walk its route through the block shards and find its nearest places (both lazy,
 *  cached), then show it. Resolves false if another home was chosen meanwhile or loading failed. */
async function selectAddress(a) {
  const tok = ++state.selToken;
  document.body.classList.add('busy');
  let ri, near;
  try {
    [ri, near] = await Promise.all([
      walkRoute(a).catch((e) => { console.warn('[route]', e); return { none: 'error' }; }),
      nearestPlaces(a).catch((e) => { console.warn('[places]', e); return {}; }),
      loadAreas().catch((e) => console.warn('[areas]', e)),
    ]);
  } finally { if (tok === state.selToken) document.body.classList.remove('busy'); }
  if (tok !== state.selToken) return false;
  if (ri.none === 'error') { toast('The route data could not be loaded. Check your connection and try again.', 6000); return false; }
  a.nearest = near;
  state.selected = a;
  state.routeInfo = ri;
  setUrl((p) => { p.set('addr', a.label); if (a.zip) p.set('zip', a.zip); else p.delete('zip'); });
  setRoute(curRoute());
  const area = state.areaById.get(a.area_id);
  showAreaOutline(area ? area.properties.area_id : '');
  fillRouteCard();
  return true;
}
async function startStoryForAddress(a) { if (await selectAddress(a)) startStory(); }

function startStory() {
  setPhase('story');
  fillStoryText();
  window.scrollTo(0, 0);
  state.activeStep = null;
  state.ptsArgs = null;
  state.flown = null;
  state.switchY = -1e9;
  for (const c of document.querySelectorAll('.step .card')) { c.style.opacity = ''; c.style.transform = ''; c.dataset.ty = ''; }
  activateStep('start');
  updateStory();
  document.querySelector('.step[data-step="start"] .card').focus({ preventScroll: true });
  const jump = params.get('step');
  if (jump) { params.delete('step'); setTimeout(() => document.querySelector(`.step[data-step="${jump}"]`)?.scrollIntoView({ block: 'center' }), REDUCED_MOTION ? 0 : 1600); }
}

function enterFree() {
  state.camToken++;
  setPhase('free');
  window.scrollTo(0, 0);
  $('fixture-banner-2').hidden = !state.fixture && !state.meta?.cut;
  const m = params.get('mode');
  setMode(['exposure', 'flood', 'trees', 'poles', 'hierarchy'].includes(m) ? m : state.mode || 'exposure');
  if (isPhone() && !state.panelSeen && state.selected) $('panel-toggle').click(); // phones: fold the panel once a home is shown
  state.panelSeen = true;
  if (!state.selected) showAreaOutline('');
  pickHint();
  setPoints(state.selected ? ['exit', 'nearest'] : []);
  if (state.selected) {
    $('search2').value = state.selected.label;
    fitView(nearestBbox(), { maxZoom: 16 });
    state.map.once('idle', () => { if (state.phase !== 'free') return; setPoints(['exit', 'nearest']); renderLegend(); });
  }
  else fitView(cityBbox(), { maxZoom: 12 });
}
/** Below zoom 15 homes are not drawn: the hint says so (D156). */
function pickHint() {
  const el = $('pick-hint');
  if (!el || !state.map) return;
  const near = state.map.getZoom() >= 15;
  el.textContent = !near ? 'Zoom in to click a home (or click the map to zoom in there).'
    : state.selected ? 'Click another home to plan its route out.' : 'Click a home to plan its route out.';
  el.classList.toggle('zoom', !near);
}

// ---------------------------------------------------------------- story
const FLAT = 20; // low pitch for the hazard steps: street colors stay readable (D125)
const START_PITCH = 55; // Starting point: tilted, looking from the home toward the route end
const SUMMARY_PITCH = 45; // route summary end view
const SUMMARY_PITCH_PHONE = 38; // phones: the map above the card is short, so a little flatter (R12-1)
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
const stepLook = (name) => { const c = STEPS[name]; return { paint: c.paint, route: c.route, points: c.points, drape: !!c.drape }; };
/** The step whose card is most in view becomes active (at the midpoint of the cross-fade): its camera
 *  move, legend and text. The layers themselves follow the scroll in updateStory(). */
function activateStep(name) {
  if (state.activeStep === name) return;
  state.activeStep = name;
  const cfg = STEPS[name];
  state.paint = cfg.paint;
  state.look = stepLook(name);
  document.querySelectorAll('.step').forEach((s) => s.classList.toggle('active', s.dataset.step === name));
  document.body.classList.toggle('export-ready', name === 'end');
  const tok = ++state.camToken;
  cfg.cam(tok);
  state.map.once('idle', () => {
    if (state.phase !== 'story' || state.activeStep !== name) return;
    renderStoryLegends();
  });
  renderStoryLegends();
}
function refitStep() {
  if (state.phase !== 'story' || !state.activeStep || state.activeStep === 'route') return;
  STEPS[state.activeStep].cam(++state.camToken);
}
/** Scroll-linked story (D126). Each card's opacity follows how much of it is on screen (0.25 -> 1).
 *  The two most visible neighbouring cards set the map: t = share of the later one's visibility, so the
 *  map cross-fades from one step's look to the next exactly as its card comes in, and the step switches
 *  (camera, legend) at t = 0.5. Runs once per animation frame at most. */
function updateStory() {
  if (state.phase !== 'story') return;
  const H = window.innerHeight;
  const cards = [...document.querySelectorAll('.step .card')];
  const vis = cards.map((c) => {
    const r = c.getBoundingClientRect();
    const ty = +c.dataset.ty || 0; // ignore our own lift
    const seen = Math.min(r.bottom - ty, H) - Math.max(r.top - ty, 0);
    return Math.max(0, Math.min(1, seen / Math.max(1, Math.min(r.height, H))));
  });
  cards.forEach((c, i) => {
    const v = vis[i];
    const op = (0.25 + 0.75 * v).toFixed(3);
    const ty = REDUCED_MOTION ? 0 : Math.round((1 - v) * 140) / 10;
    if (c.style.opacity !== op) c.style.opacity = op;
    if (+c.dataset.ty !== ty) { c.dataset.ty = ty; c.style.transform = ty ? `translateY(${ty}px)` : ''; }
  });
  const best = Math.max(...vis);
  if (!(best > 0)) return;
  const i = vis.indexOf(best);
  const j = (vis[i + 1] ?? -1) >= (vis[i - 1] ?? -1) ? i + 1 : i - 1;
  const lo = Math.min(i, j), hi = Math.max(i, j);
  const raw = vis[hi] / (vis[lo] + vis[hi]);
  const t = raw * raw * (3 - 2 * raw); // smoothstep: calm at both ends
  const names = cards.map((c) => c.closest('.step').dataset.step);
  // Switch at t = 0.5, but not back within 80 px of scrolling from the last switch (unless the fade is
  // nearly done), so a finger resting near a midpoint does not flip the step and restart its camera (R12-2).
  const cur = names.indexOf(state.activeStep);
  let pick = t >= 0.5 ? hi : lo;
  if (pick !== cur && (cur === lo || cur === hi) && t > 0.1 && t < 0.9 && Math.abs(window.scrollY - state.switchY) < STEP_DEADBAND) pick = cur;
  if (pick !== cur) state.switchY = window.scrollY;
  activateStep(names[pick]);
  const a = stepLook(names[lo]), b = stepLook(names[hi]);
  const kinds = [...new Set([...a.points, ...b.points])];
  if (state.ptsArgs?.join() !== kinds.join()) setPoints(kinds);
  showLooks(a, b, t);
}
const STEP_DEADBAND = 80; // px of scrolling before a step switch can be undone
let storyFrame = 0;
function onStoryScroll() {
  if (storyFrame || state.phase !== 'story') return;
  storyFrame = requestAnimationFrame(() => { storyFrame = 0; updateStory(); });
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
  // Scroll, and touch moves on phones (some browsers batch scroll events during a swipe).
  window.addEventListener('scroll', onStoryScroll, { passive: true });
  window.addEventListener('touchmove', onStoryScroll, { passive: true });
  window.addEventListener('resize', onStoryScroll);
}

// ---------------------------------------------------------------- legends (scale-aware)
const li = (sw, label) => `<li>${sw}${esc(label)}</li>`;
const swLine = (c, w = 4, edge = false) => `<span class="sw-line${edge ? ' edged' : ''}" style="border-top-color:${c};border-top-width:${w}px"></span>`;
const swDot = (c, s) => `<span class="sw-dot" style="--c:${c}${s ? `;--s:${s}` : ''}"></span>`;
const swFill = (c, o = 1) => `<span class="sw-fill" style="background:${c};opacity:${o}"></span>`;
const swIcon = (name) => `<span class="sw-icon"><img src="${ICONS[name]}" alt=""></span>`;
const swRoute = () => '<span class="sw-route"></span>';
/** Legend rows for what is drawn right now, at this zoom. */
function legendRows() {
  const rows = [];
  const p = state.paint;
  // While the story cross-fades, a layer of the other step may be drawn: list only this step's look.
  const strength = state.look ? overlays(state.look) : {};
  const vis = (id) => layerShown(id) && (strength[id] ?? 1) > 0;
  // Street tiles start at zoom 10 (12 in the test cut): below that the city view has no street colors (R17-4).
  const roadsMin = state.map.getSource('roads')?.minzoom ?? 0;
  if (state.map.getZoom() < roadsMin && p !== 'quiet' && p !== 'poles') {
    rows.push(`<li class="muted">${swLine(QUIET, 3)}Zoom in to see the street colors</li>`);
  } else {
    if (p === 'exposure') for (const x of [...EXPO].reverse()) rows.push(li(swLine(x.color, x.level === 'high' ? 6 : 4, true), `${x.label} exposure`));
    if (p === 'hierarchy') for (const x of [...HIER].reverse()) rows.push(li(swLine(x.color, 1 + x.rank), x.label));
    if (p === 'trees') {
      rows.push(li(swLine('#2F4A2A', 5, true), 'Street with many tall trees'), li(swLine('#A9BE8C', 3, true), 'Street with few trees'));
      if (vis('canopy')) rows.push(li(swFill(CANOPY), 'Tree canopy (taller is darker)'));
      if (vis('route-trees') && state.route.trees.features.length) rows.push(li(swDot(TREE_DOT), 'Tree counted along your route'));
    }
    if (p === 'flood') {
      for (const z of FLOOD_ZONES) rows.push(li(swLine(z.color, 5, true), `Street in a ${z.label.replace(/^Community flooding$/, 'community flooding area')}`.replace('in a Floodway', 'in the floodway')));
      if (vis('flood-fill')) rows.push(li(swFill(FLOOD_ZONES[1].color, 0.35), 'Shaded: flood zone area (color by zone)'));
      rows.push(li(swLine(DIM, 3), 'Not in a flood zone'));
    }
  }
  if (p === 'poles') {
    if (vis('poles-route') && state.route.poles.features.length) rows.push(li(swDot(POLE_DOT, COFFEE), 'Utility pole counted along your route'));
    if (vis('poles-all')) rows.push(li(swDot(PENCIL), 'Other utility pole'));
    else rows.push(`<li class="muted">${swDot(PENCIL)}Zoom in to see all utility poles</li>`);
  }
  const r = curRoute();
  if (state.selected) rows.push(li(swIcon('house'), 'Your home'));
  if (r && !zeroRoute(r) && vis('leg-line')) rows.push(li(swRoute(), 'Your route out'));
  const want = (state.look && state.look.points) || ['exit', 'nearest'];
  const k = new Set([...(state.ptsKinds || [])].filter((x) => want.includes(x === 'exit' ? 'exit' : 'nearest') || x === 'home'));
  if (k.has('exit')) rows.push(li(swIcon('arrow'), `${exitTo(r)}: where your route meets the freeway`));
  if (k.has('gas')) rows.push(li(swIcon('pump'), 'Gas station'));
  if (k.has('grocery') || k.has('edge')) rows.push(li(swIcon('basket'), 'Supermarket'));
  if (k.has('edge')) rows.push(li(swIcon('offmap'), 'Supermarket off this map (pointer at the edge)'));
  if (vis('homes')) rows.push(li(swDot(COFFEE), 'Home: click to plan its route out'));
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
/** Honest wording for a home without a route (D158): why, in the map data's terms. Never "closed". */
const NO_ROUTE = {
  far: 'The map data has no drivable street within 600 ft of this address, so there is no route out to show.',
  broken: 'The route for this address could not be followed through the map data, so it is not shown.',
  cut: 'The street at this address does not connect to a freeway entry in the map data (for example a one-way or private road), so there is no route out to show.',
};
const noRouteText = (nr) => NO_ROUTE[nr && nr.none] || NO_ROUTE.cut;
function fillStoryText() {
  const a = state.selected;
  if (!a) return;
  const area = state.areaById.get(a.area_id);
  const areaName = areaShort(area);
  const rr = curRoute();
  const zero = zeroRoute(rr);
  const r = zero ? null : rr;
  const c = (r && r.counts) || null;
  const nr = noRoute();
  const onFeeder = zero ? `Your home is right on ${exitPlain(rr)}, so you are already at freeway access.`
    : nr ? 'With no route to show, nothing is counted here.' : '';
  const noStreet = nr ? '<small>No route to count along</small>' : '<small>No street to drive before the freeway</small>';

  $('s-start-title').textContent = a.label;

  // Route summary
  $('s-route-title').textContent = zero ? `On the ${exitShort(rr)}` : nr ? 'No route to show' : 'Your route out';
  $('s-route-text').innerHTML = zero
    ? esc(onFeeder)
    : r
    ? `Your route out of ${esc(areaName)} runs <strong>${dist(r.length_ft)}</strong> (${plural(routeBlockCount(r), 'block')}) to <strong>${esc(exitPlain(r))}</strong>. Here is what to watch for along it:`
    : `${esc(noRouteText(nr))} Plan your way out with local knowledge, and check conditions before you leave.`;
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
    $('s-flood-advice').textContent = nr ? 'After heavy rain, check conditions first.' : 'After heavy rain, check conditions on the feeder first.';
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
    $('s-trees-text').textContent = `${onFeeder} Trees along ${nr ? 'nearby streets' : 'the feeder'} can still fall in high winds. ${treeHope}`;
  }

  // Total exposure
  let totalText = 'Putting flood zones, trees and utility poles together, each street gets a low, moderate or high exposure. Exposure means something is possible, not that it will happen; this map never marks a road closed.';
  if (r) {
    // Levels of the blocks driven (from the shards; the first block only if the home is not at its end).
    const lv = (legHasLength(r) ? r.levels : r.levels.slice(1)) || [];
    const names = state.index.levels || ['low', 'moderate', 'high'];
    const hi = lv.filter((l) => l != null && names[l] === 'high').length;
    const out = lv.filter((l) => l == null).length;
    totalText = `${hi ? `${plural(hi, 'block')} of your route out ${hi === 1 ? 'has' : 'have'} high exposure.` : 'Your route out has no high-exposure blocks.'} `
      + (out ? `${plural(out, 'block')} ${out === 1 ? 'lies' : 'lie'} outside the scored area, so ${out === 1 ? 'it has' : 'they have'} no hazard data. ` : '') + totalText;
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
  if (r && zeroRoute(r)) out.push({ icon: 'arrow', title: `${exitTo(r)}: ${exitPlain(r)}`, text: 'your home is right on it' });
  else if (r) out.push({ icon: 'arrow', title: `${exitTo(r)}: ${exitPlain(r)}`, text: `${dist(r.length_ft)} along your route out, ${bearingWord(home, r.exit_lonlat || home)} of home` });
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
  $('route-address').title = area ? titleCase(area.properties.official || area.properties.name) : ''; // full name on hover
  $('route-summary').innerHTML = zeroRoute(r)
    ? `Your home is right on <strong>${esc(exitPlain(r))}</strong>: already at freeway access.`
    : r
    ? `<strong>${dist(r.length_ft)}</strong> to <strong>${esc(exitPlain(r))}</strong> <span class="muted">(${plural(routeBlockCount(r), 'block')})</span>`
    : esc(noRouteText(noRoute()));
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
  const name = p.name ? esc(String(p.name).split(';').join(' / ')) : 'Unnamed street';
  const len = p.length_ft != null ? `${fmtInt(p.length_ft)} ft block` : '';
  const hier = p.crit_label ? `${esc(p.crit_label)} (road hierarchy ${esc(p.crit_rank)} of 5)` : '';
  const pct = (v) => (v == null ? '–' : ordinal(v));
  const homes = +p.homes_out > 0 ? `<p class="foot">On the route out of ${plural(+p.homes_out, 'home')}.</p>` : '';
  if (p.scored != null && +p.scored === 0) { // routing-only block outside the scored area (D159)
    return `<div class="pop"><h3>${name}</h3><p class="muted">${[hier, len].filter(Boolean).join(' · ')}</p>
    <div>${levelPill(null)}</div><p class="foot">Outside the scored area: used for routing only, so no flood, tree or pole numbers here.</p>${homes}</div>`;
  }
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
    ${homes || (+p.on_route === 1 ? '<p class="foot">Part of at least one home’s route out.</p>' : '')}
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
  const cut = m && m.cut ? `${state.fixture ? 'Test data' : 'Preview'}: only the homes of the ${m.cut.name} (a cut of the city build)` : state.fixture ? 'Test data' : '';
  $('info-built').textContent = built + (cut ? ` · ${cut}.` : '') + (m && m.note ? ` · ${publicText(m.note)}` : '');
  // Old OpenStreetMap "Power poles" row (replaced by the Mapillary utility poles) is not listed when it has no date.
  const srcs = ((m && m.sources) || []).filter((s) => !(/^power poles/i.test(s.name || '') && nullish(s.date)));
  $('info-sources').innerHTML = srcs.map((s) => `<li>
      <div class="src-name">${s.url ? `<a href="${esc(s.url)}" target="_blank" rel="noopener">${esc(publicText(s.name))}</a>` : esc(publicText(s.name))}</div>
      <div class="src-meta">${[s.provider, !nullish(s.date) && `Date: ${fmtDateText(s.date)}`, s.license && `License: ${s.license}`].filter(Boolean).map(esc).join(' · ')}</div>
      ${s.note ? `<div class="src-meta">${esc(publicText(s.note))}</div>` : ''}
    </li>`).join('') || '<li class="muted">No source list in meta.json.</li>';
}

// ---------------------------------------------------------------- PDF field map
const ZONE_PRINT = { Extreme: 'Floodway', High: '100-year zone', Moderate: '500-year zone', Community: 'Community flooding' };
const ZONE_KEY = { Extreme: 'Floodway', High: '100-year', Moderate: '500-year', Community: 'Community' };
const swInline = (c) => `<span class="sw-mini" style="background:${c}"></span>`;
/** "On your way out": route length, flood length by zone, poles, trees, nearest gas and supermarket (D127). */
function printMetrics() {
  const a = state.selected;
  if (!a) return '<dt>Choose a home</dt><dd>to add its route out and what is along it.</dd>';
  const r = curRoute();
  const home = [a.lon, a.lat];
  const row = (k, v) => `<dt>${esc(k)}</dt><dd>${v}</dd>`;
  const out = [];
  const why = { far: 'no drivable street within 600 ft in the map data', broken: 'it could not be followed through the map data' }[noRoute()?.none]
    || 'the street does not connect to a freeway entry in the map data';
  if (!r) out.push(row('Route out', esc(`none to show: ${why}`)));
  else if (zeroRoute(r)) out.push(row('Route out', `none needed: your home is right on ${esc(exitPlain(r))}`));
  else {
    const c = r.counts || {};
    out.push(row('Route length', `<strong>${dist(r.length_ft)}</strong> to ${esc(exitPlain(r))}`));
    const zones = FLOOD_ZONES.filter((z) => +(c.flood_ft || {})[z.zone] > 0);
    out.push(row('In flood zones', zones.length
      ? zones.map((z) => `<span class="nw">${swInline(z.color)}${esc(ZONE_PRINT[z.zone])} <strong>${dist(+c.flood_ft[z.zone])}</strong></span>`).join(' · ')
      : 'none mapped'));
    out.push(row('Utility poles along it', `<strong>${fmtInt(c.poles || 0)}</strong>`));
    out.push(row('Trees along it', `<strong>${fmtInt(c.trees || 0)}</strong>`));
  }
  const near = (g) => `${esc(g.name)}, <strong>${dist(g.dist_ft ?? metres(home, [g.lon, g.lat]) * 3.281)}</strong> ${bearingWord(home, [g.lon, g.lat])}`;
  const gas = asList(a.nearest?.gas)[0], groc = asList(a.nearest?.grocery)[0];
  out.push(row('Nearest gas', gas ? near(gas) : 'none found nearby'));
  out.push(row('Nearest supermarket', groc ? near(groc) : 'none found nearby'));
  return out.join('');
}
const turnWord = (d) => (Math.abs(d) < 30 ? 'Continue onto' : Math.abs(d) <= 135 ? `Turn ${d > 0 ? 'right' : 'left'} onto` : `Make a sharp ${d > 0 ? 'right' : 'left'} onto`);
/** Turn list for the PDF from the walked route (block shards, so it does not depend on loaded tiles): a new line where the street name changes, with
 *  left or right from the change in heading. Capped at 7 lines ("+N more turns") so the page never
 *  overflows (D128). */
function printDirections(max = 7) {
  const a = state.selected;
  const r = curRoute();
  if (a && !r && noRoute()) return [{ html: `${esc(noRouteText(noRoute()))} Check conditions before you leave.`, wrap: true }];
  if (!a || !r) return [];
  if (zeroRoute(r)) return [{ html: `Your home is right on ${esc(exitPlain(r))}: already at freeway access.`, wrap: true }];
  // The walked legs, each already oriented in driving direction (walkRoute, D155).
  const legs = r.legs.filter((l) => l.coords.length >= 2).map((l) => ({ name: l.name, from: l.coords[0], to: l.coords.at(-1), ft: l.ft }));
  if (!legs.length) return [{ html: `Follow the route line to ${esc(exitPlain(r))} (${dist(r.length_ft)}).` }];
  // Same street (or an unnamed piece of it) in a row: one line.
  const groups = [];
  for (const l of legs) {
    const g = groups.at(-1);
    if (g && (l.name === g.name || !l.name)) { g.legs.push(l); g.ft += l.ft; } else groups.push({ name: l.name, legs: [l], ft: l.ft });
  }
  const street = (n) => esc(n || 'an unnamed street');
  const lines = groups.map((g, i) => {
    const first = g.legs[0];
    const for_ = ` for ${dist(g.ft)}`;
    if (!i) return { html: `Head ${bearingWord(first.from, first.to)} on <strong>${street(g.name)}</strong>${for_}` };
    const prev = groups[i - 1].legs.at(-1);
    const d = ((bearing(first.from, first.to) - bearing(prev.from, prev.to) + 540) % 360) - 180;
    return { html: `${turnWord(d)} <strong>${street(g.name)}</strong>${for_}` };
  });
  lines.push({ html: `Reach <strong>the ${esc(exitShort(r))}</strong>: freeway access, ${dist(r.length_ft)} in all` });
  if (lines.length > max) {
    const keep = max - 2;
    const n = lines.length - 1 - keep;
    return [...lines.slice(0, keep), { html: `+${n} more ${n === 1 ? 'turn' : 'turns'}: follow the route line`, more: true }, lines.at(-1)];
  }
  return lines;
}
/** Compact print legend: only what this page shows, read from the rendered print view (D127). */
function printLegend() {
  const map = state.map;
  const rendered = (id) => (map.getLayer(id) ? map.queryRenderedFeatures({ layers: [id] }) : []);
  const levels = new Set(rendered('roads').map((f) => String(f.properties.total_level || '').toLowerCase()));
  const zones = new Set(rendered('flood-fill').map((f) => f.properties.zone));
  const k = state.ptsKinds || new Set();
  const r = curRoute();
  const item = (sw, label) => `<li>${sw}${esc(label)}</li>`;
  const out = [];
  const expo = [...EXPO].filter((x) => levels.has(x.level));
  if (expo.length) out.push(`<li class="grp">Streets:</li>${expo.map((x) => item(swLine(x.color, 4, true), x.label)).join('')}`);
  const fz = FLOOD_ZONES.filter((z) => zones.has(z.zone));
  if (fz.length) out.push(`<li class="grp">Flood areas:</li>${fz.map((z) => item(swFill(z.color, 0.45), ZONE_KEY[z.zone])).join('')}`);
  const sym = [];
  if (state.selected) sym.push(item(swIcon('house'), 'Your home'));
  if (r && !zeroRoute(r)) sym.push(item(swRoute(), 'Route out'));
  if (k.has('exit')) sym.push(item(swIcon('arrow'), 'Freeway access'));
  if (k.has('gas')) sym.push(item(swIcon('pump'), 'Gas'));
  if (k.has('grocery')) sym.push(item(swIcon('basket'), 'Supermarket'));
  if (k.has('edge')) sym.push(item(swIcon('offmap'), 'Off-map supermarket'));
  if (state.route.poles.features.length) sym.push(item(swDot(POLE_DOT, COFFEE), 'Pole on route'));
  if (layerShown('canopy')) sym.push(item(swFill(CANOPY), 'Tree canopy'));
  return `<ul>${out.join('')}</ul><ul>${sym.join('')}</ul>`;
}
function prepareExport() {
  const map = state.map;
  const prev = { paint: state.paint, look: state.look, blend: state.blend, center: map.getCenter(), zoom: map.getZoom(), pitch: map.getPitch(), bearing: map.getBearing() };
  state.camToken++;
  map.stop();
  // One flat page: total exposure, soft flood areas, canopy tint, poles along the route, house, route end,
  // 3 gas stations and the supermarkets.
  state.paint = 'exposure';
  state.look = PRINT_LOOK;
  showLooks(PRINT_LOOK);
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
  const box = state.selected ? nearestBbox({ print: true }) : cityBbox();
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
    if (state.phase === 'story' && prev.blend) {
      state.paint = prev.paint;
      state.look = prev.look;
      showLooks(prev.blend.a, prev.blend.b, prev.blend.t, { force: true });
    } else setRoadPaint(prev.paint);
    if (state.phase === 'free') { setVis('homes', true); setPoints(state.selected ? ['exit', 'nearest'] : []); }
    else if (state.phase === 'story' && prev.blend) setPoints([...new Set([...prev.blend.a.points, ...prev.blend.b.points])]);
    map.jumpTo({ center: prev.center, zoom: prev.zoom, pitch: prev.pitch, bearing: prev.bearing });
  };
  const a = state.selected;
  $('print-sub').textContent = [a ? a.label : 'Houston',
    'Streets colored by total exposure (possible, not certain)', state.meta?.built_at ? `Data built ${fmtTimestamp(state.meta.built_at).replace(/,?( at)? \d{1,2}:\d{2}.*$/, '')}` : ''].filter(Boolean).join(' · ');
  $('print-metrics').innerHTML = printMetrics();
  $('print-directions').innerHTML = '';
  $('print-legend').innerHTML = '';
  // Place the labels again once the print view's tiles are drawn (route-end text avoids drawn streets).
  return new Promise((res) => map.once('idle', () => { setPoints(['exit', 'nearest']); map.once('idle', () => {
    try { $('print-map').src = map.getCanvas().toDataURL('image/png'); } catch (e) { console.warn('[print] snapshot failed', e); }
    // Directions and legend come from what this print view actually drew (tiles loaded, D127, D128).
    $('print-directions').innerHTML = printDirections().map((l) => `<li${l.more ? ' class="more"' : l.wrap ? ' class="wrap"' : ''}>${l.html}</li>`).join('');
    $('print-legend').innerHTML = printLegend();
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
  const cut = state.meta && state.meta.cut;
  if (cut && !state.fixture) { // preview build (build_artifact_preview.py): say what it holds
    $('fixture-banner').innerHTML = `<strong>Preview.</strong> Only homes in the ${esc(cut.name)} are in this copy of the map.`;
    $('fixture-banner-2').innerHTML = `<strong>Preview:</strong> ${esc(cut.name)} only.`;
  }
  $('fixture-banner').hidden = !state.fixture && !cut;
  fillInfo();

  const cb = cityBbox();
  const map = new maplibregl.Map({
    container: 'map', style, bounds: cb, fitBoundsOptions: { padding: 20 }, minZoom: 8, maxZoom: 18.5,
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
    const ours = ['roads', 'poles', 'pts', 'areas', 'flood', 'flood-pieces', 'canopy', 'homes'].includes(sid);
    (ours ? console.error : console.warn)(`[map${sid ? ':' + sid : ''}]`, e.error?.message || e.error || e);
  });
  await new Promise((res) => (map.loaded() ? res() : map.once('load', res)));
  await loadIcons(map);
  addLayers(map);
  foldAttrib();
  map.once('idle', foldAttrib);
  map.on('zoomend', () => { if (!state.fitting) { renderLegend(); renderStoryLegends(); pickHint(); } });
  map.on('moveend', () => { if (state.ptsArgs && !state.exporting && !state.fitting && state.phase !== 'landing') setPoints(state.ptsArgs); });

  // Wire UI
  setupSearch('search', 'search-list', (a) => startStoryForAddress(a));
  setupSearch('search2', 'search-list2', chooseHomeFree);
  setupPanelToggle();
  setupStoryObserver();
  document.querySelectorAll('input[name=mode]').forEach((r) => r.addEventListener('change', () => setMode(r.value)));
  $('browse-btn').addEventListener('click', () => { state.selToken++; state.selected = null; state.routeInfo = null; setRoute(null); fillRouteCard(); setUrl((p) => { p.delete('addr'); p.delete('zip'); }); enterFree(); });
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
      if (home) {
        popup.remove();
        homeById(`${home.properties.c}/${home.properties.k}`).then((a) => { if (a) chooseHomeFree(a); })
          .catch((err) => { console.warn('[homes]', err); toast('That home could not be loaded. Check your connection and try again.'); });
        return;
      }
    }
    // Free map below zoom 15: homes are not drawn yet, so a click zooms in there (below zoom 13 always,
    // from 13 unless it is right on a street, which opens the street's popup) (D156).
    const z = map.getZoom();
    if (state.phase === 'free' && z < 15 && (z < 13 || !map.queryRenderedFeatures(hitBox(e.point, 4), { layers: ['roads-hit'] }).length)) {
      popup.remove();
      const pd = padding(); // land the spot in the part of the map the panel does not cover
      map.easeTo({ center: e.lngLat, zoom: z < 10 ? z + 2.5 : 15.5, offset: [(pd.left - pd.right) / 2, (pd.top - pd.bottom) / 2], duration: REDUCED_MOTION ? 0 : 600 });
      return;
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
  // Search index and area names load right after first paint (they are not needed to draw the map).
  const warm = Promise.all([loadSearch(), loadAreas()]).catch((e) => { console.warn('[data]', e); toast('Address search is not available right now.', 6000); });
  let addr = null;
  if (params.get('addr')) {
    await warm;
    addr = await homeByLabel(params.get('addr'), params.get('zip')).catch(() => null);
    if (addr && !(await selectAddress(addr))) addr = null;
    if (!addr) toast('That address was not found in the map data.', 6000);
  }
  if (view === 'free') enterFree();
  else if (addr) startStory();
  else { setPhase('landing'); setRoadPaint('quiet'); setTimeout(() => $('search').focus(), 50); }

  if (!state.have.basemap) toast('Basemap unavailable: showing streets on a plain background.', 6000);
  document.body.dataset.ready = '1';
}

main().catch((e) => {
  console.error('[app] failed to start:', e);
  toast('The map could not start. See the browser console for details.', 15000);
});

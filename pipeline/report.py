"""Self-check for gold v2: files and sizes, score ranges, homes and routes, and a route walk for
EVERY home through the gold block shards (the way the browser does it, docs/contract.md "v2
citywide"), plus the pilot comparison against the v1 routes (data/pilot_ref/web_data/routes.json,
kept from the last v1 build, or `git show origin/gh-pages:data/routes.json`).

    uv run python -m pipeline.report            # (STORM_EXTENT=city|pilot)
"""
from __future__ import annotations

import collections
import json
import math
import statistics as st
import time
from pathlib import Path

import numpy as np

from .common import EXTENT, GOLD, GRID_D, GRID_LAT0, GRID_LON0, POLE_REACH_FT, ROOT, SILVER, connect, log

PILOT_REF = ROOT / "data" / "pilot_ref" / "web_data"
FT_PER_M = 3.280839895


def _p(title, rows, header=None):
    print(f"\n## {title}")
    if header:
        print("  " + " | ".join(header))
    for r in rows:
        print("  " + " | ".join("" if v is None else (f"{v:.3f}" if isinstance(v, float) else str(v)) for v in r))


# ------------------------------------------------------------------ client model (contract v2)
def decode_polyline(s: str, precision: int = 5):
    f, idx, lat, lon, out = 10 ** precision, 0, 0, 0, []
    while idx < len(s):
        for which in (0, 1):
            shift = result = 0
            while True:
                b = ord(s[idx]) - 63
                idx += 1
                result |= (b & 0x1F) << shift
                shift += 5
                if b < 0x20:
                    break
            d = ~(result >> 1) if result & 1 else result >> 1
            if which == 0:
                lat += d
            else:
                lon += d
        out.append((lon / f, lat / f))
    return out


class Graph:
    """All block shards in memory, indexed by global block id."""

    def __init__(self, gold: Path):
        self.gold = gold
        self.index = json.loads((gold / "index.json").read_text())
        self.sh = {}
        self.cell_of = {}
        for key, c in self.index["cells"].items():
            if c["nb"]:
                self.sh[key] = json.loads((gold / "blocks" / f"{key}.json").read_text())
        self.ranges = sorted((s["id0"], k) for k, s in self.sh.items())
        self.starts = [r[0] for r in self.ranges]

    def loc(self, bid):
        import bisect
        i = bisect.bisect_right(self.starts, bid) - 1
        key = self.ranges[i][1]
        s = self.sh[key]
        k = bid - s["id0"]
        assert 0 <= k < s["n"], bid
        return s, k

    def get(self, bid, f):
        s, k = self.loc(bid)
        return s[f][k]


def ftxy(lon, lat, lat0):
    """Local feet (equirectangular around lat0), as the contract tells the client."""
    return ((lon) * 111319.49 * math.cos(math.radians(lat0)) * FT_PER_M, lat * 110946.0 * FT_PER_M)


def cut(coords, t, toward_end: bool):
    """Part of a polyline from fraction t to its end (toward_end) or to its start (reversed)."""
    lat0 = coords[0][1]
    pts = [ftxy(x, y, lat0) for x, y in coords]
    seg = [math.dist(pts[i], pts[i + 1]) for i in range(len(pts) - 1)]
    L = sum(seg)
    target = t * L
    acc, i = 0.0, 0
    while i < len(seg) - 1 and acc + seg[i] < target:
        acc += seg[i]; i += 1
    f = 0 if seg[i] == 0 else (target - acc) / seg[i]
    p = (coords[i][0] + f * (coords[i + 1][0] - coords[i][0]), coords[i][1] + f * (coords[i + 1][1] - coords[i][1]))
    return [p] + coords[i + 1:] if toward_end else [p] + coords[i::-1]


def dist_pt_line_ft(pt, coords):
    lat0 = coords[0][1]
    P = ftxy(*pt, lat0)
    pts = [ftxy(x, y, lat0) for x, y in coords]
    best = math.inf
    for (ax, ay), (bx, by) in zip(pts, pts[1:]):
        dx, dy = bx - ax, by - ay
        L2 = dx * dx + dy * dy
        u = 0 if L2 == 0 else max(0, min(1, ((P[0] - ax) * dx + (P[1] - ay) * dy) / L2))
        best = min(best, math.hypot(P[0] - ax - u * dx, P[1] - ay - u * dy))
    if len(pts) == 1:
        best = math.dist(P, pts[0])
    return best


def walk(G: Graph, blk, t, d, max_steps=100000):
    """Route of one home: (driven blocks after the first, exit block, entry node, length ft, problems)."""
    if blk is None or d is None:
        return None
    if d == 0:
        return [], blk, None, 0.0, []
    s, k = G.loc(blk)
    length = (1 - t) * s["len"][k] if d == 1 else t * s["len"][k]
    node = s["b"][k] if d == 1 else s["a"][k]
    nxt = s["nb"][k] if d == 1 else s["na"][k]
    ow = s["ow"][k]
    probs = []
    if (d == 1 and ow not in (0, 1)) or (d == -1 and ow not in (0, 2)):
        probs.append("first block against one-way")
    driven = []
    for _ in range(max_steps):
        if nxt is None:
            probs.append("dead end (no next hop)")
            return driven, None, node, length, probs
        s, k = G.loc(nxt)
        a, b, ow = s["a"][k], s["b"][k], s["ow"][k]
        if node not in (a, b):
            probs.append("next block does not touch the node")
            return driven, None, node, length, probs
        if s["x"][k]:
            return driven, nxt, node, length, probs
        fwd = node == a
        if (fwd and ow not in (0, 1)) or (not fwd and ow not in (0, 2)):
            probs.append("drives a one-way block backwards")
        driven.append(nxt)
        length += s["len"][k]
        node = b if fwd else a
        nxt = s["nb"][k] if fwd else s["na"][k]
    probs.append("no exit after max steps (cycle?)")
    return driven, None, node, length, probs


def route_counts(G: Graph, blk, t, d, driven):
    """Counts as the client computes them: trees/poles of driven blocks plus those within reach of
    the first leg; flood feet by zone from block totals plus the first block's intervals in the leg."""
    trees, poles, flood = set(), set(), [0.0, 0.0, 0.0, 0.0]
    for b in driven:
        s, k = G.loc(b)
        trees.update(s["tr"][k] or []); poles.update(s["pl"][k] or [])
        for z, f in enumerate(s["fz"][k] or [0, 0, 0, 0]):
            flood[z] += f
    if d in (1, -1):
        s, k = G.loc(blk)
        coords = decode_polyline(s["g"][k], G.index["line_precision"])
        leg = cut(coords, t, d == 1)
        x0 = GRID_LON0 + int(s["cell"].split("_")[0]) * GRID_D
        y0 = GRID_LAT0 + int(s["cell"].split("_")[1]) * GRID_D
        tpos = {i: n for n, i in enumerate(s["t_id"])}
        ppos = {i: n for n, i in enumerate(s["p_id"])}
        for tid in s["tr"][k] or []:
            n = tpos[tid]
            pt = (x0 + s["t_x"][n] / G.index["point_units"], y0 + s["t_y"][n] / G.index["point_units"])
            if dist_pt_line_ft(pt, leg) <= s["t_h"][n] * FT_PER_M:
                trees.add(tid)
        for pid in s["pl"][k] or []:
            n = ppos[pid]
            pt = (x0 + s["p_x"][n] / G.index["point_units"], y0 + s["p_y"][n] / G.index["point_units"])
            if dist_pt_line_ft(pt, leg) <= POLE_REACH_FT:
                poles.add(pid)
        lo, hi = (t, 1.0) if d == 1 else (0.0, t)
        for t0, t1, z in s["fl"][k] or []:
            ov = min(t1, hi) - max(t0, lo)
            if ov > 0:
                flood[z] += ov * s["len"][k]
    return len(trees), len(poles), flood


# ------------------------------------------------------------------ report
def _bbox_check(con, h) -> None:
    """Is the network box wide enough (D172)? A route that leaves the box would be at least as long
    as the straight line from the home to the box edge and could not be driven faster than the top
    speed of the cost model, so if top speed x a home's current route time < its distance to the edge,
    no road outside the box can give that home a faster route."""
    from .common import BBOX
    from .silver_routes import FRONTAGE_MPH, LINK_MPH, SPEED_MPH
    vmax = max(list(SPEED_MPH.values()) + [LINK_MPH, FRONTAGE_MPH]) * 5280 / 3600  # ft/s
    w, s_, e, n_ = BBOX
    speed = " ".join(f"WHEN '{k}' THEN {v}" for k, v in SPEED_MPH.items())
    r = con.execute(f"""
      WITH x AS (
        SELECT hm.lon, hm.lat, coalesce(nd.dist_s, 0)
                 + hm.first_leg_ft / (CASE WHEN b.is_frontage THEN {FRONTAGE_MPH} WHEN b.subclass = 'link' THEN {LINK_MPH}
                                           ELSE coalesce(CASE b.road_class {speed} END, 20.0) END * 5280 / 3600) AS t_s,
               least((hm.lon - {w}) * 364000 * cos(radians(hm.lat)), ({e} - hm.lon) * 364000 * cos(radians(hm.lat)),
                     (hm.lat - {s_}) * 364000, ({n_} - hm.lat) * 364000) AS edge_ft
        FROM '{h}' hm JOIN '{SILVER / "blocks.parquet"}' b USING (block_id)
        LEFT JOIN '{SILVER / "nodes.parquet"}' nd ON nd.node = hm.start_node
        WHERE hm.dir IS NOT NULL)
      SELECT count(*), sum((t_s * {vmax} >= edge_ft)::INT), min(edge_ft - t_s * {vmax}) FROM x""").fetchone()
    print(f"  network box check (D172): {r[1]:,} of {r[0]:,} routed homes could in principle get a faster route "
          f"outside the box (top speed x route time >= distance to the box edge); smallest margin {r[2]:,.0f} ft")


def run(area: str = "Lindale Park") -> None:
    con = connect()
    t0 = time.time()
    print("\n================ SELF-CHECK (gold v2) ================")
    files = [p for p in sorted(GOLD.rglob("*")) if p.is_file()]
    total = sum(p.stat().st_size for p in files)
    rows = []
    for p in sorted(GOLD.iterdir()):
        fs = [q for q in p.rglob("*") if q.is_file()] if p.is_dir() else [p]
        size = sum(q.stat().st_size for q in fs)
        rows.append((p.name + ("/" if p.is_dir() else ""), len(fs), f"{size / 1e6:.2f} MB",
                     f"max {max(q.stat().st_size for q in fs) / 1e6:.2f} MB"))
    _p(f"Gold files in {GOLD.relative_to(ROOT)}", rows, ["path", "files", "size", "largest file"])
    big = [str(p) for p in files if p.stat().st_size >= 100 * 2**20]
    print(f"  total {total / 1e6:.1f} MB in {len(files)} files; files >= 100 MB: {big or 'none'}")

    s = SILVER / "blocks_scored.parquet"
    rows = [(f,) + con.execute(f"SELECT min({f}), median({f}), max({f}), avg(({f} > 0)::INT) FROM '{s}' WHERE scored").fetchone()
            for f in ("tree_exp", "flood_exp", "pole_exp", "tree_pct", "flood_pct", "pole_pct", "total_pct")]
    _p("Score ranges over the scoring extent", rows, ["factor", "min", "median", "max", "share>0"])
    _p("Levels", con.execute(f"SELECT total_level, count(*), round(100*count(*)/sum(count(*)) over (),1) FROM '{s}' WHERE scored GROUP BY 1 ORDER BY 1").fetchall(),
       ["level", "blocks", "%"])
    _p("Road hierarchy (crit_rank)", con.execute(f"SELECT crit_rank, crit_label, count(*), round(sum(length_ft)/5280,1), sum(is_target::INT) FROM '{s}' GROUP BY ALL ORDER BY 1, 2").fetchall(),
       ["rank", "label", "blocks", "miles", "entries"])
    _p("Freeway entries by highway (blocks)", con.execute(f"""SELECT highway, sum(is_frontage::INT) feeder, sum((NOT is_frontage)::INT) ramp
        FROM '{s}' WHERE is_target GROUP BY 1 ORDER BY 2 + 3 DESC LIMIT 40""").fetchall(), ["highway", "feeder blocks", "ramp blocks"])
    bfz = SILVER / "block_flood_zone.parquet"
    n_over = con.execute(f"""SELECT count(*) FROM (SELECT block_id, sum(feet) f FROM '{bfz}' GROUP BY 1) z
                             JOIN '{s}' b USING (block_id) WHERE z.f > b.length_ft + 1e-6""").fetchone()[0]
    print(f"  blocks with flood zone feet > length: {n_over}")

    # ---- homes
    h = SILVER / "homes.parquet"
    n, snapped, routed, on_entry = con.execute(
        f"SELECT count(*), count(block_id), count(dir), sum((dir = 0)::INT) FROM '{h}'").fetchone()
    print(f"\n## Homes and routes\n  homes: {n:,}\n  snapped to a block: {snapped:,}\n  with a route: {routed:,} "
          f"({100 * routed / max(n, 1):.2f}%)\n  already on a freeway entry: {on_entry}")
    print("  no route, why: %s" % con.execute(f"""
        SELECT list(why || ': ' || c) FROM (SELECT CASE WHEN block_id IS NULL THEN 'no drivable block within 600 ft'
               ELSE 'snapped block cannot reach any freeway entry (one-way/isolated piece)' END AS why, count(*) c
               FROM '{h}' WHERE dir IS NULL GROUP BY 1)""").fetchone()[0])
    print("  snapped to a block of a different street: %d" % con.execute(
        f"SELECT count(*) FROM '{h}' WHERE block_id IS NOT NULL AND NOT same_street").fetchone()[0])
    print("  homes without an area: %d" % con.execute(f"SELECT count(*) FROM '{h}' WHERE area_id IS NULL").fetchone()[0])
    _bbox_check(con, h)
    q = con.execute(f"""SELECT quantile_cont(route_ft, [0.1, 0.25, 0.5, 0.75, 0.9, 0.99]), max(route_ft), avg(route_ft),
                               quantile_cont(n_driven, [0.5, 0.9, 0.99]), max(n_driven) FROM '{h}' WHERE dir IS NOT NULL""").fetchone()
    print("  route length ft p10/p25/p50/p75/p90/p99: %s; max %d; mean %d" % ([round(v) for v in q[0]], q[1], q[2]))
    print("  driven whole blocks p50/p90/p99: %s; max %d" % ([round(v) for v in q[3]], q[4]))
    _p("Route length distribution (homes)", con.execute(f"""
        SELECT CASE WHEN route_ft < 1320 THEN 'a < 1/4 mi' WHEN route_ft < 2640 THEN 'b 1/4-1/2 mi'
                    WHEN route_ft < 5280 THEN 'c 1/2-1 mi' WHEN route_ft < 10560 THEN 'd 1-2 mi'
                    WHEN route_ft < 26400 THEN 'e 2-5 mi' ELSE 'f >= 5 mi' END b, count(*),
               round(100 * count(*) / sum(count(*)) OVER (), 1)
        FROM '{h}' WHERE dir IS NOT NULL GROUP BY 1 ORDER BY 1""").fetchall(), ["length", "homes", "%"])
    _p("Homes by exit highway (top 25)", con.execute(f"""
        SELECT e.highway, e.kind, count(*) FROM '{h}' h JOIN '{SILVER / "exits.parquet"}' e ON e.block_id = h.exit_block
        GROUP BY 1, 2 ORDER BY 3 DESC LIMIT 25""").fetchall(), ["highway", "kind", "homes"])

    # ---- every home's route walked through the gold shards
    tw = time.time()
    G = Graph(GOLD)
    nh, ok, bad = 0, 0, collections.Counter()
    len_diff = 0
    sample_lens = []
    homes_by_label = {}
    for key, c in G.index["cells"].items():
        if not c["nh"]:
            continue
        hs = json.loads((GOLD / "homes" / f"{key}.json").read_text())
        for k in range(hs["n"]):
            nh += 1
            blk, d = hs["blk"][k], hs["d"][k]
            if EXTENT == "pilot" or key in PILOT_CELLS:
                homes_by_label[(f"{hs['num'][k]} {hs['streets'][hs['st'][k]]}", hs["lon"][k], hs["lat"][k])] = (key, k, hs)
            if blk is None or d is None:
                bad["no route (expected: see above)"] += 1
                continue
            r = walk(G, blk, hs["t"][k], d)
            driven, exit_b, _, length, probs = r
            if exit_b is not None and exit_b != hs["xb"][k]:
                probs.append("exit differs from xb")
            if abs(length - hs["rlen"][k]) > 0.501:
                len_diff += 1
            if probs:
                for p_ in probs:
                    bad[p_] += 1
            else:
                ok += 1
            sample_lens.append(length)
    print(f"\n## Route walk through gold shards (every home, client model)\n  homes: {nh:,}; valid routes: {ok:,}; "
          f"problems: {dict(bad)}; walked length != rlen (>0.5 ft, rounding): {len_diff} ({time.time() - tw:.0f} s)")
    print("  (valid = ends on an entry block (x=1), every step shares the node, one-ways respected, no cycle)")
    if sample_lens:
        print(f"  walked length ft median {st.median(sample_lens):.0f}, max {max(sample_lens):.0f}")

    # ---- pilot comparison with the v1 routes
    if (PILOT_REF / "routes.json").exists():
        _pilot_compare(G, homes_by_label)
    print(f"\nself-check done in {time.time() - t0:.0f} s")


# cells that hold Lindale Park homes (the comparison only looks there)
PILOT_CELLS = {"16_12", "17_12", "16_13", "17_13"}


def _pilot_compare(G: Graph, homes_by_label) -> None:
    import pandas as pd
    R = json.loads((PILOT_REF / "routes.json").read_text())["routes"]
    A = json.loads((PILOT_REF / "addresses.json").read_text())["addresses"]
    ids = pd.read_parquet(SILVER / "gold_block_ids.parquet")
    to_str = dict(zip(ids.id, ids.block_id))
    by_label = collections.defaultdict(list)
    for (label, lon, lat), v in homes_by_label.items():
        by_label[label.upper()].append((lon, lat, v))
    res = collections.Counter()
    diffs = []
    cnt_diff = collections.Counter()
    tree_d: list[float] = []
    for a in A:
        cands = by_label.get(a["label"].upper(), [])
        if not cands:
            res["home not found in v2"] += 1; continue
        lon, lat, (key, k, hs) = min(cands, key=lambda c: (c[0] - a["lon"]) ** 2 + (c[1] - a["lat"]) ** 2)
        r1 = R[a["route_id"]]
        blk, t, d = hs["blk"][k], hs["t"][k], hs["d"][k]
        driven, exit_b, _, length, probs = walk(G, blk, t, d)
        first = to_str[blk]
        v2_blocks = [to_str[b] for b in driven] + ([to_str[exit_b]] if (exit_b is not None and d != 0) else [])
        same = first == r1["first_block"] and v2_blocks == r1["blocks"]
        if same:
            res["identical route"] += 1
        else:
            res["different route"] += 1
            diffs.append((a["label"], r1["exit"], r1["length_ft"], round(length), to_str.get(exit_b)))
        if abs(round(length) - r1["length_ft"]) > 1:
            res["length differs > 1 ft"] += 1
        nt, np_, fl = route_counts(G, blk, t, d, driven)
        c1 = r1["counts"]
        cnt_diff["trees same" if nt == c1["trees"] else "trees differ"] += 1
        tree_d.append((nt - c1["trees"]) / max(c1["trees"], 1))
        cnt_diff["poles same" if np_ == c1["poles"] else "poles differ"] += 1
        fz1 = [c1["flood_ft"][z] for z in ("Extreme", "High", "Moderate", "Community")]
        cnt_diff["flood within 2 ft" if all(abs(x - y) <= 2 for x, y in zip(fl, fz1)) else "flood differs"] += 1
    print(f"\n## Pilot comparison: {len(A)} Lindale Park homes vs the v1 routes.json")
    print(f"  routes: {dict(res)}\n  counts along the route (client model): {dict(cnt_diff)}")
    if tree_d:
        q = np.percentile(np.abs(tree_d), [50, 90, 100])
        print(f"  tree count change vs v1 (canopy on the source grid, D144): |relative| p50 {q[0]:.1%}, "
              f"p90 {q[1]:.1%}, max {q[2]:.1%}; mean signed {np.mean(tree_d):+.1%}")
    for d_ in diffs[:20]:
        print("   ", d_)


if __name__ == "__main__":
    import sys

    from .common import setup_logging
    setup_logging()
    run(sys.argv[1] if len(sys.argv) > 1 else "Lindale Park")

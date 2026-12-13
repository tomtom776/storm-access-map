"""Colorblind check for the map ramps (Drafting table palette).

Simulates protanopia, deuteranopia and tritanopia (Machado, Oliveira & Fernandes 2009, severity 1.0,
applied in linear RGB) and prints the CIEDE2000 distance between every pair of colors in each ramp,
plus the contrast of each color against the paper ground. A pair under 10 dE00 is flagged.
Rules (review rounds 8-9; "all" = normal and every simulation):
  flood zones vs each other      >= 12 all   (they share the flood view)
  flood zones vs route line      >= 15 all   (the coffee route is drawn over flood streets)
  flood zones vs exposure        >= 8 normal (never in the same view: flood step / Flood mode vs the
                                              exposure views; the PDF shows flood only as soft areas)
  route glow vs paper            >= 10 normal
  route glow vs exposure colors  >= 10 normal
  route glow vs flood zones      reported
Colored street lines are drawn with a thin CASING edge, whose contrast on paper is reported: it
carries the >= 3:1 line contrast for pale colors (500-year gold, sage, ochre).
Usage: python3 web/tools/check_colors.py
"""
import math

PAPER = "#F4ECDD"
RAMPS = {
    "exposure (low/moderate/high)": ["#9DB38A", "#D9A62E", "#A6432D"],
    "flood zones (Community/Moderate/High/Extreme)": ["#9C907C", "#DFC662", "#D43125", "#732B5B"],
    "road hierarchy (1..5)": ["#DCD2C2", "#B4A48D", "#8A7B66", "#5C4838", "#3B2A20"],
    "places + route (gas/grocery/route/glow)": ["#3B2A20", "#4F7A4A", "#3B2A20", "#F5D9A0"],
}
CASING = "#6B6256"
GLOW, ROUTE = "#F5D9A0", "#3B2A20"
FLOOD = RAMPS["flood zones (Community/Moderate/High/Extreme)"]
EXPO = RAMPS["exposure (low/moderate/high)"]
CROSS = [  # (name, set A, set B, required min dE00, checked under: "all" or "normal"); A == B means pairs within
    ("flood zones vs each other", FLOOD, FLOOD, 12, "all"),
    ("flood zones vs route line", FLOOD, [ROUTE], 15, "all"),
    ("flood zones vs exposure", FLOOD, EXPO, 8, "normal"),
    ("route glow vs paper", [GLOW], [PAPER], 10, "normal"),
    ("route glow vs exposure", [GLOW], EXPO, 10, "normal"),
    ("route glow vs flood zones", [GLOW], FLOOD, 0, "normal"),
]
SIMS = {
    "normal": None,
    "protan": [[0.152286, 1.052583, -0.204868], [0.114503, 0.786281, 0.099216], [-0.003882, -0.048116, 1.051998]],
    "deutan": [[0.367322, 0.860646, -0.227968], [0.280085, 0.672501, 0.047413], [-0.011820, 0.042940, 0.968881]],
    "tritan": [[1.255528, -0.076749, -0.178779], [-0.078411, 0.930809, 0.147602], [0.004733, 0.691367, 0.303900]],
}

def hex2lin(h):
    c = [int(h[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    return [x / 12.92 if x <= 0.04045 else ((x + 0.055) / 1.055) ** 2.4 for x in c]

def sim(lin, m):
    if not m:
        return lin
    return [max(0.0, min(1.0, sum(m[i][j] * lin[j] for j in range(3)))) for i in range(3)]

def lab(lin):
    r, g, b = lin
    x = (0.4124 * r + 0.3576 * g + 0.1805 * b) / 0.95047
    y = 0.2126 * r + 0.7152 * g + 0.0722 * b
    z = (0.0193 * r + 0.1192 * g + 0.9505 * b) / 1.08883
    f = lambda t: t ** (1 / 3) if t > 216 / 24389 else (24389 / 27 * t + 16) / 116
    return 116 * f(y) - 16, 500 * (f(x) - f(y)), 200 * (f(y) - f(z))

def de2000(l1, l2):
    L1, a1, b1 = l1; L2, a2, b2 = l2
    C1, C2 = math.hypot(a1, b1), math.hypot(a2, b2)
    Cb = (C1 + C2) / 2
    G = 0.5 * (1 - math.sqrt(Cb ** 7 / (Cb ** 7 + 25 ** 7)))
    a1p, a2p = (1 + G) * a1, (1 + G) * a2
    C1p, C2p = math.hypot(a1p, b1), math.hypot(a2p, b2)
    h1p = math.degrees(math.atan2(b1, a1p)) % 360
    h2p = math.degrees(math.atan2(b2, a2p)) % 360
    dLp, dCp = L2 - L1, C2p - C1p
    dhp = 0 if C1p * C2p == 0 else (h2p - h1p if abs(h2p - h1p) <= 180 else h2p - h1p - 360 if h2p > h1p else h2p - h1p + 360)
    dHp = 2 * math.sqrt(C1p * C2p) * math.sin(math.radians(dhp / 2))
    Lbp, Cbp = (L1 + L2) / 2, (C1p + C2p) / 2
    hbp = (h1p + h2p) / 2 if abs(h1p - h2p) <= 180 else (h1p + h2p + 360) / 2 if h1p + h2p < 360 else (h1p + h2p - 360) / 2
    if C1p * C2p == 0:
        hbp = h1p + h2p
    T = 1 - 0.17 * math.cos(math.radians(hbp - 30)) + 0.24 * math.cos(math.radians(2 * hbp)) + 0.32 * math.cos(math.radians(3 * hbp + 6)) - 0.2 * math.cos(math.radians(4 * hbp - 63))
    SL = 1 + 0.015 * (Lbp - 50) ** 2 / math.sqrt(20 + (Lbp - 50) ** 2)
    SC, SH = 1 + 0.045 * Cbp, 1 + 0.015 * Cbp * T
    RT = -2 * math.sqrt(Cbp ** 7 / (Cbp ** 7 + 25 ** 7)) * math.sin(math.radians(60 * math.exp(-(((hbp - 275) / 25) ** 2))))
    return math.sqrt((dLp / SL) ** 2 + (dCp / SC) ** 2 + (dHp / SH) ** 2 + RT * (dCp / SC) * (dHp / SH))

def contrast(h1, h2):
    lum = lambda lin: 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]
    a, b = sorted([lum(hex2lin(h1)), lum(hex2lin(h2))], reverse=True)
    return (a + 0.05) / (b + 0.05)

worst_all = []
for name, cols in RAMPS.items():
    print(f"\n{name}: {' '.join(cols)}")
    print("  contrast vs paper: " + ", ".join(f"{c} {contrast(c, PAPER):.2f}:1" for c in cols))
    for sname, m in SIMS.items():
        labs = [lab(sim(hex2lin(c), m)) for c in cols]
        pairs = [(i, j, de2000(labs[i], labs[j])) for i in range(len(cols)) for j in range(i + 1, len(cols)) if cols[i] != cols[j]]
        worst = min(pairs, key=lambda p: p[2])
        flag = "  <-- LOW" if worst[2] < 10 else ""
        print(f"  {sname:7s} min dE00 {worst[2]:5.1f} ({cols[worst[0]]} vs {cols[worst[1]]}){flag}")
        worst_all.append((name, sname, worst[2]))
print("\nlowest pair overall:", min(worst_all, key=lambda w: w[2]))

fails = 0
for name, A, B, need, under in CROSS:
    print(f"\n{name} (need >= {need} {under})")
    for sname, m in SIMS.items():
        pairs = [(a, b, de2000(lab(sim(hex2lin(a), m)), lab(sim(hex2lin(b), m)))) for a in A for b in B if a != b
                 and not (A is B and A.index(a) > A.index(b))]
        a, b, d = min(pairs, key=lambda p: p[2])
        bad = (under == "all" or sname == "normal") and d < need
        fails += bad
        print(f"  {sname:7s} min dE00 {d:5.1f} ({a} vs {b}){'  <-- FAIL' if bad else ''}")
print(f"\nstreet casing {CASING} on paper: {contrast(CASING, PAPER):.2f}:1 (edges every colored street line)")
print("cross checks:", "PASS" if not fails else f"{fails} FAIL")

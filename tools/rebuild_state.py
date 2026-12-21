"""Rebuild data/states/<ST>.json for a new DRA map of a multi-seat state (stands in for the original build tools,
which were lost; tested by rebuilding California V2: presidential votes, demographics and shapes match the old
output, and districts are measured against the real lines with Census 2020 blocks instead of county estimates).

Inputs: DRA district shapes (GeoJSON) + district data (CSV), the live <ST>.json (for `current` House results),
data/actual/<ST>.json (the real lines for each election), national.json (state outline, hex cells), and
Census 2020 block points (<blocks>/<ST>.npz from tools/dots/fetch_blocks.py) to measure how many people each new district shares with
each real district.
House model, as before: m = base + (reg + cand)/2, where base = the new district's presidential margin in the
reference year, reg = the voter-weighted House-minus-president gap of the real districts it overlaps
(uncontested ones use the state's average gap, `imp`), cand = the gap of its largest source district.
Usage: python3 tools/rebuild_state.py ST <shapes.geojson> <data.csv> <blocks dir> [--keep-numbers] [--fix=DRA:LABEL ...] [--renumber='{"10":11}']
  --fix pins a DRA district to a label (e.g. NC's eastern Democratic seat is NC-1, Memphis is TN-9) and matches the rest;
  --renumber keeps DRA's own labels except the ones listed (Virginia: {"10":11,"11":10}).   (writes data/states/ST.json; needs `npm i d3`)
"""
import sys, json, csv, re, subprocess, math
import numpy as np
import shapely
from shapely.geometry import shape, Polygon, MultiPolygon, GeometryCollection
from shapely.ops import unary_union
from scipy.optimize import linear_sum_assignment

import os
SITE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HERE = os.path.dirname(os.path.abspath(__file__))
ST, shapes_p, csv_p, BLOCKS = sys.argv[1:5]
out_p = f"{SITE}/data/states/{ST}.json"
TMP = os.environ.get("TMPDIR", "/tmp")
KEEP = "--keep-numbers" in sys.argv
FIX = [tuple(map(int, a[6:].split(":"))) for a in sys.argv if a.startswith("--fix=")]
RENUM = next(({int(k): v for k, v in json.loads(a[11:]).items()} for a in sys.argv if a.startswith("--renumber=")), None)
old = json.load(open(f"{SITE}/data/states/{ST}.json"))
act = json.load(open(f"{SITE}/data/actual/{ST}.json"))
nat = json.load(open(f"{SITE}/data/national.json"))
YEARS = {"2016": (2016, 0), "2018": (2016, 0), "2020": (2020, 0), "2022": (2020, 1), "2024": (2024, 1), "2026": (2024, 2)}  # year -> (pres ref, line set)


def path_geom(d):
    """SVG path (M/L/Z, absolute) -> shapely geometry, even-odd"""
    rings = []
    for sub in re.split(r"(?=M)", d.strip()):
        pts = [tuple(map(float, xy.split(","))) for xy in re.findall(r"-?[\d.]+,-?[\d.]+", sub)]
        if len(pts) >= 3: rings.append(Polygon(pts).buffer(0))
    g = GeometryCollection()
    for r in rings: g = g.symmetric_difference(r)
    return g.buffer(0)


def svg_path(g, nd=2):
    polys = g.geoms if hasattr(g, "geoms") else [g]
    out = []
    for p in polys:
        if p.geom_type != "Polygon" or p.is_empty: continue
        for ring in [p.exterior, *p.interiors]:
            c = np.round(np.asarray(ring.coords)[:-1], nd)
            keep = np.r_[True, np.any(np.diff(c, axis=0) != 0, axis=1)]
            c = c[keep]
            if len(c) < 3: continue
            fmt = lambda v: (f"{v:.{nd}f}".rstrip("0").rstrip(".") or "0")
            out.append("M" + "L".join(f"{fmt(x)},{fmt(y)}" for x, y in c) + "Z")
    return "".join(out)


# ---- new districts: data + projected geometry
rows = {int(r["ID"]): r for r in csv.DictReader(open(csv_p)) if r["ID"] not in ("0", "")}
subprocess.run(["node", f"{HERE}/projgeo.mjs", "geo", shapes_p, f"{TMP}/proj.geojson"], check=True)
geoms = {}
for f in json.load(open(f"{TMP}/proj.geojson"))["features"]:
    pr = f["properties"]; k = pr.get("id", pr.get("DISTRICT", pr.get("NAME")))
    try: k = int(k)
    except (TypeError, ValueError): continue
    if k in rows: geoms[k] = shape(f["geometry"]).buffer(0)
assert len(geoms) == len(rows) == old["seats"], (len(geoms), len(rows))
K = sorted(rows)

# ---- block points (population) projected
z = np.load(f"{BLOCKS}/{ST}.npz")
np.stack([z["lon"], z["lat"]], 1).astype(np.float64).tofile(f"{TMP}/ll.bin")
subprocess.run(["node", f"{HERE}/projgeo.mjs", "pts", f"{TMP}/ll.bin", f"{TMP}/xy.bin"], check=True)
xy = np.fromfile(f"{TMP}/xy.bin", np.float64).reshape(-1, 2); pop = z["counts"].sum(1).astype(float)


def assign(gs):
    """block -> index into gs (or -1)"""
    lab = np.full(len(xy), -1)
    for i, g in enumerate(gs):
        lab[shapely.contains_xy(g, xy[:, 0], xy[:, 1]) & (lab < 0)] = i
    miss = lab < 0                                   # coastal blocks just outside simplified lines: nearest district
    if miss.any():
        tree = shapely.STRtree(gs); pts = shapely.points(xy[miss])
        lab[miss] = tree.query_nearest(pts, all_matches=False)[1]
    return lab


newlab = assign([geoms[k] for k in K])
sets = []
for s in act["sets"]:
    ds = s["districts"]; gs = [path_geom(d["path"]) for d in ds]
    lab = assign(gs)
    P = np.zeros((len(K), len(ds)))
    np.add.at(P, (newlab, lab), pop)
    sets.append({"ids": [d["id"] for d in ds], "ns": [d["n"] for d in ds], "P": P})

# ---- numbering: match the 2026 lines (log-Jaccard, Hungarian)
SI = {y: next(i for i, st_ in enumerate(act["sets"]) if int(y) in st_["years"]) for y in YEARS}   # which real lines each year used
S26 = sets[SI["2026"]]
P26 = S26["P"]; a = P26.sum(1, keepdims=True); b = P26.sum(0, keepdims=True)
J = P26 / (a + b - P26)
cost = -np.log(np.maximum(J, 1e-9))
for a, lab in FIX:
    i, j = K.index(a), S26["ns"].index(lab); cost[i, :] = 1e6; cost[:, j] = 1e6; cost[i, j] = -1e6
r_, c_ = linear_sum_assignment(cost)
num = {K[i]: (K[i] if KEEP else S26["ns"][j]) for i, j in zip(r_, c_)}
if RENUM is not None: num = {k: RENUM.get(k, k) for k in K}
kept = sum(P26[i, j] for i, j in zip(r_, c_) if num[K[i]] == S26["ns"][j]) / P26.sum()
print(f"numbering: {sum(1 for k in K if num[k] != k)} labels changed; {kept:.0%} of people stay in a same-numbered district")

# ---- outline, paths, label points
st = nat["states"][ST]; outline = path_geom(st["path"])
dg = {k: shapely.simplify(geoms[k], 0.01, preserve_topology=True).buffer(0) for k in K}
gap = outline.difference(unary_union(list(dg.values())))
for piece in getattr(gap, "geoms", [gap]):       # fill slivers between DRA's coast and the Census outline
    if piece.area < 1e-6: continue
    best = max(K, key=lambda k: dg[k].buffer(0.02).intersection(piece).area)
    if dg[best].buffer(0.02).intersects(piece): dg[best] = dg[best].union(piece)
for k in K:
    g = dg[k].intersection(outline.buffer(0.02))
    if g.geom_type == "GeometryCollection": g = unary_union([x for x in g.geoms if x.area > 0])
    dg[k] = g


def label_point(g):
    big = max(getattr(g, "geoms", [g]), key=lambda p: p.area)
    p = shapely.ops.polylabel(big, tolerance=0.01) if hasattr(shapely, "ops") else big.representative_point()
    return [round(p.x, 2), round(p.y, 2)]


import shapely.ops

# ---- hex cells: the state's cells keep their places; districts are assigned to them by geography
cells = [i for i, c in enumerate(nat["hex"]["cells"]) if c[2] == ST]
kk = len(cells) // len(K)
cxy = np.array([nat["hex"]["cells"][i][:2] for i in cells])
gx = np.array([np.average(xy[newlab == i], axis=0, weights=pop[newlab == i]) for i in range(len(K))])
norm = lambda v: (v - v.min(0)) / (v.max(0) - v.min(0))
D = ((norm(cxy)[:, None, :] - norm(gx)[None, :, :]) ** 2).sum(-1)          # cells x districts
caps = [kk + (1 if i < len(cells) - kk * len(K) else 0) for i in range(len(K))]
owner = np.empty(len(cells), int)
cn, gn = norm(cxy), norm(gx)


def bisect(cix, dix):
    """split the cells across the long axis of the group, in proportion to the districts on each side"""
    if len(dix) == 1: owner[cix] = dix[0]; return
    pts = cn[cix]; ax = np.linalg.svd(pts - pts.mean(0), full_matrices=False)[2][0]
    dix = sorted(dix, key=lambda d_: gn[d_] @ ax); cix = sorted(cix, key=lambda c_: cn[c_] @ ax)
    h = len(dix) // 2; m = sum(caps[d_] for d_ in dix[:h])
    bisect(cix[:m], dix[:h]); bisect(cix[m:], dix[h:])


bisect(list(range(len(cells))), list(range(len(K))))
R = nat["hex"]["R"]
nb = [[j for j in range(len(cells)) if j != i and np.hypot(*(cxy[i] - cxy[j])) < R * 1.9] for i in range(len(cells))]
edges = [(i, j) for i in range(len(cells)) for j in nb[i] if i < j]


def pieces(dd):
    ix = set(np.flatnonzero(owner == dd)); n = 0
    while ix:
        n += 1; st = [ix.pop()]
        while st:
            u = st.pop()
            for v in nb[u]:
                if v in ix: ix.remove(v); st.append(v)
    return n


improved = True
while improved:   # swap neighboring cells between districts while it joins split-up districts (or, at equal pieces, fits geography better)
    improved = False
    for a_, b_ in edges:
        d1, d2 = owner[a_], owner[b_]
        if d1 == d2: continue
        before = (pieces(d1) + pieces(d2), D[a_, d1] + D[b_, d2])
        owner[a_], owner[b_] = d2, d1
        after = (pieces(d1) + pieces(d2), D[a_, d2] + D[b_, d1])
        if after < (before[0], before[1] - 1e-9): improved = True
        else: owner[a_], owner[b_] = d1, d2
print("hex: districts in more than one piece:", sum(pieces(dd) > 1 for dd in range(len(K))))
hexof = {K[i]: [] for i in range(len(K))}
for cell in range(len(cells)): hexof[K[owner[cell]]].append(cells[cell])

# ---- districts
cur = old["current"]


def gap_of(o, y):
    e = cur.get(o, {}).get(y)
    if e is None: return None, True
    if e.get("hm") is None: return e.get("imp"), True
    return e["hm"] - e["pm"], False


def m_of(r, yr):
    d, rr, t = (int(r[f"E_{yr % 100}_PRES_{x}"]) for x in ("Dem", "Rep", "Total")); return (rr - d) / t


AGE = ["U5", "5_9", "10_14", "15_17", "18_19", "20", "21", "22_24", "25_29", "30_34", "35_39", "40_44", "45_49", "50_54", "55_59",
       "60_61", "62_64", "65_66", "67_69", "70_74", "75_79", "80_84", "O84"]
EDU = ["NoHS", "HS", "SomeCol", "Assoc", "Bach", "Master", "Prof", "Doc"]
INC = ["U10K", "10_15K", "15_20K", "20_25K", "25_30K", "30_35K", "35_40K", "40_45K", "45_50K", "50_60K", "60_75K", "75_100K", "100_125K", "125_150K", "150_200K", "O200K"]
out = []
for i, k in enumerate(K):
    r = rows[k]; n = num[k]; I = lambda c: int(float(r[c]))
    cv = [I(f"V_24_CVAP_{g}") for g in ("White", "Hispanic", "Black", "Asian")]
    house = {}
    for y, (ref, si) in YEARS.items():
        S = sets[SI[y]]; w = S["P"][i] / S["P"][i].sum()
        order = np.argsort(-w); parts = [(S["ids"][j], float(w[j])) for j in order if w[j] >= 0.0005]
        tot = sum(x for _, x in parts); parts = [(o, x / tot) for o, x in parts]
        gaps = {o: gap_of(o, y) for o, _ in parts}
        reg = sum(x * gaps[o][0] for o, x in parts)
        o0, w0 = parts[0]; s0 = gaps[o0][0]
        adj = (reg + s0) / 2; base = m_of(r, ref)
        h = {"ref": ref, "base": round(base, 5), "parts": [{"o": o, "w": round(x, 4)} for o, x in parts], "reg": round(reg, 5),
             "cand": {"o": o0, "s": round(s0, 5), "k": 0.5, "w": round(w0, 4)}, "adj": round(adj, 5), "m": round(base + adj, 5)}
        unc = [(o, x) for o, x in parts if gaps[o][1] and x >= 0.005]
        if unc:
            o, x = max(unc, key=lambda t: t[1]); im = gaps[o][0]
            lean = f"{'D' if im < 0 else 'R'}+{abs(im) * 100:.1f}"
            h["note"] = (f"Of this district’s voters, {round(x * 100)}% came from {o}, which had no D-vs-R race, so those voters get "
                         f"{old['name']}’s average House-vs-president gap among its contested {y} races ({lean})")
        house[y] = h
    out.append({"id": f"{ST}-{n}", "n": n, "path": svg_path(dg[k]), "lp": label_point(dg[k]),
                "pres": {str(yr): [I(f"E_{yr % 100}_PRES_Dem"), I(f"E_{yr % 100}_PRES_Rep"), I(f"E_{yr % 100}_PRES_Total")] for yr in (2016, 2020, 2024)},
                "demo": {"race": cv + [I("V_24_CVAP_Total") - sum(cv)], "edu": [I(f"X_22_2022_Education_{e}") for e in EDU],
                         "age": [I(f"X_22_2022_Age_by_Sex_Male_{a}") + I(f"X_22_2022_Age_by_Sex_Female_{a}") for a in AGE],
                         "inc": [I(f"X_22_2022_Income_Expanded_{x}") for x in INC], "pop": I("T_20_CENS_Total"),
                         "land": round(float(r["X_20_2020_Density_aland"]) / 2589988.11, 1)},
                "house": house, "hex": sorted(hexof[k])})
out.sort(key=lambda d: d["n"])
res = dict(old)
res["districts"] = out
res["validation"] = {key: {d["id"]: {"votes": 1.0, "margin_gap_pts": 0.0} for d in out} for key in old["validation"]}
json.dump(res, open(out_p, "w"), separators=(",", ":"))
print("wrote", out_p)

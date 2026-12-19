"""Where-people-live density for every proposed district (and each state), from 2020 Census blocks.
For each person: local density = people per sq mi in the ~1.5 km square around them (0.5 km grid, 3x3 cells);
regional population = people in the ~25 km square around them. Classes: urban (local >= 4,000/sq mi),
rural (local < 500), otherwise suburban if >= 100,000 people live in the regional square, else small town.
Typical density = population-weighted geometric mean of local density. Grids are equal-area (Albers for the
lower 48 + DC, so metro areas that cross state lines are counted whole; Lambert azimuthal for AK and HI).
Writes districts[i].dens = {typ, mix:[urban, suburban, town, rural]} and a statewide dens into data/states/*.json."""
import glob, json, re, subprocess, os, sys, numpy as np, shapely
from shapely.geometry import Polygon, GeometryCollection
from scipy.ndimage import uniform_filter
HERE = os.path.dirname(os.path.abspath(__file__)); SITE = os.path.dirname(HERE); BLK = sys.argv[1];   # usage: python3 tools/build_density.py <blocks dir from tools/dots/fetch_blocks.py>
CELL = 0.5; R = 6371.0; MI2 = 2.589988
rad = np.radians
def albers(lon, lat, lon0=-96, lat0=37.5, p1=29.5, p2=45.5):
    n = (np.sin(rad(p1)) + np.sin(rad(p2))) / 2; C = np.cos(rad(p1)) ** 2 + 2 * n * np.sin(rad(p1))
    r0 = np.sqrt(C - 2 * n * np.sin(rad(lat0))) / n; r = np.sqrt(C - 2 * n * np.sin(rad(lat))) / n; t = n * rad(lon - lon0)
    return R * r * np.sin(t), R * (r0 - r * np.cos(t))
def laea(lon, lat, lon0, lat0):
    l, p, l0, p0 = rad(lon), rad(lat), rad(lon0), rad(lat0)
    k = np.sqrt(2 / (1 + np.sin(p0) * np.sin(p) + np.cos(p0) * np.cos(p) * np.cos(l - l0)))
    return R * k * np.cos(p) * np.sin(l - l0), R * k * (np.cos(p0) * np.sin(p) - np.sin(p0) * np.cos(p) * np.cos(l - l0))
blocks = {os.path.basename(f)[:-4]: np.load(f) for f in glob.glob(f'{BLK}/*.npz')}
L, CLS = {}, {}
for grp, sts, proj in [('L48', [s for s in blocks if s not in ('AK', 'HI')], albers),
                      ('AK', ['AK'], lambda lo, la: laea(np.where(lo > 0, lo - 360, lo), la, -154, 63)),
                      ('HI', ['HI'], lambda lo, la: laea(lo, la, -157, 20.5))]:
    xs, ys, ps, idx = [], [], [], []
    for s in sts:
        z = blocks[s]; x, y = proj(z['lon'], z['lat']); xs.append(x); ys.append(y); ps.append(z['counts'].sum(1).astype(np.float32)); idx.append((s, len(x)))
    x = np.concatenate(xs); y = np.concatenate(ys); p = np.concatenate(ps)
    ix = ((x - x.min()) / CELL).astype(np.int64) + 30; iy = ((y - y.min()) / CELL).astype(np.int64) + 30
    H, W = iy.max() + 31, ix.max() + 31
    G = np.bincount(iy * W + ix, weights=p, minlength=H * W).astype(np.float32).reshape(H, W)
    loc = uniform_filter(G, 3, mode='constant') / (CELL * CELL) * MI2      # people per sq mi, ~1.5 km square
    reg = uniform_filter(G, 51, mode='constant') * 51 * 51                  # people in the ~25 km square
    l = loc[iy, ix]; g = reg[iy, ix]; del G, loc, reg
    c = np.where(l >= 4000, 0, np.where(l < 500, 3, np.where(g >= 100000, 1, 2))).astype(np.int8)
    o = 0
    for s, n in idx: L[s] = l[o:o + n]; CLS[s] = c[o:o + n]; o += n
    print(grp, 'grid', H, 'x', W, flush=True)
def path_geom(d):
    g = GeometryCollection()
    for sub in re.split(r"(?=M)", d.strip()):
        pts = [tuple(map(float, xy.split(","))) for xy in re.findall(r"-?[\d.]+,-?[\d.]+", sub)]
        if len(pts) >= 3: g = g.symmetric_difference(Polygon(pts).buffer(0))
    return g.buffer(0)
def summary(w, l, c):
    return {'typ': int(round(float(np.exp(np.average(np.log(np.maximum(l, 1)), weights=w))))), 'mix': [int(round(float(w[c == k].sum()))) for k in range(4)]}
for f in sorted(glob.glob(f'{SITE}/data/states/*.json')):
    j = json.load(open(f)); st = j['state'] if 'state' in j else os.path.basename(f)[:2]
    z = blocks[st]; pop = z['counts'].sum(1).astype(float); l, c = L[st], CLS[st]
    j['dens'] = summary(pop, l, c)
    ds = j['districts']
    if len(ds) == 1: ds[0]['dens'] = j['dens']
    else:
        np.stack([z['lon'], z['lat']], 1).astype(np.float64).tofile('/tmp/ll.bin')
        subprocess.run(['node', f'{HERE}/projgeo.mjs', 'pts', '/tmp/ll.bin', '/tmp/xy.bin'], check=True)
        xy = np.fromfile('/tmp/xy.bin', np.float64).reshape(-1, 2)
        gs = [path_geom(d['path']) for d in ds]; lab = np.full(len(xy), -1)
        for i, g_ in enumerate(gs): lab[shapely.contains_xy(g_, xy[:, 0], xy[:, 1]) & (lab < 0)] = i
        miss = lab < 0
        if miss.any(): lab[miss] = shapely.STRtree(gs).query_nearest(shapely.points(xy[miss]), all_matches=False)[1]
        for i, d in enumerate(ds): m = lab == i; d['dens'] = summary(pop[m], l[m], c[m])
    json.dump(j, open(f, 'w'), separators=(',', ':'))
    print(st, j['dens'], flush=True)

"""Racial dot map tiles for the site, from Census 2020 block counts (fetch_blocks.py).

Every person is placed at a random point around their block's interior point (a soft Gaussian spread
sized to the block's land area, so big rural blocks fade out instead of showing as hard circles), projected with the site's own projection (d3.geoAlbersUsa, scale 1300). People are then
counted per pixel at six zoom levels (1, 2, 4, ... 32 pixels per map unit) and drawn as 2048 px WebP tiles:
  - levels 4-5 (zoomed in): each pixel takes the color of one person in it, picked at random in proportion
    to the counts, so mixed places look speckled the way a dot map does;
  - levels 0-3: each pixel is the count-weighted blend of the group colors.
Opacity follows population density, so empty land stays clear.
Output: <site>/data/dots/<level>/<tx>_<ty>.webp and data/dots/index.json
Usage: python3 render_tiles.py <blocks dir> <site dir>     (needs `npm i d3` next to project.mjs; ~5 min, ~2.5 GB RAM)
"""
import os, sys, json, glob, subprocess
import numpy as np
from PIL import Image

BLK, SITE = sys.argv[1], sys.argv[2]
WORK = os.environ.get("DOTS_WORK", "/tmp/dots-work")   # ~1.3 GB of scratch
X0, Y0, X1, Y1 = -60.0, 0.0, 980.0, 616.0          # map-unit extent covered (AK's Aleutians reach x < 0)
TILE, LMAX = 2048, 5
GROUPS = ["White", "Black", "Hispanic", "Asian", "Other"]
PAL = np.array([[111, 168, 255], [76, 175, 80], [255, 176, 0], [255, 79, 79], [156, 138, 90]], np.float32)
KM_PER_UNIT = 1 / 0.2045                          # ~4.89 km per map unit at scale 1300 (lower 48)
W5 = int(round((X1 - X0) * 2 ** LMAX)); H5 = int(round((Y1 - Y0) * 2 ** LMAX))
W5 += (-W5) % 64; H5 += (-H5) % 64                # keep every level's size whole
NTX5 = -(-W5 // TILE)
rng = np.random.default_rng(2020)
os.makedirs(WORK, exist_ok=True)


def alpha_of(total, level):
    area = (KM_PER_UNIT / 2 ** level) ** 2         # km^2 per pixel
    d = total / area
    return np.clip(np.log10(1 + d / 5) / np.log10(1 + 1000 / 5), 0, 1) ** 0.75


def save(rgba, level, tx, ty, lossless=True):
    if not rgba[..., 3].any(): return False
    d = f"{SITE}/data/dots/{level}"; os.makedirs(d, exist_ok=True)
    im = Image.fromarray(rgba, "RGBA")
    if lossless: im.save(f"{d}/{tx}_{ty}.webp", lossless=True, quality=60, method=4)
    else: im.save(f"{d}/{tx}_{ty}.webp", quality=88, alpha_quality=90, method=5)   # smooth blended levels
    return True


def render(counts, level, dither):
    """counts: (h, w, 5) -> RGBA uint8"""
    h, w, _ = counts.shape
    tot = counts.sum(-1, dtype=np.int64)
    out = np.zeros((h, w, 4), np.uint8)
    m = tot > 0
    c = counts[m].astype(np.float32)
    if dither:
        u = rng.random(len(c), dtype=np.float32) * c.sum(1)
        g = (u[:, None] >= np.cumsum(c, 1)).sum(1).clip(0, 4)
        rgb = PAL[g]
    else:
        rgb = c @ PAL / c.sum(1, keepdims=True)
    out[m, :3] = np.round(rgb).astype(np.uint8)
    out[m, 3] = np.round(alpha_of(tot[m], level) * 255).astype(np.uint8)
    return out


def bucket():
    """pass 1: every person -> (level-5 tile, pixel, group), appended to one file per tile"""
    files = {}
    for f in sorted(glob.glob(f"{BLK}/*.npz")):
        z = np.load(f)
        ll = np.stack([z["lon"], z["lat"]], 1).astype(np.float64)
        ll.tofile(f"{WORK}/ll.bin")
        subprocess.run(["node", os.path.join(os.path.dirname(os.path.abspath(__file__)), "project.mjs"), f"{WORK}/ll.bin", f"{WORK}/xy.bin"], check=True)
        xy = np.fromfile(f"{WORK}/xy.bin", np.float32).reshape(-1, 3)
        ok = np.isfinite(xy[:, 0])
        x, y, s = xy[ok, 0], xy[ok, 1], xy[ok, 2]
        R = np.sqrt(np.maximum(z["aland"][ok], 2000) / np.pi) / 1000 * s      # block's equal-area radius, map units
        cnt = z["counts"][ok]
        for g in range(5):
            idx = np.repeat(np.arange(len(x)), cnt[:, g])
            sd = 0.6 * R[idx]
            px = ((x[idx] + sd * rng.standard_normal(len(idx), dtype=np.float32) - X0) * 2 ** LMAX).astype(np.int64)
            py = ((y[idx] + sd * rng.standard_normal(len(idx), dtype=np.float32) - Y0) * 2 ** LMAX).astype(np.int64)
            k = (px >= 0) & (px < W5) & (py >= 0) & (py < H5)
            px, py = px[k], py[k]
            tile = (py // TILE) * NTX5 + px // TILE
            packed = (((py % TILE) * TILE + px % TILE) * 8 + g).astype(np.uint32)
            order = np.argsort(tile, kind="stable"); tile, packed = tile[order], packed[order]
            cut = np.flatnonzero(np.diff(tile)) + 1
            for a, b in zip(np.r_[0, cut], np.r_[cut, len(tile)]):
                t_id = int(tile[a])
                if t_id not in files: files[t_id] = open(f"{WORK}/t{t_id}.bin", "ab")
                packed[a:b].tofile(files[t_id])
        print(os.path.basename(f), int(cnt.sum()), flush=True)
    for fh in files.values(): fh.close()


def build():
    index = {"x0": X0, "y0": Y0, "tile": TILE, "w5": W5, "h5": H5, "levels": {}, "groups": GROUPS,
             "colors": ["#%02x%02x%02x" % tuple(int(v) for v in c) for c in PAL]}
    W4, H4 = W5 // 2, H5 // 2
    L4 = np.zeros((H4, W4, 5), np.uint16)
    have5 = []
    for f in sorted(glob.glob(f"{WORK}/t*.bin"), key=lambda p: int(os.path.basename(p)[1:-4])):
        t_id = int(os.path.basename(f)[1:-4]); ty, tx = divmod(t_id, NTX5)
        packed = np.fromfile(f, np.uint32)
        c = np.bincount(packed, minlength=TILE * TILE * 8).reshape(TILE, TILE, 8)[..., :5]
        h = min(TILE, H5 - ty * TILE); w = min(TILE, W5 - tx * TILE)
        c = c[:h, :w]
        if save(render(c, 5, True), 5, tx, ty): have5.append([tx, ty])
        c2 = c.reshape(h // 2, 2, w // 2, 2, 5).sum((1, 3))
        L4[ty * TILE // 2: ty * TILE // 2 + h // 2, tx * TILE // 2: tx * TILE // 2 + w // 2] += np.minimum(c2, 65535).astype(np.uint16)
        print("L5", tx, ty, int(c.sum()), flush=True)
    index["levels"]["5"] = have5
    grid = L4
    for level in range(4, 0, -1):          # level 0 isn't used: the page starts at level 1
        H, W = grid.shape[:2]; have = []
        for ty in range(-(-H // TILE)):
            for tx in range(-(-W // TILE)):
                c = grid[ty * TILE:(ty + 1) * TILE, tx * TILE:(tx + 1) * TILE]
                if c.any() and save(render(c, level, level >= 4), level, tx, ty, level >= 4): have.append([tx, ty])
        index["levels"][str(level)] = have
        print("level", level, len(have), flush=True)
        if level:
            grid = grid.reshape(H // 2, 2, W // 2, 2, 5).sum((1, 3), dtype=np.uint32)
    json.dump(index, open(f"{SITE}/data/dots/index.json", "w"), separators=(",", ":"))


if __name__ == "__main__":
    if not glob.glob(f"{WORK}/t*.bin"): bucket()
    build()

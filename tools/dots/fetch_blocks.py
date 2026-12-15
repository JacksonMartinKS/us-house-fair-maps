"""Census 2020 PL 94-171 block data -> per-state npz (lon, lat, land area, race counts) for the racial dot map.
Groups: 0 White, 1 Black, 2 Hispanic, 3 Asian (incl. Pacific Islander), 4 Native American / other / multiracial (all non-Hispanic)."""
import os, sys, zipfile, io, subprocess
import numpy as np, pandas as pd
BASE = "https://www2.census.gov/programs-surveys/decennial/2020/data/01-Redistricting_File--PL_94-171"
STATES = {"AL":"Alabama","AK":"Alaska","AZ":"Arizona","AR":"Arkansas","CA":"California","CO":"Colorado","CT":"Connecticut","DE":"Delaware",
 "DC":"District_of_Columbia","FL":"Florida","GA":"Georgia","HI":"Hawaii","ID":"Idaho","IL":"Illinois","IN":"Indiana","IA":"Iowa","KS":"Kansas",
 "KY":"Kentucky","LA":"Louisiana","ME":"Maine","MD":"Maryland","MA":"Massachusetts","MI":"Michigan","MN":"Minnesota","MS":"Mississippi",
 "MO":"Missouri","MT":"Montana","NE":"Nebraska","NV":"Nevada","NH":"New_Hampshire","NJ":"New_Jersey","NM":"New_Mexico","NY":"New_York",
 "NC":"North_Carolina","ND":"North_Dakota","OH":"Ohio","OK":"Oklahoma","OR":"Oregon","PA":"Pennsylvania","RI":"Rhode_Island",
 "SC":"South_Carolina","SD":"South_Dakota","TN":"Tennessee","TX":"Texas","UT":"Utah","VT":"Vermont","VA":"Virginia","WA":"Washington",
 "WV":"West_Virginia","WI":"Wisconsin","WY":"Wyoming"}
OUT = sys.argv[1] if len(sys.argv) > 1 else "blocks"; DL = OUT; os.makedirs(OUT, exist_ok=True)   # usage: python3 fetch_blocks.py <out dir>
for st, name in STATES.items():
    out = f"{OUT}/{st}.npz"
    if os.path.exists(out): continue
    z = f"{DL}/{st.lower()}2020.pl.zip"
    if not os.path.exists(z):
        subprocess.run(["curl", "-s", "--max-time", "600", "-o", z, f"{BASE}/{name}/{st.lower()}2020.pl.zip"], check=True)
    with zipfile.ZipFile(z) as zf:
        geo = pd.read_csv(zf.open(f"{st.lower()}geo2020.pl"), sep="|", header=None, encoding="latin-1", dtype=str,
                          usecols=[2, 7, 84, 90, 92, 93])
        seg = pd.read_csv(zf.open(f"{st.lower()}000012020.pl"), sep="|", header=None, dtype=str, usecols=[4, 76, 77, 80, 81, 82, 83, 84, 85, 86])
    geo = geo[geo[2] == "750"]
    geo = geo[geo[90].astype(int) > 0]
    seg = seg.set_index(4).loc[geo[7].values]
    v = seg.astype(np.int64)
    counts = np.stack([v[80], v[81], v[77], v[83] + v[84], v[82] + v[85] + v[86]], 1).astype(np.uint32)
    assert (counts.sum(1) == v[76].values).all()
    np.savez_compressed(out, lon=geo[93].astype(float).values, lat=geo[92].astype(float).values,
                        aland=geo[84].astype(float).values, counts=counts)
    print(st, len(geo), int(counts.sum()), flush=True)
    os.remove(z)

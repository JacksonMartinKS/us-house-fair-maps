// lon/lat (float64 pairs) -> site map units with the site's projection; also map units per km at each point
import * as d3 from 'd3';   // npm i d3
import fs from 'fs';
const p = d3.geoAlbersUsa().scale(1300).translate([487.5, 305]);
const [, , inp, out] = process.argv;
const b = fs.readFileSync(inp); const a = new Float64Array(b.buffer, b.byteOffset, b.length / 8);
const n = a.length / 2, o = new Float32Array(n * 3);
for (let i = 0; i < n; i++) {
  const q = p([a[2 * i], a[2 * i + 1]]), r = q && p([a[2 * i], a[2 * i + 1] + 0.01]);
  if (!q || !r) { o[3 * i] = NaN; continue; }
  o[3 * i] = q[0]; o[3 * i + 1] = q[1]; o[3 * i + 2] = Math.hypot(r[0] - q[0], r[1] - q[1]) / 1.11195;
}
fs.writeFileSync(out, Buffer.from(o.buffer));

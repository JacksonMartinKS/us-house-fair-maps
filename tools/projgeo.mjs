// project a lon/lat GeoJSON (or a raw float64 lon/lat array) with the site's projection
import * as d3 from 'd3';   // npm i d3
import fs from 'fs';
const p = d3.geoAlbersUsa().scale(1300).translate([487.5, 305]);
const [, , mode, inp, out] = process.argv;
if (mode === 'geo') {
  const g = JSON.parse(fs.readFileSync(inp, 'utf8'));
  const walk = c => typeof c[0] === 'number' ? (p(c) || [NaN, NaN]) : c.map(walk);
  for (const f of g.features) f.geometry.coordinates = walk(f.geometry.coordinates);
  fs.writeFileSync(out, JSON.stringify(g));
} else {
  const b = fs.readFileSync(inp); const a = new Float64Array(b.buffer, b.byteOffset, b.length / 8);
  const o = new Float64Array(a.length);
  for (let i = 0; i < a.length; i += 2) { const q = p([a[i], a[i + 1]]); o[i] = q ? q[0] : NaN; o[i + 1] = q ? q[1] : NaN; }
  fs.writeFileSync(out, Buffer.from(o.buffer));
}

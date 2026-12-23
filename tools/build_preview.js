// Renders preview.png, the 1200x630 image that link previews (og:image) show.
// The map and both seat totals come from the live page, so rerun this after a map update.
//   python3 -m http.server 8765          (from the repo root)
//   node tools/build_preview.js [baseUrl] [out.png]
// Needs playwright, d3@7 and @fontsource/barlow + barlow-condensed in node_modules.
const fs = require('fs'), path = require('path');
const { chromium } = require('playwright');
const BASE = process.argv[2] || 'http://localhost:8765/', OUT = process.argv[3] || path.join(__dirname, '..', 'preview.png');
const mod = n => { for (const r of [path.join(__dirname, 'node_modules'), ...(process.env.NODE_PATH || '').split(':')]) { const f = path.join(r, n); if (r && fs.existsSync(f)) return f; } throw new Error('missing ' + n); };
const D3 = fs.readFileSync(mod('d3/dist/d3.min.js'), 'utf8');
const face = (fam, pkg, w) => `@font-face{font-family:"${fam}";font-weight:${w};src:url(data:font/woff2;base64,${fs.readFileSync(mod(`@fontsource/${pkg}/files/${pkg}-latin-${w}-normal.woff2`)).toString('base64')}) format("woff2")}`;
const FONTS = [500, 600, 700].map(w => face('Barlow', 'barlow', w)).join('') + [700, 800].map(w => face('Barlow Condensed', 'barlow-condensed', w)).join('');

(async () => {
  const b = await chromium.launch();
  const p = await b.newPage({ viewport: { width: 1500, height: 1250 }, deviceScaleFactor: 2 });
  const errs = []; p.on('pageerror', e => errs.push(e.message));
  await p.route('**/*', r => {
    const u = r.request().url();
    if (u.includes('cdnjs') && u.includes('d3')) return r.fulfill({ body: D3, contentType: 'application/javascript' });
    if (u.startsWith('https://fonts.googleapis.com')) return r.fulfill({ body: FONTS, contentType: 'text/css' });
    return u.startsWith(BASE) || u.startsWith('data:') ? r.continue() : r.abort();
  });
  await p.addInitScript(() => { for (const [k, v] of [['theme', 'dark'], ['dots', 'off'], ['shade', 'margin'], ['plan', 'fair']]) localStorage.setItem('hfm-' + k, v); });
  await p.goto(BASE + 'index.html'); await p.waitForTimeout(2500); await p.evaluate(() => document.fonts.ready);
  await p.addStyleTag({ content: ':root{--ind:#000!important}.zbtns,.maphint,.dlab{display:none!important}.mapcard{border:none!important;border-radius:0!important;background:transparent!important}' });
  const count = () => p.evaluate(() => { let d = 0, r = 0; for (const id of ORDER) valueOf(DIST[id], 'h2026').winner === 'D' ? d++ : r++; return [d, r]; });
  await p.evaluate(() => { setView('map'); setDS('h2026'); }); await p.waitForTimeout(1500);
  const fair = await count(), bg = await p.evaluate(() => getComputedStyle(document.body).backgroundColor);
  const map = (await (await p.$('#mapcard')).screenshot()).toString('base64');
  await p.evaluate(() => setPlan('real')); await p.waitForTimeout(1500);
  const real = await count();
  if (errs.length || fair[0] + fair[1] !== 435 || real[0] + real[1] !== 435) throw new Error('bad page state ' + JSON.stringify({ errs, fair, real }));

  const logo = fs.readFileSync(path.join(__dirname, '..', 'favicon.svg')).toString('base64');
  const row = (l, s, [d, r], c) => `<div class="row ${c}"><div class="w">${l}<small>${s}</small></div><div class="v"><b class="D">${d}</b>–<b class="R">${r}</b></div></div>`;
  const q = await b.newPage({ viewport: { width: 1200, height: 630 } });
  await q.setContent(`<!doctype html><meta charset="utf-8"><style>${FONTS}
    *{box-sizing:border-box;margin:0}body{width:1200px;height:630px;overflow:hidden;position:relative;background:${bg};color:#efeaf0;font-family:Barlow}
    .map{position:absolute;left:462px;top:62px;width:735px}
    .l{position:absolute;left:52px;top:52px;width:470px}
    .brand{display:flex;align-items:center;gap:12px;font-weight:700;font-size:25px}.brand img{width:44px;height:44px}
    h1{font:800 72px/.98 "Barlow Condensed";letter-spacing:-.5px;margin:26px 0 28px}
    .lab{font-weight:600;font-size:23px;color:#b3aab8;border-top:2px solid #3a3440;padding-top:16px;width:390px}
    .row{display:flex;align-items:center;justify-content:space-between;width:390px;margin-top:8px}
    .w{font-weight:700;font-size:27px;line-height:1.05}.w small{display:block;font-weight:500;font-size:21px;color:#b3aab8;margin-top:3px}
    .v{font:700 54px/1 "Barlow Condensed"}.fair .v{font-size:76px}.v b{font-weight:800}.D{color:#7c96ff}.R{color:#f4705f}
  </style><img class="map" src="data:image/png;base64,${map}"><div class="l">
    <div class="brand"><img src="data:image/svg+xml;base64,${logo}">US House Fair Maps</div>
    <h1>What if every<br>state drew fair<br>House maps?</h1>
    <div class="lab">2026 House seats, Dem–Rep</div>
    ${row('Fair maps', 'implied', fair, 'fair')}${row('Real maps', 'actual result', real, '')}</div>`);
  await q.evaluate(() => document.fonts.ready); await q.waitForTimeout(400);
  await q.screenshot({ path: OUT });
  console.log('fair', fair.join('-'), '| real', real.join('-'), '|', OUT, fs.statSync(OUT).size, 'bytes');
  await b.close();
})().catch(e => { console.error(e); process.exit(1); });

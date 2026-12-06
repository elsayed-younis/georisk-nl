// Dev-only: end-to-end check of the preview's controls in headless Chrome. Prints one PASS/FAIL line per check and
// exits 1 if any failed.
// usage: node tools/preview/smoke.js <preview.html | http url> [shots dir]
const { chromium } = require('playwright');
const path = require('path');

(async () => {
  const [,, file, shots] = process.argv;
  const url = /^https?:/.test(file) ? file : 'file://' + path.resolve(file);
  const b = await chromium.launch({ args: ['--use-gl=angle', '--use-angle=metal', '--ignore-gpu-blocklist'] });
  let failed = 0;
  const ok = (name, cond, info = '') => { if (!cond) failed++; console.log(`${cond ? 'PASS' : 'FAIL'}  ${name}${info === '' ? '' : '  [' + info + ']'}`); };
  const open = async (hash = '', { width = 1440, height = 900, dpr = 1, init, expectWarn = false } = {}) => {
    const ctx = await b.newContext({ viewport: { width, height }, deviceScaleFactor: dpr, acceptDownloads: true });
    if (init) await ctx.addInitScript(init);
    const p = await ctx.newPage();
    p.errs = [];
    // handled failures are logged as warnings (deck, buildings): on a healthy run they count as errors too
    p.on('console', m => { if (m.type() === 'error' || (!expectWarn && m.type() === 'warning' && /^(deck|buildings)/.test(m.text()))) p.errs.push(m.text().slice(0, 200)); });
    p.on('pageerror', e => p.errs.push('pageerror ' + String(e).slice(0, 200)));
    await p.goto(url + hash);
    await p.waitForFunction(() => window.__bldReady !== undefined, null, { timeout: 90000 });
    await p.waitForTimeout(1200);
    return p;
  };
  const st = p => p.evaluate(() => window.__st());
  const vs = p => p.evaluate(() => { const v = window.__deck.props.viewState; return { lon: v.longitude, lat: v.latitude, zoom: v.zoom, pitch: v.pitch, bearing: v.bearing }; });
  const shot = async (p, name) => { if (shots) await p.screenshot({ path: path.join(shots, name + '.png') }); };
  const text = (p, sel) => p.evaluate(s => document.querySelector(s).textContent, sel);

  // ---------------------------------------------------------------- desktop
  let p = await open();
  let s = await st(p);
  ok('loads, deck running', !s.gldead && s.running);
  ok('4,116 cells embedded', s.cells === 4116, s.cells);
  ok('buildings label', /^[\d,]+ rendered \(3D\) \/ [\d,]+ total in master table$/.test(await text(p, '#bldnote')), await text(p, '#bldnote'));
  await shot(p, 'r_01_terrain');

  // camera: left drag pans, shift + left drag turns, the right button never opens the menu or sticks
  const box = await p.locator('#map').boundingBox(), cx = box.x + box.width / 2, cy = box.y + box.height / 2;
  const drag = async (dx, dy, opt = {}) => {
    if (opt.shift) await p.keyboard.down('Shift');
    await p.mouse.move(cx, cy); await p.mouse.down({ button: opt.button || 'left' });
    await p.mouse.move(cx + dx / 2, cy + dy / 2, { steps: 4 }); await p.mouse.move(cx + dx, cy + dy, { steps: 4 });
    await p.mouse.up({ button: opt.button || 'left' });
    if (opt.shift) await p.keyboard.up('Shift');
    await p.waitForTimeout(500);
  };
  let v0 = await vs(p); await drag(120, 40); let v1 = await vs(p);
  ok('left drag pans', Math.abs(v1.lon - v0.lon) > 1e-4 && v1.bearing === v0.bearing && v1.pitch === v0.pitch, `dlon ${(v1.lon - v0.lon).toFixed(4)}`);
  v0 = v1; await drag(140, 0, { shift: true }); v1 = await vs(p);
  ok('shift + left drag turns', Math.abs(v1.bearing - v0.bearing) > 1, `dbearing ${(v1.bearing - v0.bearing).toFixed(1)}`);
  await p.evaluate(() => { window.__cm = []; document.addEventListener('contextmenu', e => window.__cm.push(e.defaultPrevented)); });
  await drag(60, 30, { button: 'right' });
  await p.mouse.click(cx + 200, cy + 150, { button: 'right' }); await p.waitForTimeout(300);
  const cm = await p.evaluate(() => window.__cm);
  ok('right click: no browser menu', cm.length > 0 && cm.every(Boolean), JSON.stringify(cm));
  v0 = await vs(p); await p.mouse.move(cx - 150, cy - 100, { steps: 6 }); await p.waitForTimeout(300); v1 = await vs(p);
  ok('camera not stuck to the pointer after right click', v0.lon === v1.lon && v0.bearing === v1.bearing && v0.pitch === v1.pitch);
  v0 = v1; await drag(-90, 20); v1 = await vs(p);
  ok('left drag still pans afterwards', Math.abs(v1.lon - v0.lon) > 1e-4);
  await p.keyboard.press('Escape');
  await p.click('#reset'); await p.waitForTimeout(1500); v1 = await vs(p);
  ok('Reset returns to the opening view', Math.abs(v1.zoom - 10.95) < 0.01 && Math.abs(v1.pitch - 55) < 0.1 && Math.abs(v1.bearing + 20) < 0.1, JSON.stringify(v1));

  // map clicks
  await p.mouse.click(cx, cy + 60); await p.waitForTimeout(900); s = await st(p);
  ok('left click on the terrain selects a cell', !!s.cell && await p.evaluate(() => document.body.classList.contains('inspecting')), s.cell);
  await p.keyboard.press('Escape'); await p.waitForTimeout(300);
  await p.mouse.click(cx, cy + 60, { button: 'right' }); await p.waitForTimeout(600); s = await st(p);
  ok('right click selects nothing', s.cell === null && await p.evaluate(() => !document.body.classList.contains('inspecting')));
  await p.click('#reset'); await p.waitForTimeout(1300);

  // render loop
  const idle = async () => { await p.waitForTimeout(700); const a = (await st(p)).drawn; await p.waitForTimeout(2000); const z = await st(p); return { frames: z.drawn - a, running: z.running }; };
  let r = await idle(); ok('playing: frames are drawn', r.running && r.frames > 20, `${r.frames} frames / 2 s`);
  ok('no Pause and no Save 4K button', await p.evaluate(() => !document.querySelector('#play') && !document.querySelector('#snap')));
  await p.click('#ovl input[data-o="flow"]'); r = await idle(); ok('water overlay off: loop stopped', !r.running && r.frames === 0, `${r.frames} frames / 2 s`);
  await p.mouse.click(cx, cy + 60); await p.waitForTimeout(400); await p.evaluate(() => { window.__fly.a = null; });
  await p.keyboard.press('Escape'); await p.evaluate(() => { window.__fly.on = false; }); await p.mouse.click(cx, cy + 60); await p.waitForTimeout(400);
  r = await idle(); ok('water overlay off with a selected path: loop stopped', !r.running && r.frames === 0 && !!(await st(p)).cell, `${r.frames} frames / 2 s`);
  await p.keyboard.press('Escape'); await p.evaluate(() => { window.__fly.on = true; });
  await p.click('#ovl input[data-o="flow"]');
  await p.evaluate(() => { Object.defineProperty(document, 'hidden', { configurable: true, get: () => true }); document.dispatchEvent(new Event('visibilitychange')); });
  s = await st(p); ok('tab hidden: loop stopped', !s.running);
  await p.evaluate(() => { delete document.hidden; document.dispatchEvent(new Event('visibilitychange')); });
  s = await st(p); ok('tab visible: loop back', s.running);

  // header, icons, ground / buildings, water overlay in both views, follow from a cell
  const ids = () => p.evaluate(() => window.__deck.props.layers.filter(Boolean).map(l => l.id));
  ok('header names the platform, not only water', /risk and livability/i.test(await text(p, '#title')) && /heat/.test(await text(p, '#lede')) && /air quality/.test(await text(p, '#lede')), await text(p, '#title'));
  ok('every overlay row has an icon', await p.evaluate(() => [...document.querySelectorAll('#ovl label.chk')].every(l => l.querySelector('svg.ic'))));
  await p.click('#ovl input[data-s="pharmacy"]'); await p.waitForTimeout(500);
  const svc = await p.evaluate(() => { const l = window.__deck.props.layers.find(l => l && l.id === 'services'); return l && { type: l.constructor.layerName, n: l.props.data.length, kinds: [...new Set(l.props.data.map(d => d[2]))].sort() }; });
  ok('services are drawn as icons', !!svc && svc.type === 'IconLayer' && svc.kinds.join() === 'hospital,pharmacy', JSON.stringify(svc));
  await p.click('#ovl input[data-s="pharmacy"]');
  const hp = await p.evaluate(() => { const d = window.__deck, l = d.props.layers.find(l => l && l.id === 'services'), vp = d.getViewports()[0], r = d.getCanvas().getBoundingClientRect();
    for (const s of l.props.data) { const q = vp.project(l.props.getPosition(s)); const x = q[0] + r.left, y = q[1] + r.top;
      if (x > 420 && x < innerWidth - 120 && y > 120 && y < innerHeight - 160) return [x, y]; } return null; });
  if (hp) { await p.mouse.move(hp[0] + 1, hp[1] + 1); await p.waitForTimeout(500);
    ok('a service icon answers the pointer', /Hospital/.test(await text(p, '#tip')), await text(p, '#tip')); await shot(p, 'r_17_icons'); }
  else ok('a service icon answers the pointer', false, 'no hospital on screen');
  await p.locator('#map').hover({ position: { x: 5, y: 5 } });
  if (await p.evaluate(() => getComputedStyle(document.querySelector('#ground')).display !== 'none' && !!window.__bldReady)) {
    const g0 = await text(p, '#ground');
    if (!/photo/.test(g0)) { await p.click('#ground'); await p.waitForTimeout(400); }
    const withB = (await ids()).includes('buildings');
    await p.click('#ground'); await p.waitForTimeout(500);
    ok('Ground: elevation hides the 3D buildings', withB && /elevation/.test(await text(p, '#ground')) && !(await ids()).includes('buildings'), (await ids()).join(','));
    ok('the buildings row says why', await p.evaluate(() => document.querySelector('#ovl input[data-o="bld"]').closest('label').classList.contains('muted')));
    await shot(p, 'r_18_elevation_no_buildings');
    await p.click('#ground'); await p.waitForTimeout(500);
    ok('Ground: photo brings the buildings back', (await ids()).includes('buildings') && await p.evaluate(() => document.querySelector('#ovl input[data-o="bld"]').checked));
  }
  for (const view of ['terrain', 'hex']) {
    await p.click(`#view button[data-v="${view}"]`); await p.waitForTimeout(400);
    const water = l => l.some(i => /^(streams|hexflow)/.test(i));
    const on = water(await ids()); await p.click('#ovl input[data-o="flow"]'); await p.waitForTimeout(300);
    const off = water(await ids()); await p.click('#ovl input[data-o="flow"]'); await p.waitForTimeout(300);
    ok(`${view}: water flow is an overlay you can switch off and on`, on && !off && water(await ids()), (await ids()).join(','));
  }
  await p.click('#dim button[data-v="3d"]'); await p.waitForTimeout(900);
  const fol = await p.evaluate(() => { window.__fly.on = true; const d = window.__deck, vp = d.getViewports()[0]; const c = vp.unproject([vp.width / 2, vp.height / 2]);
    window.__drop(c[0], c[1]); return { flying: !!window.__fly.a, info: window.__dropInfo, btn: getComputedStyle(document.querySelector('#follow')).display }; });
  ok('H3 view: a click on a cell starts the follow flight and fills the path summary', fol.btn !== 'none' && (fol.info.miss || (fol.flying && fol.info.cells > 0)), JSON.stringify(fol));
  ok('path summary names what it counts', fol.info.miss || /cells the water crosses/.test(await text(p, '#ib')));
  await shot(p, 'r_19_follow_from_cell');
  await p.keyboard.press('Escape'); await p.click('#view button[data-v="terrain"]'); await p.click('#reset'); await p.waitForTimeout(1300);

  // legend filter + analytics
  await p.click('#view button[data-v="hex"]'); await p.waitForTimeout(600);
  const cats = await p.evaluate(() => [...document.querySelectorAll('#legend [data-rc]')].map(e => [e.dataset.rc, +e.querySelector('.num').textContent.replace(/,/g, '')]));
  const sum = cats.reduce((a, c) => a + c[1], 0), unk = (cats.find(c => c[0] === 'unknown') || [])[1];
  ok('legend classes sum to 4,116', sum === 4116, JSON.stringify(cats));
  ok('87 unknown cells kept', unk === 87, unk);
  ok('unknown drawn in the neutral grey', await p.evaluate(() => getComputedStyle(document.querySelector('#legend [data-rc="unknown"] i')).backgroundColor === 'rgb(58, 63, 70)'));
  s = await st(p); ok('85 % opacity: cells lie over the ground', s.under);
  await p.mouse.click(cx, cy + 60); await p.waitForTimeout(900); s = await st(p);
  ok('left click on the cell film selects a cell', !!s.cell, s.cell);
  await p.keyboard.press('Escape'); await p.waitForTimeout(300);
  await shot(p, 'r_02_hex_85');
  await p.click('#legend [data-rc="elevated"]'); s = await st(p);
  const nEl = cats.find(c => c[0] === 'elevated')[1];
  ok('legend click filters to one class', s.pass === nEl, `${s.pass} of ${s.cells}`);
  await p.click('#legend [data-rc="unknown"]'); s = await st(p);
  ok('second class adds to the filter', s.pass === nEl + 87, s.pass);
  ok('pill and Clear filter shown', await p.evaluate(() => !!document.querySelector('#legend .pill') && !!document.querySelector('#legend [data-clear]')));
  await p.click('#ana'); await p.waitForTimeout(700);
  ok('analytics drawer opens beside the map', await p.evaluate(() => { const d = document.querySelector('#drawer').getBoundingClientRect(), m = document.querySelector('#map').getBoundingClientRect(); return d.width > 300 && m.right <= d.left + 1; }));
  ok('summary follows the legend filter', (await text(p, '#asum')).startsWith(String(nEl + 87).replace(/\B(?=(\d{3})+$)/g, ',')), await text(p, '#asum'));
  await p.evaluate(() => { const e = document.querySelector('#rlo'); e.value = 70; e.dispatchEvent(new Event('input', { bubbles: true })); });
  s = await st(p);
  ok('range filter combines with the class filter', s.pass > 0 && s.pass < nEl + 87, s.pass);
  ok('cells without a score leave a range, never 0', await p.evaluate(() => window.__csv().trim().split('\n').slice(1).every(l => l.split(',')[4] !== '')));
  const csv = await p.evaluate(() => window.__csv());
  ok('CSV: header and one row per passing cell', csv.startsWith('h3_id,risk_class,pop_total,n_buildings,livability_score\n') && csv.trim().split('\n').length === s.pass + 1, csv.split('\n')[0]);
  const [dl2] = await Promise.all([p.waitForEvent('download', { timeout: 10000 }), p.click('#acsv')]);
  ok('CSV download', /\.csv$/.test(dl2.suggestedFilename()), dl2.suggestedFilename());
  await shot(p, 'r_03_filter_drawer');
  await p.click('#legend [data-clear]'); s = await st(p);
  ok('Clear filter restores all cells', s.pass === 4116 && await p.evaluate(() => !document.querySelector('#legend .pill')), s.pass);
  ok('all-cells summary: 4,116 / 87 unknown', (await text(p, '#asum')).startsWith('4,116') && /unknown 87/.test(await text(p, '#aclst')), await text(p, '#aclst'));

  // top 10, ties, search
  ok('top 10 lists ten cells', await p.evaluate(() => document.querySelectorAll('#atop .trow').length) === 10);
  await p.click('#inds .opt[data-k="rain_annual_mm"]'); await p.waitForTimeout(400);
  ok('tie indicator on rainfall', /^Tie/.test(await text(p, '#atie')), await text(p, '#atie'));
  ok('rainfall uses a blue ramp', await p.evaluate(() => /rgb\(22, 78, 129\)|#164e81/.test(document.querySelector('#legend .ramp').getAttribute('style'))));
  await p.click('#inds .opt[data-k="imperv_frac"]'); await p.waitForTimeout(300);
  ok('grey-rule indicator gets a colour ramp', await p.evaluate(() => !/#62615d/.test(document.querySelector('#legend .ramp').getAttribute('style'))));
  await p.click('#inds .opt[data-k="pop_share_within_15min"]'); await p.waitForTimeout(300);
  ok('no-value note names the missing_reason', /missing_reason such as no_population.*never treated as 0/.test(await text(p, '#legend')), (await text(p, '#legend')).slice(-120));
  await p.click('#inds .opt[data-k="bluespot_max_m"]'); await p.waitForTimeout(300);
  ok('flood disclaimer in the legend', /pluvial screening proxy \(not hydrodynamic\)/.test(await text(p, '#legend')));
  const firstId = await text(p, '#atop .trow .hid');
  await p.click('#atop .trow'); await p.waitForTimeout(1800); s = await st(p);
  ok('top-10 row selects the cell and opens the inspector', s.cell === firstId && await p.evaluate(() => document.body.classList.contains('inspecting')), s.cell);
  ok('camera flew to the cell', s.zoom > 13, s.zoom.toFixed(2));
  ok('flood disclaimer in the inspector', /pluvial screening proxy \(not hydrodynamic\)/.test(await text(p, '#ib')));
  ok('inspector and drawer do not overlap', await p.evaluate(() => { const i = document.querySelector('#insp').getBoundingClientRect(), d = document.querySelector('#drawer').getBoundingClientRect(); return i.right <= d.left; }));
  await shot(p, 'r_04_top10_cell');
  const someId = await p.evaluate(() => window.__csv().split('\n')[2000].split(',')[0]);
  await p.fill('#asearch', someId.slice(0, 11)); await p.waitForTimeout(300);
  const hits = await p.evaluate(() => document.querySelectorAll('#ahits .trow').length);
  ok('search lists matches by prefix', hits >= 1, hits);
  v0 = await st(p); await p.focus('#asearch'); await p.keyboard.type('2'); await p.waitForTimeout(200);
  ok('keys are ignored while typing', (await st(p)).dim === v0.dim);
  await p.fill('#asearch', someId); await p.keyboard.press('Enter'); await p.waitForTimeout(1600); s = await st(p);
  ok('search Enter jumps to the cell', s.cell === someId && s.pass === 4116, s.cell);

  // shortcuts
  await p.locator('#map').hover(); await p.evaluate(() => document.activeElement && document.activeElement.blur());
  await p.keyboard.press('2'); await p.waitForTimeout(900); ok('key 2 → 2D', (await st(p)).dim === '2d');
  await p.keyboard.press('3'); await p.waitForTimeout(900); ok('key 3 → 3D', (await st(p)).dim === '3d');
  const vSp = (await st(p)).view; await p.keyboard.press('Space'); await p.waitForTimeout(200);
  ok('Space does nothing (no pause any more)', (await st(p)).running && (await st(p)).view === vSp);
  await p.keyboard.press('r'); await p.waitForTimeout(1300); s = await st(p);
  ok('key R resets the camera', Math.abs(s.zoom - 10.95) < 0.01, s.zoom);
  await p.keyboard.press('Escape'); await p.waitForTimeout(300); s = await st(p);
  ok('Esc closes the inspector and clears the selection', s.cell === null && await p.evaluate(() => !document.body.classList.contains('inspecting')));

  // opacity slider
  for (const [v, name] of [[30, 'r_05_hex_30'], [100, 'r_06_hex_100']]) {
    await p.evaluate(v => { const e = document.querySelector('#hexop'); e.value = v; e.dispatchEvent(new Event('input', { bubbles: true })); }, v);
    await p.waitForTimeout(900); await shot(p, name);
  }
  ok('100 % opacity: plain cells, no ground under them', !(await st(p)).under);
  await p.evaluate(() => { const e = document.querySelector('#hexop'); e.value = 85; e.dispatchEvent(new Event('input', { bubbles: true })); });

  // hash
  await p.waitForTimeout(600);
  const h = await p.evaluate(() => location.hash);
  ok('state written to the hash', /view=hex/.test(h) && /ind=bluespot_max_m/.test(h) && /dim=3d/.test(h), h);

  // served build only: the photo sharpens after a zoom even with the loop stopped
  if (await p.evaluate(() => !!window.__lod())) {
    const sharp = async name => {
      await p.mouse.move(cx, cy); for (let i = 0; i < 14; i++) { await p.mouse.wheel(0, -300); await p.waitForTimeout(90); }
      await p.waitForTimeout(3500);
      const l = await p.evaluate(() => window.__lod()); ok(name, l[l.length - 1] > 0, l.join('/'));
    };
    await p.click('#ovl input[data-o="flow"]');                    // water overlay off: the loop stops, the photo still sharpens
    await sharp('served: full-size photo chunks under the cell film, loop stopped'); await shot(p, 'r_15_film_zoom');
    await p.click('#reset'); await p.waitForTimeout(1300);
    await p.click('#view button[data-v="terrain"]'); await p.waitForTimeout(400);
    await sharp('served: full-size photo chunks on the terrain, loop stopped'); await shot(p, 'r_16_terrain_zoom');
    await p.click('#reset'); await p.waitForTimeout(1300); await p.click('#view button[data-v="hex"]'); await p.click('#ovl input[data-o="flow"]');
  }

  // resize down to a phone and back
  await p.setViewportSize({ width: 375, height: 800 }); await p.waitForTimeout(900); s = await st(p);
  const fits = () => p.evaluate(() => ['#tools', '#legend'].every(q => { const r = document.querySelector(q).getBoundingClientRect(); return r.left >= 0 && r.right <= window.innerWidth + 1; }) &&
    Math.abs(window.__deck.getCanvas().clientWidth - document.querySelector('#map').clientWidth) < 2);
  ok('resize to 375 px: phone layout, everything fits', s.narrow && await fits());
  await shot(p, 'r_07_resized_375');
  await p.setViewportSize({ width: 1440, height: 900 }); await p.waitForTimeout(900); s = await st(p);
  ok('resize back to 1440 px: desktop layout', !s.narrow && await fits() && await p.evaluate(() => document.querySelector('#rail').getBoundingClientRect().width > 300));
  await shot(p, 'r_08_back_1440');
  ok('desktop run: no console errors', p.errs.length === 0, p.errs.slice(0, 3).join(' | '));
  await p.context().close();

  // ---------------------------------------------------------------- shared link
  p = await open(`#view=hex&ind=flood_domain_score&dim=2d&cell=${someId}`);
  s = await st(p);
  ok('hash restores indicator, 2D and cell', s.view === 'hex' && s.ind === 'flood_domain_score' && s.dim === '2d' && s.cell === someId && Math.abs(s.pitch) < 0.01, JSON.stringify(s));
  ok('shared link: no console errors', p.errs.length === 0, p.errs.slice(0, 3).join(' | '));
  await shot(p, 'r_09_hash_restore');
  await p.context().close();
  p = await open(`#view=hex&ind=lst_mean_c&cell=${someId}`, { width: 375, height: 812, dpr: 2 });
  s = await st(p); ok('shared link on a phone: restored, no console errors', s.narrow && s.cell === someId && s.ind === 'lst_mean_c' && p.errs.length === 0, p.errs.slice(0, 2).join(' | '));
  await p.context().close();
  p = await open('#ind=nonsense&dim=7d&cell=zzz');
  s = await st(p); ok('invalid hash values are ignored', s.ind === 'risk_class' && s.dim === '3d' && s.cell === null && p.errs.length === 0);
  await p.context().close();

  // ---------------------------------------------------------------- failures
  p = await open('#failbld', { expectWarn: true });
  ok('buildings failure: badge, not a count', (await text(p, '#bldst')) === 'failed to load' && /^0 rendered/.test(await text(p, '#bldnote')), await text(p, '#bldnote'));
  ok('buildings failure: rest of the page works, no console errors', !(await st(p)).gldead && p.errs.length === 0, p.errs.join(' | '));
  await p.context().close();

  p = await open('', { expectWarn: true, init: () => { const g = HTMLCanvasElement.prototype.getContext; HTMLCanvasElement.prototype.getContext = function (t, ...a) { return /webgl/.test(t) ? null : g.call(this, t, ...a); }; } });
  ok('no WebGL: fallback overlay', await p.evaluate(() => document.querySelector('#glerr').classList.contains('show')) && (await st(p)).gldead);
  await p.click('#view button[data-v="hex"]'); await p.click('#ana'); await p.click('#dim button[data-v="2d"]'); await p.keyboard.press('r');
  await p.waitForTimeout(400);
  ok('no WebGL: controls still work', (await st(p)).view === 'hex' && (await st(p)).dim === '2d' && (await text(p, '#asum')).startsWith('4,116') && /sum|cells/.test(await text(p, '#legend')));
  ok('no WebGL: no console errors', p.errs.length === 0, p.errs.slice(0, 3).join(' | '));
  await shot(p, 'r_10_no_webgl');
  await p.context().close();

  p = await open('', { expectWarn: true });
  await p.evaluate(() => { const gl = window.__deck.getCanvas().getContext('webgl2'); gl.getExtension('WEBGL_lose_context').loseContext(); });
  await p.waitForTimeout(1200);
  ok('context lost: overlay shown, loop stopped', await p.evaluate(() => document.querySelector('#glerr').classList.contains('show')) && !(await st(p)).running);
  await p.click('#view button[data-v="hex"]'); await p.waitForTimeout(300);
  await p.keyboard.press('r'); await p.keyboard.press('2'); await p.setViewportSize({ width: 900, height: 700 }); await p.waitForTimeout(600);
  ok('context lost: page alive, keys and buttons harmless, no console errors', (await st(p)).view === 'hex' && (await st(p)).dim === '2d' && p.errs.length === 0, p.errs.slice(0, 3).join(' | '));
  await p.context().close();

  // ---------------------------------------------------------------- phone
  p = await open('', { width: 375, height: 812, dpr: 2 });
  s = await st(p);
  ok('phone load: narrow layout, no console errors', s.narrow && p.errs.length === 0, p.errs.slice(0, 3).join(' | '));
  ok('phone: tool bar inside the screen', await p.evaluate(() => { const r = document.querySelector('#tools').getBoundingClientRect(); return r.left >= 0 && r.right <= window.innerWidth; }));
  await shot(p, 'r_11_phone');
  await p.click('#view button[data-v="hex"]', { force: true }).catch(() => p.evaluate(() => document.querySelector('#view button[data-v="hex"]').click()));
  await p.waitForTimeout(500);
  await p.click('#legend [data-rc="low"]'); s = await st(p);
  ok('phone: legend filter works, Clear filter visible', s.pass === 475 && await p.evaluate(() => { const e = document.querySelector('#legend [data-clear]'); return !!e && e.getBoundingClientRect().height > 0; }), s.pass);
  await p.click('#ana'); await p.waitForTimeout(500);
  ok('phone: analytics opens as a sheet', await p.evaluate(() => { const d = document.querySelector('#drawer').getBoundingClientRect(); return d.width >= 370 && d.bottom >= window.innerHeight - 1 && d.top > 100; }));
  await shot(p, 'r_12_phone_analytics');
  await p.click('#atop .trow'); await p.waitForTimeout(1500);
  ok('phone: one sheet at a time', await p.evaluate(() => document.body.classList.contains('inspecting') && !document.body.classList.contains('analytics')));
  await shot(p, 'r_13_phone_cell');
  ok('phone run: no console errors', p.errs.length === 0, p.errs.slice(0, 3).join(' | '));
  await p.context().close();

  await b.close();
  console.log(failed ? `\n${failed} check(s) FAILED` : '\nall checks passed');
  process.exit(failed ? 1 : 0);
})().catch(e => { console.error(e); process.exit(2); });

// Dev-only: screenshot the preview with Playwright and report console errors, network requests and frame rate.
// usage: node tools/preview/shot.js <preview.html> <out.png> <width> <height> [dpr] [mobile] [clicks]
// clicks: '|' separated; a CSS selector clicks that element, '@x:y' clicks (or taps, if mobile) the map at x,y,
// 'js:<code>' runs code in the page (e.g. js:__view({zoom:13}))
const { chromium } = require('playwright');
(async () => {
  const [,, file, out, w, h, dpr = '1', mobile = '0', clicks = ''] = process.argv;
  const isMobile = mobile === '1';
  const b = await chromium.launch({ args: ['--use-gl=angle', '--use-angle=metal', '--ignore-gpu-blocklist'] });
  const ctx = await b.newContext({ viewport: { width: +w, height: +h }, deviceScaleFactor: +dpr, isMobile, hasTouch: isMobile });
  const p = await ctx.newPage();
  const errs = [], net = [];
  p.on('console', m => { if (m.type() === 'error') errs.push(m.text().slice(0, 300)); });
  p.on('pageerror', e => errs.push(String(e).slice(0, 300)));
  p.on('request', r => { if (!r.url().startsWith('file:') && !r.url().startsWith('data:')) net.push(r.url()); });
  await p.goto(/^https?:/.test(file) ? file : 'file://' + file);
  await p.waitForTimeout(6000);
  await p.waitForFunction(() => window.__bldReady !== undefined, null, { timeout: 30000 }).catch(() => {});
  for (const c of clicks.split('|').filter(Boolean)) {
    if (c.startsWith('js:')) { await p.evaluate(c.slice(3)); }
    else if (c.startsWith('@')) {
      const [x, y] = c.slice(1).split(':').map(Number);
      if (isMobile) await p.touchscreen.tap(x, y); else await p.mouse.click(x, y);
    } else await p.click(c);
    await p.waitForTimeout(2500);
  }
  const drop = await p.evaluate(() => window.__dropInfo || null);
  const fps = await p.evaluate(() => new Promise(res => {
    let n = 0; const t0 = performance.now();
    const f = () => { n++; if (performance.now() - t0 < 2000) requestAnimationFrame(f); else res(Math.round(n / 2)); };
    requestAnimationFrame(f);
  }));
  await p.screenshot({ path: out });
  console.log(JSON.stringify({ out, fps, drop, errors: errs.slice(0, 5), network_requests: net.length, net: net.slice(0, 5) }));
  await b.close();
})();

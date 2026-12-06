// Dev-only: frame-time benchmark of the preview. Three phases at 4K (1920x1080 @2x), capped at 60 fps like a browser:
//   still  - default view, water animating
//   orbit  - close city view, bearing swept by script (many buildings on screen)
//   fly    - follow-the-water flight from a fixed click (same path every run)
// usage: node tools/preview/bench.js <preview.html> [width] [height] [dpr]
const { chromium } = require('playwright');
(async () => {
  const [,, file, w = '1920', h = '1080', dpr = '2'] = process.argv;
  // BENCH_UNCAPPED=1 lifts the 60 fps cap; frame pacing then gets irregular, so read fps, not the percentiles
  const b = await chromium.launch({ args: ['--use-gl=angle', '--use-angle=metal', '--ignore-gpu-blocklist',
    ...(process.env.BENCH_UNCAPPED ? ['--disable-gpu-vsync', '--disable-frame-rate-limit'] : [])] });
  const ctx = await b.newContext({ viewport: { width: +w, height: +h }, deviceScaleFactor: +dpr });
  const p = await ctx.newPage();
  p.setDefaultTimeout(90000);
  const errs = [];
  p.on('console', m => { if (m.type() === 'error') errs.push(m.text().slice(0, 200)); });
  p.on('pageerror', e => errs.push(String(e).slice(0, 200)));
  const t0 = Date.now();
  await p.goto(/^https?:/.test(file) ? file : 'file://' + file);
  await p.waitForFunction(() => window.__bldReady !== undefined, null, { timeout: 60000 });
  const loadMs = Date.now() - t0;
  await p.waitForTimeout(3000);
  // Frame times over `ms`: every animation frame forces a deck render and waits for the GPU (gl.finish), so a frame
  // cannot return before its picture is done. Without that, uncapped animation frames come in misleading bursts.
  // `orbit` sweeps the bearing of a close city view.
  const measure = (ms, orbit) => p.evaluate(([ms, orbit]) => new Promise(res => {
    const st = [], t0 = performance.now();
    __deck.setProps({ onAfterRender: ({ gl }) => gl.finish() });
    const loop = now => {
      if (orbit) __view({ longitude: 5.112, latitude: 52.082, zoom: 14.2, pitch: 60, bearing: -25 + (now - t0) / ms * 120 });
      __deck.redraw(true);
      st.push(performance.now());                // one stamp per animation frame, after its render finished
      if (now - t0 < ms) return requestAnimationFrame(loop);
      __deck.setProps({ onAfterRender: () => {} });
      const dt = st.slice(1).map((t, i) => t - st[i]).sort((a, b) => a - b);
      const sum = dt.reduce((a, b) => a + b, 0), q = x => dt[Math.min(dt.length - 1, Math.floor(dt.length * x))];
      res({ frames: dt.length, fps: +(1000 * dt.length / sum).toFixed(1), ms_median: +q(0.5).toFixed(1),
            ms_p95: +q(0.95).toFixed(1), ms_p99: +q(0.99).toFixed(1), ms_max: +dt[dt.length - 1].toFixed(1) });
    };
    requestAnimationFrame(loop);
  }), [ms, orbit]);
  const out = { file: file.split('/').pop(), load_ms: loadMs };
  out.still = await measure(5000);
  await p.evaluate(() => { __fly.on = false; });
  out.orbit = await measure(8000, true);
  await p.evaluate(() => { __fly.on = true; __drop(5.285, 52.085); });
  out.fly = await measure(20000);
  out.errors = errs.slice(0, 3);
  console.log(JSON.stringify(out, null, 1));
  await b.close();
})();

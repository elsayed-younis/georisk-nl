// Do the building meshes sit where their lon/lat says? Top view (no parallax): the centre of each of the largest buildings of
// every loaded square is projected as a lon/lat and the building layer is picked at that pixel. A hit = the mesh is there.
const { chromium } = require('playwright');
(async () => {
  const [,, url] = process.argv;
  const b = await chromium.launch({ args: ['--use-gl=angle', '--use-angle=metal', '--ignore-gpu-blocklist'] });
  const p = await (await b.newContext({ viewport: { width: 1440, height: 900 }, deviceScaleFactor: 1 })).newPage();
  p.setDefaultTimeout(120000);
  await p.goto(url); await p.waitForFunction(() => window.__st && window.__deck); await p.waitForTimeout(2500);
  const out = {};
  for (const [name, lon, lat] of [['centre (Woerden)', 4.88, 52.09], ['north (Den Helder)', 4.76, 52.955], ['south (Dordrecht)', 4.67, 51.81], ['west (Den Haag)', 4.31, 52.07], ['east (Lelystad)', 5.47, 52.51], ['south-west (Goeree)', 4.12, 51.82]]) {
    await p.evaluate(([lon, lat]) => { __fly.on = false; __view({ longitude: lon, latitude: lat, zoom: 15.2, pitch: 0, bearing: 0 }); }, [lon, lat]);
    for (let i = 0; i < 40; i++) { await p.waitForTimeout(500); const c = await p.evaluate(() => __chunks()); if (c && !c.busy && c.b > 0 && i > 6) break; }
    await p.waitForTimeout(1500);
    out[name] = await p.evaluate(() => {
      const d = __deck, vp = d.getViewports()[0]; let n = 0, hit = 0, near = 0;
      for (const [f, pts] of window.__bldCentres()) for (const [lo, la] of pts) {
        const [x, y] = vp.project([lo, la, 0]);
        if (x < 470 || x > vp.width - 20 || y < 70 || y > vp.height - 20) continue;
        n++; const pk = d.pickObject({ x, y, radius: 0, layerIds: ["bld-" + f] }); if (!pk && d.pickObject({ x, y, radius: 4, layerIds: ["bld-" + f] })) near++;
        if (pk) hit++; 
      }
      return `${hit}/${n} on the building, ${near} more within 4 px (8 m), ${n - hit - near} further`;
    });
  }
  console.log(JSON.stringify(out, null, 1)); await b.close();
})();

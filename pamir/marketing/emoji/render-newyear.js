// Кадры новогодних эмодзи: node render-newyear.js <папка для кадров> [html] — по 60 PNG (2 с, 30 к/с) на каждый, с прозрачностью.
// Потом webm для @Stickers (100×100, VP9 с альфой, до 64 КБ):
//   ffmpeg -framerate 30 -i <кадры>/<имя>/f%03d.png -c:v libvpx-vp9 -pix_fmt yuva420p -b:v 0 -crf 34 -an mognu-ny-<имя>.webm  (если больше 64 КБ — поднять crf, у flake 40)
const { chromium } = require('playwright'); const fs = require('fs'); const path = require('path');
(async () => {
  const out = process.argv[2] || 'fi-ny';
  const b = await chromium.launch(); const p = await b.newPage({ viewport: { width: 100, height: 100 } });
  p.on('pageerror', e => console.log('ERR', e.message));
  await p.goto('file://' + path.join(__dirname, process.argv[3] || 'newyear.html')); await p.evaluate(() => document.fonts.ready); await p.waitForTimeout(300);
  const names = await p.evaluate(() => NAMES);
  for (const n of names) {
    const dir = path.join(out, n); fs.mkdirSync(dir, { recursive: true });
    for (let i = 0; i < 60; i++) {
      await p.evaluate(([n, t]) => render(n, t), [n, i / 30]);
      await p.screenshot({ path: `${dir}/f${String(i).padStart(3, '0')}.png`, omitBackground: true });
    }
  }
  console.log(names.join(' ')); await b.close();
})();

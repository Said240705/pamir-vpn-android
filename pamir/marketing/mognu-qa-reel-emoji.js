// Кадры анимированных Могну и значков для рилса mognu-qa-reel.html (кладёт в <папка>/<имя>/fNN.png, 420×420, 60 кадров, с прозрачностью).
// Запуск из pamir/marketing/emoji: node ../mognu-qa-reel-emoji.js <папка рядом с mognu-qa-reel.html>/em faces.html:wow faces.html:cool faces.html:laugh faces.html:wink faces.html:support faces.html:think icons.html:check icons.html:card icons.html:home icons.html:lock icons.html:clock icons.html:chat icons.html:eyes icons.html:crown icons.html:shield icons.html:rocket newyear.html:sugrob newyear.html:cup
// Кадры ролика: node cap1920.js mognu-qa-reel.html <папка> 30 (window.render(t), 1080×1920).
const { chromium } = require('playwright'); const fs = require('fs'); const path = require('path');
const [out, ...jobs] = process.argv.slice(2);
(async () => { const b = await chromium.launch(); const p = await b.newPage({ viewport: { width: 420, height: 420 } });
  p.on('pageerror', e => console.log('ERR', e.message));
  for (const job of jobs) { const [file, n] = job.split(':');
    await p.goto('file://' + path.join(process.cwd(), file)); await p.evaluate(() => document.fonts.ready);
    await p.evaluate(() => { const s = document.getElementById('s'); s.setAttribute('width', 420); s.setAttribute('height', 420); document.body.style.width = document.body.style.height = '420px'; document.documentElement.style.width = document.documentElement.style.height = '420px'; });
    const dir = path.join(out, n); fs.mkdirSync(dir, { recursive: true });
    for (let i = 0; i < 60; i++) { await p.evaluate(([n, t]) => render(n, t), [n, i / 30]);
      await p.screenshot({ path: `${dir}/f${String(i).padStart(2, '0')}.png`, omitBackground: true, clip: { x: 0, y: 0, width: 420, height: 420 } }); }
  } console.log('ok', jobs.length); await b.close(); })();

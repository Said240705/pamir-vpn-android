// Общие эффекты для рилсов (window.render(t), 1080×1920): субтитры по словам под озвучку, удары камеры
// (тряска, зум, вспышка, разъезд цветов), зерно плёнки, анимированные значки Могну.
// Значки: кадры em/<имя>/f00…f59.png рядом со страницей — делает mognu-qa-reel-emoji.js (см. шапку ролика).
(function () {
  var FX = {};
  FX.cl = function (x, a, b) { return Math.max(a, Math.min(b, x)); };
  FX.k = function (t, a, d) { return FX.cl((t - a) / (d || .35), 0, 1); };
  FX.ease = function (x) { x = FX.cl(x, 0, 1); return 1 - Math.pow(1 - x, 3); };
  FX.inout = function (x) { x = FX.cl(x, 0, 1); return x < .5 ? 4 * x * x * x : 1 - Math.pow(-2 * x + 2, 3) / 2; };
  FX.back = function (x) { x = FX.cl(x, 0, 1); var c1 = 1.7, c3 = c1 + 1; return 1 + c3 * Math.pow(x - 1, 3) + c1 * Math.pow(x - 1, 2); };
  FX.pop = function (t, a, d) { return FX.back(FX.k(t, a, d || .4)); };
  FX.rnd = function (i) { var x = Math.sin(i * 91.7 + 13.1) * 43758.5453; return x - Math.floor(x); };
  // «удар» — затухающий импульс от момента a
  FX.hit = function (t, a, d) { return t < a ? 0 : Math.exp(-(t - a) / (d || .12)); };
  FX.hits = function (t, list, d) { var s = 0; for (var i = 0; i < list.length; i++) s += FX.hit(t, list[i][0], d) * (list[i][1] || 1); return s; };
  // кадр анимированного значка
  FX.em = function (name, t, size, x, y, extra) {
    var f = Math.floor(t * 30) % 60;
    return '<img src="em/' + name + '/f' + (f < 10 ? '0' : '') + f + '.png" style="position:absolute;left:' + x + 'px;top:' + y + 'px;width:' + size +
      'px;height:' + size + 'px;transform:translate(-50%,-50%) ' + (extra || '') + '">';
  };
  FX.preload = function (names) {
    var h = '<div style="position:absolute;left:0;top:0;width:1px;height:1px;overflow:hidden;opacity:.01">';
    names.forEach(function (n) { for (var f = 0; f < 60; f++) h += '<img src="em/' + n + '/f' + (f < 10 ? '0' : '') + f + '.png" style="width:40px">'; });
    return h + '</div>';
  };

  // Субтитры: фразы [начало, конец, «слова через пробел»] (время из пауз озвучки) → слова со временем.
  // Время слова делится по длине (у «43» в субтитре длина произнесённого — «43|16»). Показываем по 2–3 слова,
  // текущее слово подсвечено и подпрыгивает.
  FX.words = function (phrases, offset) {
    var out = [];
    phrases.forEach(function (ph) {
      var parts = ph[2].split(" "), w = parts.map(function (p) { var m = p.split("|"); return { s: m[0], n: m[1] ? +m[1] : m[0].replace(/[^\wа-яё]/gi, "").length + 2 }; });
      var tot = w.reduce(function (a, x) { return a + x.n; }, 0), at = ph[0] + offset, len = ph[1] - ph[0];
      w.forEach(function (x, i) { var d = len * x.n / tot; out.push({ s: x.s, a: at, b: at + d, brk: i === 0 }); at += d; });
    });
    // группы по 3 слова в пределах фразы
    var g = -1, inG = 0;
    out.forEach(function (x) { if (x.brk || inG >= 3) { g++; inG = 0; } x.g = g; inG++; });
    return out;
  };
  FX.captions = function (t, words, st) {
    st = st || {};
    var cur = null;
    for (var i = 0; i < words.length; i++) if (t >= words[i].a - .04) cur = words[i];
    if (!cur) return "";
    var grp = words.filter(function (x) { return x.g === cur.g; }), last = grp[grp.length - 1];
    var next = words.filter(function (x) { return x.g === cur.g + 1; })[0];
    var end = next ? next.a : last.b + .5;
    if (t > end) return "";
    var gin = FX.ease(FX.k(t, grp[0].a - .04, .12));
    var h = grp.map(function (x) {
      var on = t >= x.a - .04, act = on && (t < x.b || x === last);
      var sc = act ? 1 + .14 * (1 - FX.ease(FX.k(t, x.a - .04, .18))) : 1;
      return '<span style="display:inline-block;margin:0 .26em;opacity:' + (on ? 1 : .35) + ';transform:scale(' + sc.toFixed(3) + ');color:' +
        (act ? (st.hi || "#C8FF2E") : (st.fg || "#fff")) + '">' + x.s + '</span>';
    }).join("");
    return '<div style="position:absolute;left:50px;right:50px;top:' + (st.y || 1500) + 'px;text-align:center;font:900 ' + (st.size || 74) + 'px/1.15 Unbounded,sans-serif;letter-spacing:-.03em;' +
      'text-transform:' + (st.upper ? 'uppercase' : 'none') + ';opacity:' + gin + ';transform:translateY(' + (1 - gin) * 30 + 'px);-webkit-text-stroke:' + (st.stroke || '10px #0A0618') +
      ';paint-order:stroke fill;text-shadow:' + (st.shadow || '0 8px 0 rgba(0,0,0,.35)') + '">' + h + '</div>';
  };

  // Зерно плёнки: маленький холст с шумом, растянутый на весь кадр
  FX.grainCanvas = null;
  FX.grain = function (t, alpha) {
    var c = FX.grainCanvas;
    if (!c) {
      c = FX.grainCanvas = document.createElement("canvas"); c.width = 360; c.height = 640;
      c.style.cssText = "position:absolute;inset:0;width:1080px;height:1920px;pointer-events:none;mix-blend-mode:overlay;z-index:90";
      document.body.appendChild(c);
    }
    var x = c.getContext("2d"), img = x.createImageData(360, 640), d = img.data, seed = Math.floor(t * 30) * 7919 + 1;
    for (var i = 0; i < d.length; i += 4) { seed = (seed * 16807) % 2147483647; var v = seed & 255; d[i] = d[i + 1] = d[i + 2] = v; d[i + 3] = 255; }
    x.putImageData(img, 0, 0);
    c.style.opacity = alpha == null ? .14 : alpha;
  };
  window.FX = FX;
})();

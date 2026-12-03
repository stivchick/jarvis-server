// Сфера Jarvis: те же формы и цвета, что Emblem.java (DESIGN.md, «Сфера»). Canvas без библиотек и картинок.
// Состояние берётся из атрибута: у сфер главной и пустого чата — body[data-orb], у разговора — #voice[data-voice].
// Рисуется, только пока сфера видна и окно не свёрнуто; без анимации (prefers-reduced-motion) — один кадр на смену.
const JarvisOrb = (() => {
  // [основной, второй] цвет и скорость движения для каждого состояния.
  const LOOKS = {
    idle: ['#348BFF', '#42D9EF', 0.22],
    listening: ['#42D9EF', '#3EE6C8', 0.8],
    thinking: ['#5B7CFF', '#9B7BFF', 1.5],
    speaking: ['#4EA8FF', '#42D9EF', 1.0],
    executing: ['#2FD3B5', '#43D9A3', 1.1],
    confirm: ['#F4BE70', '#FFD9A0', 0.45],
    offline: ['#687B92', '#4A5B70', 0],
    error: ['#F27785', '#FF9AA5', 0.6],
  };
  // Состояния экрана разговора (voice.js) -> вид сферы.
  const VOICE = { wait: 'idle', listening: 'listening', thinking: 'thinking', speaking: 'speaking', confirm: 'confirm', off: 'offline', error: 'error' };
  const still = matchMedia('(prefers-reduced-motion: reduce)');
  const hex = (h) => [1, 3, 5].map((i) => parseInt(h.slice(i, i + 2), 16));
  const rgba = (c, a) => `rgba(${c[0] | 0},${c[1] | 0},${c[2] | 0},${a})`;
  const mix = (a, b, t) => a.map((v, i) => v + (b[i] - v) * t);

  function create(canvas, { stateOf, levelOf, idleFps = 24 }) {
    const ctx = canvas.getContext('2d');
    const look = { a: hex(LOOKS.idle[0]), b: hex(LOOKS.idle[1]), speed: LOOKS.idle[2] };
    let name = 'idle';
    let phase = Math.random() * 10; // время сферы: копится со скоростью состояния
    let level = 0;
    let visible = false;
    let frame = 0;
    let last = 0;

    function size() {
      const ratio = Math.min(2, window.devicePixelRatio || 1);
      const w = Math.round(canvas.clientWidth * ratio);
      const h = Math.round(canvas.clientHeight * ratio);
      if (w && (canvas.width !== w || canvas.height !== h)) { canvas.width = w; canvas.height = h; }
      return [w, h];
    }

    function draw(dt) {
      const [w, h] = size();
      if (!w || !h) return;
      const target = LOOKS[name] || LOOKS.idle;
      const ease = dt ? Math.min(1, dt / 220) : 1; // смена цвета ~0,2 с
      look.a = mix(look.a, hex(target[0]), ease);
      look.b = mix(look.b, hex(target[1]), ease);
      look.speed += (target[2] - look.speed) * ease;
      phase += (dt / 1000) * look.speed;
      const wanted = name === 'listening' ? Math.min(1, levelOf?.() || 0) : 0;
      level += (wanted - level) * Math.min(1, dt / 90 || 1);
      const t = phase;
      const dim = name === 'offline' ? 0.45 : 1;
      const breathe = 1 + 0.018 * Math.sin(t * 2.4);
      const cx = w / 2;
      const cy = h / 2;
      const R = Math.min(w, h) * 0.3 * breathe * (1 + 0.07 * level);
      ctx.clearRect(0, 0, w, h);

      // Свечение вокруг.
      let g = ctx.createRadialGradient(cx, cy, R * 0.5, cx, cy, R * 1.65);
      g.addColorStop(0, rgba(look.a, (0.42 + 0.25 * level) * dim));
      g.addColorStop(0.55, rgba(look.b, 0.1 * dim));
      g.addColorStop(1, rgba(look.b, 0));
      ctx.fillStyle = g;
      ctx.fillRect(0, 0, w, h);

      // Орбиты позади сферы.
      orbits(cx, cy, R, t, dim, true);

      // Ядро: тёмная глубина и свет сверху слева.
      g = ctx.createRadialGradient(cx - R * 0.35, cy - R * 0.4, R * 0.05, cx, cy, R);
      g.addColorStop(0, rgba(mix(look.b, [255, 255, 255], 0.55), 1));
      g.addColorStop(0.35, rgba(look.a, 1));
      g.addColorStop(0.78, rgba(mix(look.a, [8, 22, 52], 0.72), 1));
      g.addColorStop(1, rgba([6, 14, 34], 1));
      ctx.beginPath();
      ctx.arc(cx, cy, R, 0, Math.PI * 2);
      ctx.fillStyle = g;
      ctx.fill();

      // Световые потоки внутри: волнистые петли, сложение света.
      ctx.save();
      ctx.beginPath();
      ctx.arc(cx, cy, R * 0.985, 0, Math.PI * 2);
      ctx.clip();
      ctx.globalCompositeOperation = 'lighter';
      for (let k = 0; k < 3; k++) {
        const turn = t * (0.5 + 0.22 * k) + k * 2.1;
        const amp = R * (0.06 + 0.03 * k + 0.12 * level);
        ctx.beginPath();
        for (let i = 0; i <= 48; i++) {
          const a = (i / 48) * Math.PI * 2;
          const r = R * (0.42 + 0.14 * k) + amp * Math.sin(a * (2 + k) + turn * 1.7);
          const x = cx + Math.cos(a + turn) * r;
          const y = cy + Math.sin(a + turn) * r * (0.62 + 0.1 * k);
          if (i) ctx.lineTo(x, y); else ctx.moveTo(x, y);
        }
        const c = k === 1 ? look.a : look.b;
        ctx.lineWidth = R * 0.11;
        ctx.strokeStyle = rgba(c, 0.07 * dim);
        ctx.stroke();
        ctx.lineWidth = R * 0.022;
        ctx.strokeStyle = rgba(mix(c, [255, 255, 255], 0.35), 0.34 * dim);
        ctx.stroke();
      }
      ctx.restore();

      // Блик и ободок.
      g = ctx.createRadialGradient(cx - R * 0.42, cy - R * 0.5, 0, cx - R * 0.42, cy - R * 0.5, R * 0.55);
      g.addColorStop(0, 'rgba(255,255,255,0.32)');
      g.addColorStop(1, 'rgba(255,255,255,0)');
      ctx.fillStyle = g;
      ctx.beginPath();
      ctx.arc(cx, cy, R, 0, Math.PI * 2);
      ctx.fill();
      ctx.lineWidth = Math.max(1, R * 0.018);
      ctx.strokeStyle = rgba(mix(look.b, [255, 255, 255], 0.3), 0.55 * dim);
      ctx.stroke();

      orbits(cx, cy, R, t, dim, false);
    }

    // Две наклонные орбиты; back — задняя половина (за сферой), иначе передняя с бегущей точкой.
    function orbits(cx, cy, R, t, dim, back) {
      for (let k = 0; k < 2; k++) {
        const tilt = (k ? -0.5 : 0.38) + Math.sin(t * 0.3 + k) * 0.06;
        const rx = R * (1.28 + 0.1 * k);
        const ry = R * (0.36 + 0.06 * k);
        ctx.save();
        ctx.translate(cx, cy);
        ctx.rotate(tilt);
        ctx.beginPath();
        ctx.ellipse(0, 0, rx, ry, 0, back ? Math.PI : 0, back ? Math.PI * 2 : Math.PI);
        ctx.lineWidth = Math.max(1, R * 0.012);
        ctx.strokeStyle = rgba(k ? look.a : look.b, (back ? 0.22 : 0.5) * dim);
        ctx.stroke();
        if (!back) {
          const a = (t * (0.9 + 0.4 * k) + k * 3) % (Math.PI * 2);
          if (Math.sin(a) > 0) { // точка видна только спереди
            ctx.beginPath();
            ctx.arc(Math.cos(a) * rx, Math.sin(a) * ry, Math.max(1.5, R * 0.03), 0, Math.PI * 2);
            ctx.fillStyle = rgba(mix(look.b, [255, 255, 255], 0.5), 0.9 * dim);
            ctx.fill();
          }
        }
        ctx.restore();
      }
    }

    const moving = () => visible && !document.hidden && !still.matches && (LOOKS[name] || LOOKS.idle)[2] > 0;
    function loop(now) {
      frame = 0;
      if (!moving()) return draw(0); // последний кадр — уже без движения
      const fps = name === 'idle' || name === 'confirm' ? idleFps : 60; // в ожидании реже: окно открыто сутками
      if (now - last >= 1000 / fps - 2) { draw(last ? Math.min(100, now - last) : 16); last = now; }
      frame = requestAnimationFrame(loop);
    }
    function wake() {
      const next = stateOf();
      const changed = next !== name;
      name = next;
      if (moving()) { if (!frame) { last = 0; frame = requestAnimationFrame(loop); } }
      else if (changed || !frame) draw(0);
    }
    new IntersectionObserver((seen) => { visible = seen.some((e) => e.isIntersecting); wake(); }).observe(canvas);
    document.addEventListener('visibilitychange', wake);
    still.addEventListener?.('change', wake);
    new ResizeObserver(() => draw(0)).observe(canvas);
    return { wake };
  }

  // Сфера, привязанная к атрибуту элемента: перерисовка — при его смене.
  function follow(canvas, element, attribute, map, levelOf) {
    const orb = create(canvas, { stateOf: () => map(element.getAttribute(attribute)), levelOf });
    new MutationObserver(orb.wake).observe(element, { attributes: true, attributeFilter: [attribute] });
    return orb;
  }

  const make = (parent) => {
    const canvas = document.createElement('canvas');
    canvas.setAttribute('aria-hidden', 'true');
    parent.append(canvas);
    return canvas;
  };
  const body = document.body;
  const byBody = (v) => (LOOKS[v] ? v : 'idle');
  follow(make(document.getElementById('talk')), body, 'data-orb', byBody);
  const voiceOrb = document.getElementById('voiceOrb');
  follow(make(document.getElementById('voiceIcon')), document.getElementById('voice'), 'data-voice', (v) => VOICE[v] || 'idle',
    () => parseFloat(voiceOrb.style.getPropertyValue('--loud')) || 0); // громкость микрофона, её ставит voice.js

  // Знак в меню и у сообщений: та же сфера без движения (SVG, только строки из этого файла).
  const mark = '<svg viewBox="0 0 48 48" aria-hidden="true"><defs><radialGradient id="jm" cx=".38" cy=".34" r=".7">'
    + '<stop offset="0" stop-color="#C9F4FF"/><stop offset=".4" stop-color="#348BFF"/><stop offset="1" stop-color="#071533"/></radialGradient></defs>'
    + '<circle cx="24" cy="24" r="22" fill="#348BFF" opacity=".16"/><circle cx="24" cy="24" r="14" fill="url(#jm)"/>'
    + '<ellipse cx="24" cy="24" rx="21" ry="6.5" fill="none" stroke="#42D9EF" stroke-width="1.4" opacity=".75" transform="rotate(-24 24 24)"/></svg>';
  document.querySelector('.brand').insertAdjacentHTML('afterbegin', mark);

  // Сфера пустого чата: создаётся один раз, app.js вставляет её в ленту.
  function welcomeOrb(parent) { return follow(make(parent), body, 'data-orb', byBody); }
  return { welcomeOrb, mark, follow, make };
})();

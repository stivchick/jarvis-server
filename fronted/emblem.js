// Эмблема Jarvis: те же рисунки, что Emblem.java и Badge.java. Только строки из этого файла.
(() => {
  const ring = (r, color, width, dash, more = '') =>
    `<circle cx="120" cy="120" r="${r}" fill="none" stroke="${color}" stroke-width="${width}"${dash ? ` stroke-dasharray="${dash}"` : ''} ${more}/>`;
  const svg = (box, body) => `<svg viewBox="${box}" aria-hidden="true">${body}</svg>`;
  const word = '<text x="120" y="128" text-anchor="middle" font-family="Tektur, sans-serif" font-weight="700" font-size="23" letter-spacing="3" fill="#fff">J.A.R.V.I.S.</text>';
  const bars = [16, 32, 48, 64, 40, 56, 28, 12]
    .map((h, i) => `<rect x="${86 + i * 10}" y="${120 - h / 2}" width="5" height="${h}" rx="2.5"/>`).join('');
  const big = '<circle class="disc" cx="120" cy="120" r="120" fill="#0F1B33"/>'
    + `<g class="ring-a">${ring(112, '#46CFFF', 2, '48 14 8 14', 'stroke-opacity=".5"')}</g>`
    + ring(102, '#7FDBFF', 7, '1 4.34', 'stroke-opacity=".8"')
    + `<g class="ring-b">${ring(86, '#5CC2F2', 16, '20 2.5', 'stroke-opacity=".85"')}${ring(86, '#0F1B33', 18, '0 340 200 0')}</g>`
    + ring(97, '#F5B83D', 3, '64 546', 'class="amber" stroke-linecap="round" transform="rotate(150 120 120)"')
    + '<g class="word" fill="#F5B83D"><circle cx="104" cy="24" r="2.6"/><circle cx="120" cy="22.5" r="2.6"/><circle cx="136" cy="24" r="2.6"/></g>'
    + '<circle cx="120" cy="120" r="70" fill="#0A1426" stroke="#46CFFF" stroke-width="2"/>'
    + `<g class="word">${ring(62, '#46CFFF', 1, '3 4', 'stroke-opacity=".4"')}${word}</g><g class="bars" fill="#7FDBFF">${bars}</g>`;
  const scene = '<g fill="none" stroke="#0F1B33"><circle cx="175" cy="148" r="124" stroke-dasharray="4 4"/>'
    + '<path d="M175 18V8M175 278v10M45 148h-8M305 148h8"/><path d="m263 74 24-24h63" stroke-width="1.5"/>'
    + '<circle cx="263" cy="74" r="4" fill="#46CFFF" stroke-width="1.5"/></g>'
    + '<g font-family="IBM Plex Sans, sans-serif" font-weight="600" font-size="13" fill="#0F1B33" text-anchor="end"><text x="350" y="24">Нажмите,</text><text x="350" y="41">чтобы говорить</text></g>'
    + '<circle cx="175" cy="148" r="117" fill="#fff"/>'
    + `<g transform="translate(65 38) scale(.91667)">${big.replace(/<g class="bars".*<\/g>/, '')}</g>`;
  const small = '<circle cx="120" cy="120" r="120" fill="#0F1B33"/>'
    + ring(98, '#7FDBFF', 12, '2 8', 'stroke-opacity=".8"') + ring(74, '#5CC2F2', 26, '40 6')
    + ring(88, '#F5B83D', 7, '70 483', 'stroke-linecap="round" transform="rotate(150 120 120)"')
    + '<circle cx="120" cy="120" r="50" fill="#0A1426" stroke="#46CFFF" stroke-width="5"/>'
    + '<text x="120" y="142" text-anchor="middle" font-family="Tektur, sans-serif" font-weight="700" font-size="60" fill="#fff">J</text>';
  document.getElementById('talk').innerHTML = svg('0 0 350 290', scene);
  document.getElementById('voiceIcon').innerHTML = svg('0 0 240 240', big);
  document.querySelector('.brand').insertAdjacentHTML('afterbegin', svg('0 0 240 240', small));
})();

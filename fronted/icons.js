// Значки те же, что в Icons.java: сетка 24x24, линия 1,9. Вставляются в элементы с data-icon.
const Icons = (() => {
  const dot = (x, y, r = 1.3) => `<circle cx="${x}" cy="${y}" r="${r}" fill="currentColor" stroke="none"/>`;
  const SHAPES = {
    home: '<path d="M4 10.5 12 4l8 6.5V20h-5.5v-5.5h-5V20H4Z"/>',
    folder: '<path d="M3 5.5h6.5l2 3H21v11H3Z"/>',
    file: '<path d="M6 2.5h8l5 5v14H6ZM14 2.5v5h5"/>',
    chat: `<rect x="3" y="4" width="18" height="13" rx="3.5"/><path d="M7.5 17v4l4.5-4"/>${dot(8, 10.5)}${dot(12, 10.5)}${dot(16, 10.5)}`,
    check: '<rect x="3" y="3" width="18" height="18" rx="3.5"/><path d="m7.5 12 3 3 6-6"/>',
    gear: '<circle cx="12" cy="12" r="6.3"/><circle cx="12" cy="12" r="2.4"/>'
      + [0, 45, 90, 135, 180, 225, 270, 315].map((a) =>
        `<rect x="10.4" y="1.8" width="3.2" height="4.4" rx="1" fill="currentColor" stroke="none" transform="rotate(${a} 12 12)"/>`).join(''),
    cpu: '<rect x="6" y="6" width="12" height="12" rx="2"/><rect x="9.5" y="9.5" width="5" height="5" rx="1" fill="currentColor" stroke="none"/>'
      + '<path d="M9 2.5V6m3-3.5V6m3-3.5V6M9 18v3.5m3-3.5v3.5m3-3.5v3.5M2.5 9H6m-3.5 3H6m-3.5 3H6m12-6h3.5M18 12h3.5M18 15h3.5"/>',
    memory: '<ellipse cx="12" cy="5.5" rx="8" ry="3"/><path d="M4 5.5v13a8 3 0 0 0 16 0v-13M4 12a8 3 0 0 0 16 0"/>',
    disk: `<rect x="3" y="13" width="18" height="8" rx="2"/><path d="m5 13 2.5-9h9L19 13"/>${dot(17, 17)}`,
    mic: '<rect x="9" y="3" width="6" height="11" rx="3"/><path d="M5.5 11a6.5 6.5 0 0 0 13 0M12 17.5V21m-3.5 0h7"/>',
    micOff: '<rect x="9" y="3" width="6" height="11" rx="3"/><path d="M5.5 11a6.5 6.5 0 0 0 13 0M12 17.5V21m-3.5 0h7M3.5 3l17 17"/>',
    close: '<path d="m6 6 12 12M18 6 6 18"/>',
    robot: '<rect x="4" y="5.5" width="16" height="14.5" rx="6"/><path d="M12 5.5V2.8M2 11v4M22 11v4"/><circle cx="9" cy="12.5" r="1.5" fill="currentColor" stroke="none"/><circle cx="15" cy="12.5" r="1.5" fill="currentColor" stroke="none"/><path d="M10 16h4"/>',
    back: '<path d="M20 12H4m6-6-6 6 6 6"/>',
    refresh: '<path d="M19.5 12a7.5 7.5 0 1 1-2.2-5.3L20 9.4M20 4.5v4.9h-4.9"/>',
    clock: '<circle cx="12" cy="12" r="9"/><path d="M12 6.5V12l3.5 2.5"/>',
    trash: '<path d="M4 6.5h16M9 6.5l.5-3h5l.5 3m-9 0 1 14h10l1-14m-8 4 .3 6m3.7-6-.3 6"/>',
    stop: '<rect x="6" y="6" width="12" height="12" rx="2.5" fill="currentColor" stroke="none"/>',
    silence: '<path d="M3 9h4l5-4.5v15L7 15H3ZM15.5 9l5.5 6m0-6-5.5 6"/>',
    download: '<path d="M12 3v12m-5-5 5 5 5-5M4 15v5h16v-5"/>',
    send: '<path d="m3 3.5 18.5 8.5L3 20.5 6 12Z" fill="currentColor" stroke="none"/>',
  };
  function make(name) {
    const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
    svg.setAttribute('viewBox', '0 0 24 24');
    svg.setAttribute('class', 'icon');
    svg.setAttribute('aria-hidden', 'true');
    svg.innerHTML = SHAPES[name]; // только строки из этого файла
    return svg;
  }
  document.querySelectorAll('[data-icon]').forEach((el) => el.prepend(make(el.dataset.icon)));
  return { make };
})();

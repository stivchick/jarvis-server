// Разметка ответов ассистента: тот же набор, что в server/assistant/core/style.py.
// Всё строится узлами DOM и textContent, без innerHTML и ссылок: в ответе бывает чужой текст.
window.Markup = (() => {
  const FENCE = /^\s*```/;
  const RULE = /^\s*[-─━═_*]{3,}\s*$/;
  const HEADING = /^\s*#{1,6}\s+(.*)$/;
  const BULLET = /^(\s*)[-*•]\s+(.*)$/;
  const STEP = /^(\s*)(\d{1,3})[.)]\s+(.*)$/;

  function node(tag, cls, text) {
    const el = document.createElement(tag);
    if (cls) el.className = cls;
    if (text !== undefined) el.textContent = text;
    return el;
  }

  // **жирный** и `код`; непарные значки остаются как есть.
  function inline(el, text) {
    for (const part of text.split(/(\*\*[^*]+\*\*|`[^`]+`)/)) {
      if (/^\*\*[^*]+\*\*$/.test(part)) el.append(node('strong', '', part.slice(2, -2)));
      else if (/^`[^`]+`$/.test(part)) el.append(node('code', '', part.slice(1, -1)));
      else if (part) el.append(part);
    }
    return el;
  }

  function item(mark, text, indent) {
    const el = node('div', indent.length > 1 ? 'md-item sub' : 'md-item');
    el.append(node('span', 'md-mark', mark), inline(node('span'), text));
    return el;
  }

  function render(el, text) {
    let code = null;
    for (const line of String(text).split(/\r?\n/)) {
      if (FENCE.test(line)) {
        if (code) code = null;
        else { code = node('pre', 'md-code'); el.append(code); }
        continue;
      }
      if (code) { code.append((code.textContent ? '\n' : '') + line); continue; }
      let m;
      if (RULE.test(line)) el.append(node('hr', 'md-rule'));
      else if ((m = line.match(HEADING))) el.append(inline(node('div', 'md-head'), m[1]));
      else if ((m = line.match(BULLET))) el.append(item('•', m[2], m[1]));
      else if ((m = line.match(STEP))) el.append(item(m[2] + '.', m[3], m[1]));
      else el.append(line.trim() ? inline(node('div'), line) : node('div', 'md-gap'));
    }
    return el;
  }

  // Текст для озвучки: без значков, схемы и разделители не читаются.
  function plain(text) {
    const spoken = [];
    let code = false;
    for (const line of String(text).split(/\r?\n/)) {
      if (FENCE.test(line)) {
        code = !code;
        if (code) spoken.push('Схема на экране.');
        continue;
      }
      if (code || RULE.test(line)) continue;
      spoken.push(line.replace(HEADING, '$1').replace(BULLET, '$2').replaceAll('**', '').replaceAll('`', '').replaceAll('→', ', '));
    }
    return spoken.filter((line) => line.trim()).join('\n');
  }

  return { render, plain };
})();

// JARVIS Research & Studio (server/STUDIO.md, server/RESEARCH.md): карточки созданных материалов в чате, голосе и Live,
// раздел «Материалы» и окно «Глубокое исследование». Всё делает сервер: клиент шлёт только действия пользователя.
// Пути на диске сервер не отдаёт; «Открыть» и «Показать в папке» — только в окне на этом ПК.
// app: api, explain, button, card, size, toast, saveFile, getState, show, openChat, sync
const StudioView = (app) => {
  const $ = (id) => document.getElementById(id);
  const el = (tag, className, text) => Object.assign(document.createElement(tag), { className, textContent: text ?? '' });
  const why = (e) => (e?.detail ? String(e.detail) : app.explain(e?.status ? e : { network: true }));
  const ICON = { pptx: 'image', xlsx: 'tasks', csv: 'tasks', png: 'image', svg: 'image' };
  const FORMATS = { docx: 'Word', pdf: 'PDF', pptx: 'Презентация', md: 'Markdown', txt: 'Текст' };
  const post = (path, body) => app.api(path, { method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body || {}) });

  async function act(item, what, b) {
    if (b) b.disabled = true;
    try {
      if (what === 'download') app.saveFile(await (await post(`/api/studio/${item.id}/link`)).json());
      else if (what === 'phone') { await post(`/api/studio/${item.id}/shelf`); app.toast('Файл во вкладке «Файлы»: скачайте его на телефоне.'); }
      else if (what === 'open' || what === 'reveal') await post(`/api/studio/${item.id}/${what}`);
      else if (what.startsWith('export:')) {
        const r = await (await post(`/api/studio/${item.id}/export`, { format: what.slice(7) })).json();
        app.toast(`Готово: ${r.material.name}`);
        if (document.body.dataset.view === 'studio') open();
      }
    } catch (e) { app.toast(why(e)); }
    if (b) b.disabled = false;
  }

  // Карточка материала: название, тип, размер, страницы/слайды/листы, проверка и действия.
  function card(item) {
    const local = app.getState()?.local === true;
    const note = [item.type, item.size_text, item.count_text, item.version > 1 ? `версия ${item.version}` : '']
      .filter(Boolean).join(' · ');
    const buttons = [];
    const add = (label, what) => { const b = app.button(label, () => act(item, what, b)); buttons.push(b); return b; };
    if (item.exists !== false) {
      if (local) { add('Открыть', 'open').classList.add('primary'); add('В папке', 'reveal'); }
      add('Скачать', 'download');
      add('На телефон', 'phone');
      if (item.exports?.length) {
        const pick = el('select', 'studio-export');
        pick.setAttribute('aria-label', 'Сохранить в другом формате');
        pick.append(new Option('Экспорт…', ''), ...item.exports.map((f) => new Option(FORMATS[f] || f, f)));
        pick.onchange = () => { if (pick.value) act(item, 'export:' + pick.value); pick.value = ''; };
        buttons.push(pick);
      }
    }
    const box = app.card(ICON[item.format] || 'file', item.title, item.exists === false ? 'Файл перемещён или удалён' : note,
      ...buttons);
    box.classList.add('studio-card');
    if (item.problems?.length) box.title = 'Замечания проверки: ' + item.problems.join('; ');
    return box;
  }
  const cards = (list) => {
    const box = el('div', 'studio-cards');
    box.append(...(list || []).map(card));
    return box;
  };

  // ---------- раздел «Материалы» ----------
  let tab = '';
  async function open() {
    const list = $('studioList');
    const state = app.getState();
    if (!state?.studio?.enabled) {
      list.replaceChildren(el('p', 'empty', state?.pc_control === false
        ? 'Studio работает с управлением ПК: нужен config.json на компьютере.' : 'Включите разрешение «Файлы» в настройках.'));
      return;
    }
    let data;
    try { data = await (await app.api('/api/studio?limit=50' + (tab ? '&kind=' + tab : ''))).json(); }
    catch (e) { list.replaceChildren(el('p', 'empty', why(e))); return; }
    const parts = [];
    for (const task of data.research) {
      const r = task.research;
      const box = app.card('search', `Исследование: ${task.title}`,
        `${r.stage_title} · найдено ${r.found}, изучено ${r.read}`, app.button('Открыть чат', () => app.openChat(task.chat_id)));
      parts.push(box);
    }
    if (data.folder) parts.push(el('p', 'hint', `Папка: ${data.folder}`));
    parts.push(...data.materials.map(card));
    if (!data.materials.length) parts.push(el('p', 'empty', 'Пока ничего нет. Попросите в чате: «сделай презентацию о…» или начните исследование.'));
    list.replaceChildren(...parts);
  }
  document.querySelectorAll('#studioTabs [data-kind]').forEach((b) => {
    b.onclick = () => {
      tab = b.dataset.kind;
      document.querySelectorAll('#studioTabs [data-kind]').forEach((x) => x.setAttribute('aria-pressed', String(x === b)));
      open();
    };
  });

  // ---------- «Глубокое исследование» ----------
  function research() {
    const state = app.getState();
    if (!state) return app.toast('Нет связи с ассистентом.');
    if (state.studio && !state.studio.research) return app.toast('Сложные задачи выключены на сервере (TASKS=0).');
    $('researchTopic').value = '';
    $('researchDlg').showModal();
    $('researchTopic').focus();
  }
  $('researchForm').onsubmit = async (e) => {
    e.preventDefault();
    const topic = $('researchTopic').value.trim();
    if (!topic) return;
    const b = $('researchGo');
    b.disabled = true;
    try {
      const r = await (await post('/api/research', { topic, depth: $('researchDepth').value, output: $('researchOutput').value,
        style: $('researchStyle').value, session_id: app.getState()?.chat === app.chatId() ? app.chatId() : '' })).json();
      $('researchDlg').close();
      app.openChat(r.chat);
      app.toast('Начал исследование. Готовый отчёт появится в чате.');
    } catch (err) { app.toast(why(err)); }
    b.disabled = false;
  };
  $('researchCancel').onclick = () => $('researchDlg').close();
  $('researchBtn').onclick = research;
  $('studioResearch').onclick = research;

  // Ход исследования в карточке задачи: только настоящие счётчики.
  function progress(r) {
    const box = el('div', 'research-box');
    box.append(el('p', 'taskcard-note', `${r.depth_title} · ${r.stage_title}`),
      el('p', 'muted taskcard-note', `Источников найдено ${r.found}, изучено ${r.read}, с заметками ${r.noted} · `
        + `поисков ${r.searches} из ${r.searches_max}, страниц ${r.pages} из ${r.pages_max}`));
    if (r.findings?.length) {
      const list = el('ul', 'research-findings');
      r.findings.forEach((f) => list.append(el('li', '', f)));
      box.append(list);
    }
    if (r.sources?.length) {
      const more = el('details', 'taskcard-older');
      more.append(el('summary', '', `Источники: ${r.sources.length}`));
      for (const s of r.sources) {
        const line = el('p', 'muted');
        line.append(`[${s.n}] `);
        if (s.url) {
          const a = Object.assign(el('a', '', s.title), { href: s.url, target: '_blank', rel: 'noopener noreferrer' });
          line.append(a);
        } else line.append(s.title);
        line.append(` — ${s.kind}, ${s.read}${s.date ? ', ' + s.date : ''}`);
        more.append(line);
      }
      box.append(more);
    }
    return box;
  }

  return { card, cards, open, progress, research };
};

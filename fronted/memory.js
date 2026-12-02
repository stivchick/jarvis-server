// Вкладка «Память»: что ассистент запомнил надолго, для всех чатов. Просмотр по категориям, поиск по смыслу, добавить,
// изменить, удалить. Всё решает сервер (/api/memory) — тот же слой, что у инструментов remember, recall и forget.
// app: api, explain, button, card, toast
const MemoryView = (app) => {
  const $ = (id) => document.getElementById(id);
  const M = { items: [], categories: {}, total: 0, run: 0, loaded: false };
  let timer = null;

  const why = (e) => (e.status === 404 ? 'Перезапустите ассистента: его версия ещё не умеет этого.'
    : e.status === 400 && e.detail ? String(e.detail) : app.explain(e.status ? e : { network: true }));
  const note = (text) => Object.assign(document.createElement('p'), { className: 'empty', textContent: text });
  const date = (seconds) => new Date(seconds * 1000).toLocaleString('ru-RU', { dateStyle: 'short', timeStyle: 'short' });
  const send = async (path, method, body) => (await app.api(path, {
    method, signal: AbortSignal.timeout(20000),
    ...(body ? { headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) } : {}),
  })).json();

  // Ответ на прежний запрос, пришедший позже нового, не показывается.
  async function load() {
    const run = ++M.run;
    const query = new URLSearchParams();
    if ($('memoryFind').value.trim()) query.set('query', $('memoryFind').value.trim());
    if ($('memoryCategory').value) query.set('category', $('memoryCategory').value);
    if (!M.loaded) $('memoryList').replaceChildren(note('Загружаю…'));
    try {
      const data = await (await app.api('/api/memory?' + query, { signal: AbortSignal.timeout(20000) })).json();
      if (run !== M.run) return;
      Object.assign(M, { items: data.items, categories: data.categories, total: data.total, loaded: true });
      categories();
      render();
    } catch (e) {
      if (run !== M.run) return;
      M.loaded = false;
      $('memoryList').replaceChildren(note(why(e)), app.button('Повторить', load));
    }
  }

  function categories() {
    for (const [id, first] of [['memoryCategory', 'Все категории'], ['memoryAddCategory', '']]) {
      const select = $(id);
      if (select.options.length > (first ? 1 : 0)) continue;
      if (first) select.append(new Option(first, ''));
      for (const [key, title] of Object.entries(M.categories)) select.append(new Option(title, key));
      if (!first) select.value = 'other' in M.categories ? 'other' : select.options[0]?.value;
    }
  }

  function render() {
    const searching = Boolean($('memoryFind').value.trim());
    const category = $('memoryCategory').value;
    const rows = [];
    if (!M.items.length) {
      rows.push(note(searching ? 'Ничего похожего в памяти нет.' : category ? 'В этой категории ничего нет.'
        : 'Память пуста. Скажите «Запомни, что…» в чате или добавьте запись ниже.'));
    } else if (searching) {
      M.items.forEach((m) => rows.push(row(m)));
    } else {
      let shown = '';
      for (const m of M.items.slice().sort((a, b) => order(a) - order(b))) {
        if (m.category !== shown && !category) rows.push(Object.assign(document.createElement('h2'), { textContent: m.category_title }));
        shown = m.category;
        rows.push(row(m));
      }
    }
    if (category && !searching && M.items.length) {
      rows.push(app.button(`Забыть всю категорию «${M.categories[category]}»`, () => forgetCategory(category)));
    }
    $('memoryList').replaceChildren(...rows);
    $('memoryCount').textContent = M.total ? `Записей: ${M.total}` : '';
  }

  const order = (m) => Object.keys(M.categories).indexOf(m.category);

  function row(m) {
    const about = [m.category_title, m.source_title, `запомнено ${date(m.created)}`];
    if (m.updated !== m.created) about.push(`изменено ${date(m.updated)}`);
    if (m.outdated) about.push('возможно, устарело: есть более новая похожая запись');
    if (m.how) about.push(`найдено ${m.how}`);
    const box = app.card('bookmark', m.text, about.join(' · '), small('Изменить', () => edit(m)), small('Удалить', () => forget(m)));
    if (m.outdated) box.classList.add('outdated');
    return box;
  }

  function small(label, action) {
    const b = app.button(label, async () => { b.disabled = true; try { await action(); } finally { b.disabled = false; } });
    return b;
  }

  async function edit(m) {
    const text = prompt('Новый текст записи', m.text);
    if (text === null || text.trim() === m.text) return;
    try { await send(`/api/memory/${m.id}`, 'PUT', { text }); await load(); } catch (e) { app.toast(why(e)); }
  }

  async function forget(m) {
    if (!confirm(`Забыть навсегда?\n\n${m.text}`)) return;
    try { await send(`/api/memory/${m.id}`, 'DELETE'); await load(); } catch (e) { app.toast(why(e)); }
  }

  async function forgetCategory(category) {
    const count = M.items.length;
    if (!confirm(`Забыть все записи категории «${M.categories[category]}» (${count})? Это нельзя отменить.`)) return;
    try {
      const done = await send(`/api/memory?category=${encodeURIComponent(category)}&confirm=true`, 'DELETE');
      app.toast(`Забыто записей: ${done.deleted}.`);
      await load();
    } catch (e) { app.toast(why(e)); }
  }

  async function add(event) {
    event.preventDefault();
    const text = $('memoryText').value.trim();
    if (!text) return;
    const go = $('memoryAdd').querySelector('button');
    go.disabled = true;
    try {
      const done = await send('/api/memory', 'POST', { text, category: $('memoryAddCategory').value || 'other' });
      $('memoryText').value = '';
      let told = done.saved ? 'Запомнил.' : 'Это уже есть в памяти.';
      if (done.similar?.length) told += ' Похожие прежние записи помечены как, возможно, устаревшие.';
      app.toast(told);
      await load();
    } catch (e) { app.toast(why(e)); } finally { go.disabled = false; }
  }

  $('memoryFind').oninput = () => { clearTimeout(timer); timer = setTimeout(load, 400); };
  $('memoryCategory').onchange = load;
  $('memoryReload').onclick = load;
  $('memoryAdd').onsubmit = add;

  return { open: load };
};

// Проводник по папкам из config.json, как FilesBrowser в Android. Приходят только названия и свойства; что видно и что
// можно открыть или скачать, решает сервер. В окне на самом ПК — «Открыть» и «Показать в папке», на другом устройстве —
// «Скачать».
// app: api, explain, getState, button, card, size, toast, saveFile
const Files = (app) => {
  const $ = (id) => document.getElementById(id);
  const MAX_SELECTED = 50;
  const MAX_OPEN = 5;
  // Больше сервер не отдаёт: предел File Hub из /api/state (у прежнего сервера — 50 МБ).
  const maxBytes = () => app.getState()?.file_hub?.max_bytes || 50 * 1024 * 1024;
  const KINDS = { pdf: 'PDF', document: 'документ', table: 'таблица', presentation: 'презентация', image: 'изображение',
    video: 'видео', audio: 'аудио', archive: 'архив', other: '' };
  const B = { root: null, rootName: '', path: '', query: '', sort: 'name', entries: [], next: null, total: 0, roots: [], run: 0, loaded: false, busy: false };
  const selected = new Map(); // путь -> файл; только в открытой папке
  let local = false;
  let work = null; // идущее скачивание
  let timer = null;

  const post = async (path, body) => (await app.api(path, {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body), signal: AbortSignal.timeout(20000),
  })).json();
  const join = (name) => (B.path ? `${B.path}/${name}` : name);
  const why = (e) => (e.status === 404 ? 'Перезапустите ассистента: его версия ещё не умеет этого.'
    : e.status === 400 && e.detail ? String(e.detail) : app.explain(e.status ? e : { network: true }));
  const note = (text) => Object.assign(document.createElement('p'), { className: 'empty', textContent: text });
  const date = (seconds) => new Date(seconds * 1000).toLocaleString('ru-RU', { dateStyle: 'short', timeStyle: 'short' });

  // Ответ на прежний запрос, пришедший позже нового, не показывается.
  async function load(more = false) {
    const run = ++B.run;
    const query = new URLSearchParams();
    if (B.root !== null) {
      query.set('root', B.root);
      query.set('path', B.path);
      if (B.query) query.set('query', B.query);
      if (B.sort !== 'name') query.set('sort', B.sort);
      if (more) query.set('offset', B.next);
    }
    crumbs();
    if (!more) { B.entries = []; B.next = null; $('entries').replaceChildren(note('Загружаю…')); }
    try {
      const data = await (await app.api('/api/browse?' + query, { signal: AbortSignal.timeout(20000) })).json();
      if (run !== B.run) return;
      B.loaded = true;
      if (B.root === null) B.roots = data.roots;
      else {
        B.entries = more ? B.entries.concat(data.entries) : data.entries;
        B.next = data.next;
        B.total = data.total;
      }
      render();
    } catch (e) {
      if (run !== B.run) return;
      if (more) return app.toast(why(e));
      B.loaded = false;
      $('entries').replaceChildren(note(why(e)), app.button('Повторить', () => load()));
      picked();
    }
  }

  function go(root, path, name = B.rootName) {
    Object.assign(B, { root, path, rootName: name, query: '' });
    $('find').value = '';
    clearTimeout(timer);
    selected.clear();
    picked();
    load();
  }

  function crumbs() {
    const parts = B.path ? B.path.split('/') : [];
    const steps = [['Папки', () => go(null, '')]];
    if (B.root !== null) steps.push([B.rootName, () => go(B.root, '')]);
    parts.forEach((part, i) => steps.push([part, () => go(B.root, parts.slice(0, i + 1).join('/'))]));
    $('crumbs').replaceChildren(...steps.map(([label, open], i) => {
      const b = app.button(label, open);
      b.className = 'crumb';
      if (i === steps.length - 1) { b.disabled = true; b.setAttribute('aria-current', 'location'); }
      return b;
    }));
    $('crumbs').scrollLeft = $('crumbs').scrollWidth;
    $('find').hidden = B.root === null;
    $('sort').hidden = B.root === null;
    $('up').hidden = B.root === null;
  }

  function render() {
    local = app.getState()?.local === true;
    const list = $('entries');
    if (B.root === null) {
      list.replaceChildren(...(B.roots.length ? B.roots.map((r) => folder(r.name, r.folder, () => go(r.root, '', r.name)))
        : [note('Папок нет: укажите folders в config.json на компьютере.')]));
      return picked();
    }
    const rows = B.entries.map((e) => {
      if (!e.folder) return file(e);
      // Вложенная папка рабочего стола: закрыта, пока её нет в folders; разрешённая открывается по своему месту.
      if (e.locked) return app.card('folder', e.name, 'нет доступа: добавьте папку в folders в config.json');
      if (e.root !== undefined && B.root === -1) return folder(e.name, date(e.modified), () => go(e.root, e.path, e.name), e);
      return folder(e.name, date(e.modified), () => go(B.root, join(e.name)), e);
    });
    if (!rows.length) rows.push(note(B.query ? 'В этой папке ничего не нашлось.' : 'Папка пуста, или её файлы закрыты.'));
    if (B.next !== null) {
      const more = app.button(`Показать ещё (${B.entries.length} из ${B.total})`, () => { more.disabled = true; load(true).finally(() => { more.disabled = false; }); });
      rows.push(more);
    }
    const top = list.parentElement.scrollTop;
    list.replaceChildren(...rows);
    list.parentElement.scrollTop = top;
    picked();
  }

  function folder(name, about, open, entry) {
    const path = entry && join(name);
    const row = app.card('folder', name, about, ...(entry && local ? [small('Показать в папке', () => act('reveal', path))] : []));
    const into = row.querySelector('.what');
    into.classList.add('into');
    into.setAttribute('role', 'button');
    into.tabIndex = 0;
    into.onclick = open;
    into.onkeydown = (e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); open(); } };
    return row;
  }

  const can = (e) => (local ? e.openable : e.sendable);
  const choosable = (e) => can(e) || (local && e.sendable); // на ПК выбирают и для «Отправить на телефон»

  function file(e) {
    const path = join(e.name);
    const kind = KINDS[e.kind] ? ` · ${KINDS[e.kind]}` : '';
    const about = `${app.size(e.size)}${kind} · ${date(e.modified)}${can(e) ? '' : local ? ' · не открывается' : ' · только на ПК'}`;
    const buttons = [];
    if (local) {
      buttons.push(small('Показать в папке', () => act('reveal', path)));
      if (e.sendable) buttons.unshift(small('На телефон', () => toPhone([{ path, root: B.root, name: e.name }])));
      if (can(e)) buttons.unshift(small('Открыть', () => act('open', path)));
    } else if (can(e)) buttons.push(small('Скачать', () => download([{ path, root: B.root, name: e.name, size: e.size }])));
    const row = app.card('file', e.name, about, ...buttons);
    const box = document.createElement('input');
    box.type = 'checkbox';
    box.checked = selected.has(path);
    box.disabled = !choosable(e);
    box.setAttribute('aria-label', 'Выбрать ' + e.name);
    box.onchange = () => {
      if (box.checked && selected.size >= MAX_SELECTED) { box.checked = false; return app.toast(`Можно выбрать не больше ${MAX_SELECTED} файлов.`); }
      if (box.checked) selected.set(path, { path, root: B.root, name: e.name, size: e.size, openable: !!e.openable, sendable: !!e.sendable });
      else selected.delete(path);
      picked();
    };
    row.prepend(box);
    return row;
  }

  function small(label, action) {
    const b = app.button(label, async () => { b.disabled = true; try { await action(); } finally { b.disabled = false; } });
    return b;
  }

  async function act(what, path, root = B.root) {
    try { await post('/api/browse/' + what, { root, path }); return true; } catch (e) { app.toast(why(e)); return false; }
  }

  function picked() {
    const files = [...selected.values()];
    $('picked').hidden = !files.length;
    if (!files.length) return $('picked').replaceChildren();
    const text = document.createElement('span');
    text.textContent = `Выбрано: ${files.length} · ${app.size(files.reduce((sum, f) => sum + f.size, 0))}`;
    const main = small(local ? 'Отправить на телефон' : 'Скачать', () => (local ? toPhone(files) : download(files)));
    main.classList.add('primary');
    const extra = local ? [small('Открыть', () => openAll(files))] : [];
    $('picked').replaceChildren(text, app.button('Снять выбор', () => { selected.clear(); render(); }), ...extra, main);
  }

  // Окно на ПК: файл попадает в «Недавние» — на телефоне его скачивают в «Файлах» (сервер проверяет путь заново).
  async function toPhone(files) {
    const sendable = files.filter((f) => f.sendable !== false);
    if (!sendable.length) return app.toast('Эти файлы на телефон не передаются: больше предела или это программы.');
    const failed = [];
    for (const f of sendable) {
      try { await post('/api/shelf', { root: f.root, path: f.path }); } catch (e) { failed.push(`${f.name}: ${why(e)}`); }
    }
    if (failed.length) app.toast('Не отправлены: ' + failed.join('; '));
    else {
      app.toast(sendable.length === 1 ? `«${sendable[0].name}» — на телефоне в «Файлы → Недавние».`
        : `Файлов: ${sendable.length} — на телефоне в «Файлы → Недавние».`);
      selected.clear();
      render();
    }
  }

  async function openAll(all) {
    const files = all.filter((f) => f.openable !== false);
    if (!files.length) return app.toast('Эти файлы на ПК не открываются отсюда.');
    if (files.length > MAX_OPEN) return app.toast(`За раз можно открыть не больше ${MAX_OPEN} файлов.`);
    const failed = [];
    for (const f of files) if (!(await act('open', f.path, f.root))) failed.push(f.name);
    if (failed.length) app.toast('Не открыты: ' + failed.join(', '));
    else { selected.clear(); render(); }
  }

  // ---------- скачивание ----------
  async function download(files) {
    if (work) return app.toast('Уже скачивается. Дождитесь окончания или остановите.');
    const mine = { abort: new AbortController() };
    work = mine;
    const title = document.createElement('b');
    const stop = app.button('Остановить', () => mine.abort.abort());
    const lines = files.map((f) => {
      const line = document.createElement('div');
      line.className = 'job';
      const name = Object.assign(document.createElement('span'), { textContent: f.name });
      const result = Object.assign(document.createElement('small'), { textContent: 'ждёт', className: 'muted' });
      const bar = Object.assign(document.createElement('progress'), { max: 100, value: 0 });
      bar.setAttribute('aria-label', f.name);
      line.append(name, result, bar);
      return { line, result, bar };
    });
    const list = document.createElement('div');
    list.className = 'jobs';
    list.append(...lines.map((l) => l.line));
    const head = document.createElement('div');
    head.className = 'head';
    head.append(title, stop);
    $('downloads').replaceChildren(head, list);
    $('downloads').hidden = false;
    let done = 0;
    for (const [i, f] of files.entries()) {
      title.textContent = `Скачивание: ${i + 1} из ${files.length}`;
      const { result, bar } = lines[i];
      if (mine.abort.signal.aborted) { result.textContent = 'остановлено'; continue; }
      try {
        const link = await (await app.api('/api/browse/link', {
          method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ root: f.root, path: f.path }),
          signal: mine.abort.signal,
        })).json();
        const answer = await app.api('/api/files/' + link.id, { signal: mine.abort.signal });
        const blob = await read(answer, link.size, (got) => {
          bar.value = link.size ? (got / link.size) * 100 : 100;
          result.textContent = `${app.size(got)} из ${app.size(link.size)}`;
        });
        app.saveBlob(blob, link.name);
        bar.value = 100;
        result.textContent = 'передан браузеру';
        done++;
      } catch (e) {
        result.textContent = mine.abort.signal.aborted ? 'остановлено' : 'ошибка: ' + (e.text || why(e));
        result.classList.add('bad');
      }
    }
    title.textContent = `Скачано: ${done} из ${files.length}`;
    stop.textContent = 'Закрыть';
    stop.onclick = () => { $('downloads').hidden = true; };
    work = null;
    if (done === files.length) { selected.clear(); render(); }
  }

  // Оборванный или не того размера файл не сохраняется.
  async function read(answer, size, progress) {
    const reader = answer.body.getReader();
    const parts = [];
    let got = 0;
    for (;;) {
      const idle = setTimeout(() => reader.cancel(), 30000);
      const { done, value } = await reader.read();
      clearTimeout(idle);
      if (done) break;
      parts.push(value);
      got += value.length;
      if (got > maxBytes()) { reader.cancel(); throw { text: 'файл больше предела передачи' }; }
      progress(got);
    }
    if (got !== size) throw { text: 'файл пришёл не целиком' };
    return new Blob(parts, { type: 'application/octet-stream' });
  }

  $('find').oninput = () => {
    clearTimeout(timer);
    timer = setTimeout(() => {
      const query = $('find').value.trim();
      if (query === B.query) return;
      B.query = query;
      selected.clear();
      picked();
      load();
    }, 400);
  };
  $('sort').onchange = () => { B.sort = $('sort').value; load(); };
  $('up').onclick = () => (B.path ? go(B.root, B.path.split('/').slice(0, -1).join('/')) : go(null, ''));
  $('reload').onclick = () => { selected.clear(); load(); };
  document.querySelectorAll('#fileTabs button').forEach((b) => {
    b.onclick = () => {
      if (!b.dataset.tab) return; // «Отправить файл на ПК» — своя кнопка
      document.querySelectorAll('#fileTabs button[data-tab]').forEach((x) => x.setAttribute('aria-pressed', x === b));
      for (const name of ['explorer', 'shelf', 'transfers']) $(name).hidden = b.dataset.tab !== name;
      if (b.dataset.tab === 'transfers') app.onTransfers?.();
      if ($('explorer').hidden) $('picked').hidden = true;
      else picked();
    };
  });

  return {
    open() { B.rights = app.getState()?.permissions?.files; if (!B.loaded || local !== (app.getState()?.local === true)) load(); },
    // Вызывается при каждой синхронизации: открыть список, если до сих пор не вышло из-за связи или прав.
    refresh() {
      const rights = app.getState()?.permissions?.files;
      if (rights !== B.rights) { B.rights = rights; load(); }
    },
    // Раздел «Рабочий стол» (место -1): быстрые кнопки и ссылки ведут сразу сюда.
    desktop() { document.querySelector('#fileTabs button[data-tab="explorer"]')?.click(); go(-1, '', 'Рабочий стол'); },
    why, small, post,
  };
};

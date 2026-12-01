// Проводник по папкам из config.json, как FilesBrowser в Android. Приходят только названия и свойства; что видно и что
// можно открыть или скачать, решает сервер. В окне на самом ПК — «Открыть» и «Показать в папке», на другом устройстве —
// «Скачать».
// app: api, explain, getState, button, card, size, toast, saveFile
const Files = (app) => {
  const $ = (id) => document.getElementById(id);
  const MAX_SELECTED = 50;
  const MAX_OPEN = 5;
  const MAX_BYTES = 50 * 1024 * 1024; // больше сервер не отдаёт
  const B = { root: null, rootName: '', path: '', query: '', entries: [], next: null, total: 0, roots: [], run: 0, loaded: false, busy: false };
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
    const rows = B.entries.map((e) => (e.folder ? folder(e.name, date(e.modified), () => go(B.root, join(e.name)), e) : file(e)));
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

  function file(e) {
    const path = join(e.name);
    const about = `${app.size(e.size)} · ${date(e.modified)}${can(e) ? '' : local ? ' · не открывается' : ' · только на ПК'}`;
    const buttons = [];
    if (local) {
      buttons.push(small('Показать в папке', () => act('reveal', path)));
      if (can(e)) buttons.unshift(small('Открыть', () => act('open', path)));
    } else if (can(e)) buttons.push(small('Скачать', () => download([{ path, root: B.root, name: e.name, size: e.size }])));
    const row = app.card('file', e.name, about, ...buttons);
    const box = document.createElement('input');
    box.type = 'checkbox';
    box.checked = selected.has(path);
    box.disabled = !can(e);
    box.setAttribute('aria-label', 'Выбрать ' + e.name);
    box.onchange = () => {
      if (box.checked && selected.size >= MAX_SELECTED) { box.checked = false; return app.toast(`Можно выбрать не больше ${MAX_SELECTED} файлов.`); }
      if (box.checked) selected.set(path, { path, root: B.root, name: e.name, size: e.size });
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
    const main = small(local ? 'Открыть' : 'Скачать', () => (local ? openAll(files) : download(files)));
    main.classList.add('primary');
    $('picked').replaceChildren(text, app.button('Снять выбор', () => { selected.clear(); render(); }), main);
  }

  async function openAll(files) {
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
      if (got > MAX_BYTES) { reader.cancel(); throw { text: 'файл больше 50 МБ' }; }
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
  $('up').onclick = () => (B.path ? go(B.root, B.path.split('/').slice(0, -1).join('/')) : go(null, ''));
  $('reload').onclick = () => { selected.clear(); load(); };
  document.querySelectorAll('#fileTabs button').forEach((b) => {
    b.onclick = () => {
      document.querySelectorAll('#fileTabs button').forEach((x) => x.setAttribute('aria-pressed', x === b));
      $('explorer').hidden = b.dataset.tab !== 'explorer';
      $('shelf').hidden = b.dataset.tab === 'explorer';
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
    why, small, post,
  };
};

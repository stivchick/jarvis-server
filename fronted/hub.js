// JARVIS File Hub и быстрые кнопки в окне (server/FILES.md, server/INTELLIGENCE.md): карточки файлов в чате, голосе и
// Live, уведомление «Получен файл» на этом ПК, история передач, папка приёма, отправка файла на ПК с этого устройства
// частями и быстрые кнопки главного экрана. Всё решает сервер; Gemini здесь не участвует.
// app: api, explain, button, card, size, toast, saveFile, getState, show, compose, files
const Hub = (app) => {
  const $ = (id) => document.getElementById(id);
  const KINDS = { pdf: 'PDF', document: 'документ', table: 'таблица', presentation: 'презентация', image: 'изображение',
    video: 'видео', audio: 'аудио', archive: 'архив', folder: 'папка', other: 'файл' };
  const ICONS = { image: 'image', video: 'camera', audio: 'mic', archive: 'download', folder: 'folder' };
  const STATUS = { ready: 'ждёт скачивания', downloading: 'скачивается', sending: 'отправляется', done: 'готово',
    cancelled: 'отменено', error: 'ошибка' };
  const why = (e) => (e.status === 404 ? 'Перезапустите ассистента: его версия ещё не умеет этого.'
    : e.status === 400 && e.detail ? String(e.detail) : app.explain(e.status ? e : { network: true }));
  const json = async (path, method = 'GET', body) => (await app.api(path, {
    method, signal: AbortSignal.timeout(30000),
    ...(body ? { headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) } : {}),
  })).json();
  const local = () => app.getState()?.local === true;
  const note = (text) => Object.assign(document.createElement('p'), { className: 'empty', textContent: text });

  // ---------- карточка файла (чат, голос, Live) ----------
  function fileCard(file) {
    const kind = KINDS[file.kind] || 'файл';
    const about = `${app.size(file.size || 0)} · ${kind} · с компьютера`;
    const buttons = [];
    const save = app.button('Скачать', async () => {
      save.disabled = true;
      try { await app.saveFile(file); save.textContent = 'Передан браузеру'; } catch (e) { app.toast(why(e)); save.disabled = false; }
    });
    buttons.push(save);
    if (local() && file.transfer) {
      buttons.unshift(app.button('Открыть на ПК', async () => {
        try { await json(`/api/files/transfers/${file.transfer}/open`, 'POST'); } catch (e) { app.toast(why(e)); }
      }));
    }
    const box = app.card(ICONS[file.kind] || 'file', file.name, about, ...buttons);
    box.classList.add('file-card');
    return box;
  }
  const fileCards = (files) => {
    const box = document.createElement('div');
    box.className = 'file-cards';
    box.append(...(files || []).map(fileCard));
    return box;
  };

  // ---------- уведомление о полученном (только окно на этом ПК, без вывода окна вперёд) ----------
  const seen = new Set(JSON.parse(localStorage.getItem('hubSeen') || '[]'));
  let since = Math.floor(Date.now() / 1000) - 60;
  let polling = false;
  async function poll() {
    const state = app.getState();
    if (polling || !state?.local || !state.file_hub) return;
    polling = true;
    try {
      const data = await json('/api/files/received?since=' + since);
      for (const item of data.items.filter((i) => !seen.has(i.id))) {
        seen.add(item.id);
        notify(item);
      }
      localStorage.setItem('hubSeen', JSON.stringify([...seen].slice(-100)));
    } catch { /* следующая синхронизация попробует снова */ } finally { polling = false; }
  }
  function notify(item) {
    const close = app.button('Закрыть', () => box.remove());
    const box = app.card(ICONS[item.kind] || 'file', `Получен файл: ${item.saved_name || item.name}`,
      `${app.size(item.size)} · ${item.folder || 'рабочий стол'}`,
      app.button('Открыть', () => act(item.id, 'open')), app.button('Показать в папке', () => act(item.id, 'reveal')), close);
    box.classList.add('hub-notice');
    $('hubNotices').append(box);
  }
  async function act(id, what) {
    try { await json(`/api/files/transfers/${id}/${what}`, 'POST'); } catch (e) { app.toast(why(e)); }
  }

  // ---------- история передач и папка приёма ----------
  async function history() {
    const list = $('transfers');
    list.replaceChildren(note('Загружаю…'));
    try {
      const data = await json('/api/files/transfers');
      const head = document.createElement('div');
      head.className = 'card hub-head';
      const folder = document.createElement('input');
      folder.type = 'text';
      folder.maxLength = 500;
      folder.placeholder = 'desktop — рабочий стол, или путь разрешённой папки';
      folder.value = data.receive_folder || 'desktop';
      folder.setAttribute('aria-label', 'Куда сохранять файлы с телефона');
      const save = app.button('Сохранить', async () => {
        try {
          const r = await json('/api/files/settings', 'PUT', { receive_folder: folder.value.trim() });
          app.toast('Файлы с телефона: ' + r.folder);
        } catch (e) { app.toast(why(e)); }
      });
      head.append(Object.assign(document.createElement('b'), { textContent: 'Файлы с телефона сохраняются:' }), folder, save,
        Object.assign(document.createElement('small'), { className: 'muted', textContent: `Предел одного файла: ${data.max_text}` }));
      const rows = data.items.map((t) => {
        const way = t.direction === 'to_pc' ? 'Телефон → ПК' : 'ПК → телефон';
        const where = t.direction === 'to_pc' && t.status === 'done' ? ` · ${t.folder}${t.exists ? '' : ' (файла там уже нет)'}` : '';
        const when = new Date(t.created * 1000).toLocaleString('ru-RU', { dateStyle: 'short', timeStyle: 'short' });
        const buttons = t.direction === 'to_pc' && t.exists && local()
          ? [app.button('Открыть', () => act(t.id, 'open')), app.button('Показать в папке', () => act(t.id, 'reveal'))] : [];
        return app.card(ICONS[t.kind] || 'file', t.saved_name || t.name,
          `${way} · ${app.size(t.size)} · ${STATUS[t.status] || t.status}${where} · ${when}`, ...buttons);
      });
      list.replaceChildren(head, ...(rows.length ? rows : [note('Передач ещё не было.')]));
    } catch (e) {
      list.replaceChildren(note(why(e)), app.button('Повторить', history));
    }
  }

  // ---------- отправка файла на ПК с этого устройства (частями, с прогрессом и отменой) ----------
  async function upload(list) {
    const files = [...list];
    if (!files.length) return;
    const panel = $('downloads');
    const abort = new AbortController();
    const title = document.createElement('b');
    const stop = app.button('Отменить', () => abort.abort());
    const head = document.createElement('div');
    head.className = 'head';
    head.append(title, stop);
    const lines = files.map((f) => {
      const line = document.createElement('div');
      line.className = 'job';
      const result = Object.assign(document.createElement('small'), { className: 'muted', textContent: 'подготовка' });
      const bar = Object.assign(document.createElement('progress'), { max: 100, value: 0 });
      line.append(Object.assign(document.createElement('span'), { textContent: `${f.name} · ${app.size(f.size)}` }), result, bar);
      return { line, result, bar };
    });
    const jobs = document.createElement('div');
    jobs.className = 'jobs';
    jobs.append(...lines.map((l) => l.line));
    panel.replaceChildren(head, jobs);
    panel.hidden = false;
    let done = 0;
    for (const [i, f] of files.entries()) {
      title.textContent = `Отправка на ПК: ${i + 1} из ${files.length}`;
      const { result, bar } = lines[i];
      let id = null;
      try {
        if (abort.signal.aborted) throw { cancelled: true };
        const start = await json('/api/files/upload', 'POST', { name: f.name, size: f.size });
        id = start.upload;
        let offset = 0;
        result.textContent = 'отправка';
        while (offset < f.size) {
          if (abort.signal.aborted) throw { cancelled: true };
          const part = f.slice(offset, offset + start.chunk);
          const r = await app.api(`/api/files/upload/${id}?offset=${offset}`, {
            method: 'PUT', headers: { 'Content-Type': 'application/octet-stream' }, body: part, signal: abort.signal,
          });
          offset = (await r.json()).received;
          bar.value = f.size ? (offset / f.size) * 100 : 100;
          result.textContent = `${app.size(offset)} из ${app.size(f.size)}`;
        }
        const saved = await json(`/api/files/upload/${id}/finish`, 'POST', {});
        bar.value = 100;
        result.textContent = saved.message;
        done++;
      } catch (e) {
        if (id) app.api(`/api/files/upload/${id}`, { method: 'DELETE' }).catch(() => {});
        result.textContent = abort.signal.aborted || e.cancelled ? 'отменено' : 'ошибка: ' + why(e);
        result.classList.add('bad');
      }
    }
    title.textContent = `Отправлено на ПК: ${done} из ${files.length}`;
    if (done && !$('explorer').hidden) $('reload').click(); // новый файл сразу виден в открытой папке
    stop.textContent = 'Закрыть';
    stop.onclick = () => { panel.hidden = true; };
  }

  // ---------- быстрые кнопки пользователя ----------
  function quickButtons() {
    return (app.getState()?.quick || []).map((q) => {
      const b = document.createElement('button');
      b.type = 'button';
      b.className = 'qcard mine';
      const words = document.createElement('span');
      words.append(Object.assign(document.createElement('b'), { textContent: q.label }),
        Object.assign(document.createElement('small'), { textContent: q.target || 'Быстрое действие' }));
      b.append(Icons.make({ app: 'monitor', url: 'globe', scenario: 'bolt', say: 'chat', project: 'code', desktop: 'folder',
        recent: 'clock', send_to_pc: 'download' }[q.action] || 'bolt'), words);
      b.onclick = () => runQuick(q, b);
      return b;
    });
  }
  async function runQuick(q, b) {
    b.disabled = true;
    try {
      const r = await json(`/api/profile/quick/${q.id}/run`, 'POST');
      if (r.say) app.compose(r.say); // фразу отправляет сам пользователь
      else if (r.screen) screen(r.screen);
      else if (r.text) app.toast(r.text);
    } catch (e) { app.toast(why(e)); } finally { b.disabled = false; }
  }
  function screen(name) {
    app.show('files');
    if (name === 'desktop') app.files.desktop();
    else if (name === 'recent') tab('shelf');
    else if (name === 'send_to_pc') {
      if (local()) app.toast('Эта кнопка — для телефона: на самом ПК отправлять на ПК не нужно.');
      else $('hubPick').click();
    }
  }
  function tab(name) {
    document.querySelector(`#fileTabs button[data-tab="${name}"]`)?.click();
  }

  $('hubPick').onchange = () => { upload($('hubPick').files); $('hubPick').value = ''; };
  $('hubSend').onclick = () => $('hubPick').click();
  // «Отправить файл на ПК» — только на другом устройстве; в окне на самом ПК файлы отправляют на телефон из проводника.
  const sendButton = () => { $('hubSend').hidden = local(); };
  return { fileCards, poll: () => { sendButton(); return poll(); }, history, quickButtons, upload };
};

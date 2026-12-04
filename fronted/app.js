(() => {
  const $ = (id) => document.getElementById(id);
  const MAX_SEC = 120;
  const MIMES = ['audio/webm;codecs=opus', 'audio/webm', 'audio/mp4', 'audio/ogg;codecs=opus', 'audio/ogg'];
  const EXT = { 'audio/webm': 'webm', 'audio/ogg': 'ogg', 'audio/mp4': 'mp4', 'audio/wav': 'wav' };

  const store = {
    get: (k, d = '') => { try { return localStorage.getItem(k) ?? d; } catch { return d; } },
    set: (k, v) => { try { localStorage.setItem(k, v); } catch {} },
  };
  const S = { recorder: null, stream: null, chunks: [], t0: 0, tick: null, busy: false, tts: store.get('tts', '1') === '1' };

  // Озвучка на этом устройстве. since — когда запрошена самая ранняя фраза в очереди (0 — очередь пуста);
  // mutedAt — когда нажали «стоп».
  const synth = window.speechSynthesis;
  const voice = { rate: Number(store.get('ttsRate')) || 1.4, since: 0, mutedAt: -1, seenStop: null, watching: false };
  const pause = (ms) => new Promise((done) => setTimeout(done, ms));
  const clearQueue = () => { synth?.cancel(); voice.since = 0; };

  // Если адрес не задан, считаем, что страницу отдал сам сервер.
  const serverUrl = () => store.get('serverUrl') || (location.protocol.startsWith('http') ? location.origin : '');

  const newId = () => (crypto.randomUUID ? crypto.randomUUID() : String(Date.now()) + Math.random().toString(16).slice(2)).replaceAll('-', '');
  let chatId = store.get('session_id');
  const setChat = (id) => { chatId = id; store.set('session_id', id); };
  // Черновик — новый пустой чат, как Chats.java: id придуман здесь, на компьютере чат появится с первым сообщением.
  // Пока он черновик, то, что сервер его не знает, не повод переключаться на другой.
  let draft = store.get('draft') === '1';
  const setDraft = (on) => { draft = on; store.set('draft', on ? '1' : '0'); };
  const sessionId = () => { if (!chatId) { setChat(newId()); setDraft(true); } return chatId; };

  function setStatus(text, state) {
    $('statusText').textContent = text;
    document.body.dataset.state = state;
    $('rec').setAttribute('aria-label', state === 'rec' ? 'Остановить запись' : 'Начать запись');
    setOrb();
  }

  // Сфера показывает только то, что известно: связь, запись, ожидание ответа, задачи и кнопки чата.
  let orbError = 0;
  function setOrb() {
    const body = document.body;
    let look = 'idle';
    if (body.dataset.link === 'off') look = 'offline';
    else if (body.dataset.state === 'rec') look = 'listening';
    else if (body.dataset.state === 'busy') look = 'thinking';
    else if (state) {
      const tasks = state.chat === chatId ? state.tasks || [] : [];
      const asks = state.chat === chatId && (state.messages || []).some((m) => m.confirm?.length);
      if (asks || tasks.some((t) => ['waiting_confirmation', 'waiting_input'].includes(t.status))) look = 'confirm';
      else if (tasks.some((t) => ['planning', 'running'].includes(t.status))) look = 'executing';
    }
    if (Date.now() < orbError) look = 'error';
    if (body.dataset.orb !== look) body.dataset.orb = look;
  }
  function flashError() {
    orbError = Date.now() + 1600; // коротко, затем — настоящее состояние
    setOrb();
    setTimeout(setOrb, 1700);
  }
  const ready = () => { S.busy = false; $('sendBtn').disabled = false; setStatus('Готов', 'idle'); };

  function addMsg(kind, text, audioSrc, formatted) {
    $('empty')?.remove();
    $('oldChats')?.remove();
    const el = document.createElement('div');
    el.className = 'msg ' + kind;
    if (kind === 'user') el.setAttribute('aria-label', 'Вы');
    if (formatted) Markup.render(el, text);
    else el.textContent = text;
    if (formatted) el.classList.add('md');
    if (audioSrc) {
      const a = document.createElement('audio');
      a.controls = true; a.src = audioSrc;
      el.append(a);
      a.play().catch(() => {});
    }
    $('feed').append(el);
    if (!bulk) el.scrollIntoView({ block: 'end', behavior: 'smooth' });
    return el;
  }
  // Ошибки не хранятся на сервере и переживают перерисовку ленты.
  const errors = [];
  let bulk = false; // лента перерисовывается целиком: прокрутку решает renderFeed
  const err = (t) => { errors.push(t); addMsg('err', t); flashError(); if (document.body.dataset.view !== 'chat') toast(t); };
  let toastTimer = null;
  function toast(text) {
    $('toast').textContent = text;
    $('toast').hidden = false;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => { $('toast').hidden = true; }, 7000);
  }

  // Разделы
  const TITLES = { home: 'J.a.r.v.i.s.', files: 'Файлы', chat: 'Чат', tasks: 'Задачи', memory: 'Память', integrations: 'Интеграции', studio: 'Материалы' };
  const TAB_TITLES = { reminders: 'Задачи', automations: 'Автоматизации', inbox: 'Уведомления' };
  const wide = matchMedia('(min-width: 721px)');
  // В рельсе у «Задач» три пункта (вкладки раздела), в нижнем меню — один.
  function markNav() {
    const view = document.body.dataset.view;
    const tab = view === 'tasks' ? auto.current() : '';
    if (view === 'tasks') $('title').textContent = TAB_TITLES[tab] || TITLES.tasks;
    document.querySelectorAll('#menu button[data-view]').forEach((b) => {
      const own = !b.dataset.tab || (wide.matches ? b.dataset.tab === tab : b.dataset.tab === 'reminders');
      const on = b.dataset.view === view && own;
      if (on) b.setAttribute('aria-current', 'page');
      else b.removeAttribute('aria-current');
    });
  }
  function show(view) {
    document.body.dataset.view = view;
    $('title').textContent = TITLES[view];
    markNav();
    if (view === 'files' && state) files.open();
    if (view === 'memory') memory.open();
    if (view === 'integrations') integrations.open();
    else integrations.close();
    if (view === 'tasks') auto.open();
    if (view === 'studio') studio.open();
    if (view === 'chat' && !$('oldChats')) $('feed').lastElementChild?.scrollIntoView({ block: 'end' });
  }
  document.querySelectorAll('#menu button[data-view]').forEach((b) => {
    b.onclick = () => { show(b.dataset.view); if (b.dataset.tab) auto.tab(b.dataset.tab); };
  });
  wide.addEventListener?.('change', () => markNav());

  function pickMime() {
    if (!window.MediaRecorder) return null;
    return MIMES.find((m) => MediaRecorder.isTypeSupported(m)) || '';
  }

  async function start() {
    askNotifications();
    if (!window.isSecureContext || !navigator.mediaDevices?.getUserMedia || !window.MediaRecorder) {
      return err('Запись недоступна: браузер не поддерживает MediaRecorder или страница открыта не по HTTPS. Откройте приложение через localhost или HTTPS-туннель.');
    }
    if (!serverUrl() || !store.get('apiKey')) { openSettings(); return err('Сначала укажите API Key в настройках.'); }
    clearQueue();
    try { synth?.speak(new SpeechSynthesisUtterance('')); } catch {} // разблокировка озвучки на iOS
    try {
      S.stream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true } });
    } catch (e) {
      const m = { NotAllowedError: 'Доступ к микрофону запрещён. Разрешите его в настройках сайта в браузере и повторите.', NotFoundError: 'Микрофон не найден. Подключите устройство записи.', NotReadableError: 'Микрофон занят другим приложением. Закройте его и повторите.' };
      return err(m[e.name] || 'Не удалось включить микрофон: ' + e.message);
    }
    const mime = pickMime();
    try { S.recorder = new MediaRecorder(S.stream, mime ? { mimeType: mime } : undefined); }
    catch (e) { S.stream.getTracks().forEach((t) => t.stop()); return err('Не удалось начать запись: ' + e.message); }
    S.chunks = [];
    S.recorder.ondataavailable = (e) => e.data.size && S.chunks.push(e.data);
    S.recorder.onstop = onStop;
    S.recorder.start();
    S.t0 = Date.now();
    $('timer').hidden = false; $('timer').textContent = '0:00';
    setStatus('Запись...', 'rec');
    S.tick = setInterval(() => {
      const s = Math.floor((Date.now() - S.t0) / 1000);
      $('timer').textContent = Math.floor(s / 60) + ':' + String(s % 60).padStart(2, '0');
      if (s >= MAX_SEC) stop();
    }, 250);
  }

  function stop() { if (S.recorder?.state === 'recording') S.recorder.stop(); }

  async function onStop() {
    clearInterval(S.tick);
    $('timer').hidden = true;
    S.stream.getTracks().forEach((t) => t.stop());
    const type = (S.recorder.mimeType || 'audio/webm').split(';')[0];
    const blob = new Blob(S.chunks, { type });
    if (Date.now() - S.t0 < 600 || blob.size < 1000) { ready(); return err('Запись слишком короткая. Держите микрофон включённым, пока говорите.'); }
    const { ids = [], wait } = vision.pending();
    if (wait) { ready(); return toast(wait); }
    S.busy = true;
    $('sendBtn').disabled = true;
    setStatus('Отправка на сервер...', 'busy');
    const asked = performance.now();
    try {
      const { status, data } = await send(blob, EXT[type] || 'webm', ids);
      if (status !== 200) throw { status, detail: data?.detail };
      if (ids.length && data.transcript) vision.sent(); // не расслышали — вложения остаются для следующей фразы
      await showReply(data, asked);
      if (!data.transcript) err(data.reply_text);
    } catch (e) { err(explain(e)); }
    ready();
  }

  async function showReply(data, asked) {
    errors.length = 0;
    speak(data.reply_text, asked);
    await sync(true);
  }

  // Текстовый запрос: та же история (session_id), что и у голоса.
  async function sendText() {
    const box = $('text');
    const message = box.value.trim();
    if (!message || S.busy || S.recorder?.state === 'recording') {
      if (!message && !S.busy && vision.pending().ids?.length) toast('Напишите вопрос к изображению.');
      return;
    }
    if (!serverUrl() || !store.get('apiKey')) { openSettings(); return err('Сначала укажите API Key в настройках.'); }
    const { ids = [], wait } = vision.pending();
    if (wait) return toast(wait);
    askNotifications();
    clearQueue();
    const asked = performance.now();
    S.busy = true;
    $('sendBtn').disabled = true;
    addMsg('user', message);
    box.value = ''; box.style.height = '';
    setStatus('Ассистент думает...', 'busy');
    try {
      // Изображения — только вместе с этим сообщением; без них — прежний /api/chat (старые серверы).
      const r = await api(ids.length ? '/api/vision/chat' : '/api/chat', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(ids.length ? { message, session_id: sessionId(), attachments: ids } : { message, session_id: sessionId() }),
        signal: AbortSignal.timeout(180000),
      });
      if (ids.length) { vision.sent(); $('text').placeholder = 'Напишите Jarvis…'; }
      await showReply(await r.json(), asked);
    } catch (e) {
      err(explain(e.status ? e : e.name === 'TimeoutError' ? { timeout: true } : { network: true }));
      if (!box.value) box.value = message;
    }
    ready();
  }

  // Синхронизация: чаты, сообщения, напоминания и права приходят с сервера.
  const REPEATS = { daily: 'каждый день', weekdays: 'по будням', weekly: 'раз в неделю' };
  let shownFeed = '';
  let state = null;
  let syncing = false;
  let syncTurn = 0;
  let syncShown = 0;

  async function sync(force) {
    if (!serverUrl() || !store.get('apiKey')) return link('Нужен ключ', 'Укажите API Key в настройках.');
    if (syncing && !force) return;
    syncing = true;
    try {
      const asked = chatId;
      const turn = ++syncTurn;
      const data = await (await api('/api/state?chat=' + encodeURIComponent(asked), { signal: AbortSignal.timeout(15000) })).json();
      link();
      noticeStop(data.speech);
      // Пока ждали, переключили чат или пришёл ответ на более поздний запрос.
      if (asked !== chatId || turn < syncShown) return;
      syncShown = turn;
      state = data;
      // Незнакомый серверу id — это новый чат без сообщений либо удалённый на другом устройстве.
      const known = data.chats.some((c) => c.id === chatId);
      if (known) setDraft(false);
      else if (!draft && data.chat) setChat(data.chat);
      else if (!draft) { setChat(newId()); setDraft(true); } // чатов не осталось
      renderChats();
      renderFeed(force);
      setOrb();
      remind(data.reminders.due);
      showAlerts(data.alerts);
      renderRights();
      vision.render();
      renderHome();
      renderTasks();
      auto.sync(data.proactive);
      renderShelf();
      renderQuick();
      hub.poll(); // «Получен файл» — только в окне на этом ПК
      if (document.body.dataset.view === 'files') files.refresh();
    } catch (e) {
      const same = serverUrl() === location.origin; // страницу отдал сам ассистент
      const why = !e.status && same ? 'Проверьте, что ассистент на компьютере запущен.' : explain(e.status ? e : { network: true });
      if (e.status === 401) link('Неверный ключ', 'Проверьте API Key в настройках.');
      else link(e.status ? 'Сервер ответил ошибкой' : 'Нет связи', why);
      if (force) err(explain(e.status ? e : { network: true }));
    } finally { syncing = false; }
  }

  // Связь: точка в шапке и карточка с «Повторить». Без аргументов — связь есть.
  let lost = null;
  function link(title = '', text = '') {
    document.body.dataset.link = title ? 'off' : 'on';
    $('linkText').textContent = title || 'Компьютер в сети';
    $('railLink').title = $('linkText').textContent;
    $('railLink').setAttribute('aria-label', 'Связь: ' + $('linkText').textContent);
    setOrb();
    $('metrics').hidden = Boolean(title);
    if (title) $('jarvis').textContent = '';
    $('offline').hidden = !title;
    if (lost === title + text) return;
    lost = title + text;
    $('offlineTitle').textContent = title;
    $('offlineText').textContent = text;
  }
  $('retry').onclick = async () => {
    if (!store.get('apiKey')) return openSettings();
    $('retry').disabled = true;
    $('retry').textContent = 'Проверяю…';
    await sync();
    $('retry').disabled = false;
    $('retry').textContent = 'Повторить';
  };

  function renderHome() {
    $('jarvis').textContent = '«Джарвис»: ' + state.jarvis;
    for (const name of ['cpu', 'ram', 'disk']) {
      const value = state.system?.[name + '_percent'];
      $(name).textContent = value == null ? '—' : Math.round(value) + '%';
      $(name + 'Bar').value = value ?? 0;
    }
    control.render(state);
  }

  const card = (icon, name, note, ...buttons) => {
    const box = document.createElement('div');
    const what = document.createElement('div');
    box.className = 'card item';
    what.className = 'what';
    for (const [kind, text] of [['name', name], ['muted', note]]) {
      const line = document.createElement('div');
      line.className = kind;
      line.textContent = text;
      what.append(line);
    }
    box.append(Icons.make(icon), what, ...buttons);
    return box;
  };
  const heading = (text) => Object.assign(document.createElement('h2'), { textContent: text });
  const emptyNote = (text) => Object.assign(document.createElement('p'), { className: 'empty', textContent: text });

  // Перерисовка только при переменах: иначе кнопка пропадала бы из-под курсора.
  const shown = {};
  function changed(name, data) {
    const signature = JSON.stringify(data);
    if (shown[name] === signature) return false;
    shown[name] = signature;
    return true;
  }

  // {время, день}: «23:00», «сегодня»; у напоминания без отметки времени — его собственная надпись.
  function moment(r) {
    if (!r.at) return [r.due, ''];
    const at = new Date(r.at * 1000);
    const day = (shift) => { const d = new Date(); d.setDate(d.getDate() + shift); return d.toDateString(); };
    const near = ['сегодня', 'завтра'].find((_, i) => day(i) === at.toDateString());
    const full = at.toLocaleDateString('ru-RU', { day: '2-digit', month: '2-digit', ...(at.getFullYear() === new Date().getFullYear() ? {} : { year: 'numeric' }) });
    return [at.toLocaleTimeString('ru-RU', { hour: '2-digit', minute: '2-digit' }), near || full];
  }

  // Начало фразы в чат; отправляет её только сам пользователь. Набранное не теряется.
  function compose(text) {
    show('chat');
    const box = $('text');
    if (!box.value.trim() || box.value.startsWith('Перенеси напоминание «')) box.value = text;
    else toast('В чате уже набрано сообщение. Отправьте или сотрите его.');
    box.focus();
  }

  function renderTasks() {
    const { due, upcoming = [] } = state.reminders;
    if (!changed('tasks', [due, upcoming, new Date().toDateString()])) return;
    const send = async (control, path) => {
      control.disabled = true;
      try { await api(path, { method: 'POST' }); await sync(true); }
      catch (e) { err(explain(e.status ? e : { network: true })); }
      control.disabled = false;
    };
    const cancel = (r, label) => {
      const b = button(label, () => {
        const whole = r.repeat ? 'Отменить все повторы напоминания?' : 'Отменить напоминание?';
        // Прежний сервер отмены не знает: разовое снимается через «готово».
        if (window.confirm(`${whole}\n${r.text}`)) send(b, `/api/reminders/${r.id}/${r.repeat ? 'cancel' : 'done'}`);
      });
      return b;
    };
    const row = (r, isDue) => {
      const [time, day] = moment(r);
      const when = Object.assign(document.createElement('span'), { className: 'when', textContent: isDue ? 'Пора' : `${day} ${time}`.trim() });
      const control = isDue ? button('Готово', () => send(control, `/api/reminders/${r.id}/done`)) : cancel(r, 'Отменить');
      const box = card('clock', r.text, REPEATS[r.repeat] || '', when, control);
      box.classList.toggle('due', isDue);
      return box;
    };
    const seen = new Set();
    const next = upcoming.filter((r) => !r.series || (!seen.has(r.series) && seen.add(r.series)));
    const parts = [];
    if (next.length) parts.push(nextTask(next[0], cancel));
    const rows = [...due.map((r) => row(r, true)), ...next.map((r) => row(r, false))];
    if (rows.length) {
      rows[0].classList.add('first');
      rows.at(-1).classList.add('last');
      parts.push(heading('Расписание'), ...rows);
    } else parts.push(emptyNote('Напоминаний нет. Попросите Jarvis напомнить о чём-нибудь.'));
    const add = button('Добавить голосом', () => $('talk').click());
    add.classList.add('primary');
    add.prepend(Icons.make('mic'));
    $('tasks').replaceChildren(...parts, add);
  }

  function nextTask(r, cancel) {
    const make = (tag, text, className = '') => Object.assign(document.createElement(tag), { textContent: text, className });
    const [time, day] = moment(r);
    const box = make('div', '', 'card next');
    const what = make('div', '', 'what');
    what.append(make('small', 'Следующая'), make('b', r.text));
    if (REPEATS[r.repeat]) what.append(make('small', REPEATS[r.repeat]));
    const at = make('div', '', 'at');
    at.append(make('b', time), make('small', day));
    const acts = make('div', '', 'acts');
    const off = cancel(r, 'Отменить задачу');
    off.classList.add('danger');
    acts.append(button('Изменить время', () => compose(`Перенеси напоминание «${r.text}» на `)), off);
    box.append(what, at, acts);
    return box;
  }

  const fileSize = (n) => (n < 1024 ? `${n} Б` : n < 1048576 ? `${Math.round(n / 1024)} КБ` : `${(n / 1048576).toFixed(1).replace('.', ',')} МБ`);

  function renderShelf() {
    const list = state.shelf || []; // у прежнего сервера списка нет
    if (!changed('shelf', [list, state.pc_control, state.permissions.files, state.local])) return;
    if (!state.pc_control || !state.permissions.files) {
      return $('shelf').replaceChildren(emptyNote(state.pc_control
        ? 'Разрешение «Файлы» выключено в настройках.' : 'Файлы работают только с управлением ПК.'));
    }
    if (!list.length) return $('shelf').replaceChildren(emptyNote('Недавних файлов нет.'));
    $('shelf').replaceChildren(...list.map((file) => {
      const about = `${fileSize(file.size)} · ${file.folder}`;
      if (state.local) {
        const act = (label, what) => files.small(label, async () => {
          try { await files.post(`/api/shelf/${file.id}/${what}`, {}); } catch (e) { toast(files.why(e)); }
        });
        return card('file', file.name, about, act('Открыть', 'open'), act('Показать в папке', 'reveal'));
      }
      const save = button('Скачать', async () => {
        save.disabled = true;
        try { await saveFile(await (await api(`/api/shelf/${file.id}/link`, { method: 'POST' })).json()); }
        catch (e) { err(explain(e.status ? e : { network: true })); }
        save.disabled = false;
      });
      return card('file', file.name, about, ...(file.sendable ? [save] : []));
    }));
  }

  function renderChats() {
    $('chatTitle').textContent = state.chats.find((c) => c.id === chatId)?.title || (chatId?.startsWith('auto-') ? 'Ход автоматизации' : 'Новый чат');
    renderChatList();
  }

  // Панель чатов: только то, что пришло с сервера (название и время последнего изменения). Поиск — по названиям.
  const chatTime = (s) => {
    const at = new Date(s * 1000);
    return at.toDateString() === new Date().toDateString()
      ? at.toLocaleTimeString('ru-RU', { hour: '2-digit', minute: '2-digit' })
      : at.toLocaleDateString('ru-RU', { day: 'numeric', month: 'short' });
  };
  function renderChatList() {
    if (!state) return;
    const query = $('chatFind').value.trim().toLowerCase();
    const all = [...state.chats].sort((a, b) => b.updated - a.updated);
    const list = all.filter((c) => !query || c.title.toLowerCase().includes(query));
    const limit = state.max_chats || 3;
    const note = all.length >= limit ? `Хранится ${limit} чатов: с первым сообщением нового самый давний удалится.` : '';
    if (!changed('chatList', [list.map((c) => [c.id, c.title, chatTime(c.updated)]), chatId, query, note])) return;
    $('chatLimit').textContent = note;
    $('chatLimit').hidden = !note;
    if (!list.length) {
      return $('chatList').replaceChildren(emptyNote(query ? 'Чатов с таким названием нет.' : 'Чатов пока нет. Новый появится с первым сообщением.'));
    }
    $('chatList').replaceChildren(...list.map((chat) => {
      const row = document.createElement('div');
      row.className = 'chat-item';
      row.setAttribute('role', 'listitem');
      if (chat.id === chatId && !draft) row.setAttribute('aria-current', 'true');
      const open = button('', () => { show('chat'); openChat(chat.id); });
      open.className = 'open';
      const words = document.createElement('span');
      words.append(Object.assign(document.createElement('b'), { textContent: chat.title }),
        Object.assign(document.createElement('small'), { textContent: chatTime(chat.updated) }));
      open.append(document.createElement('i'), words);
      open.setAttribute('aria-label', `Открыть чат «${chat.title}»`);
      const remove = button('', () => deleteChat(chat, remove));
      remove.className = 'del';
      remove.append(Icons.make('trash'));
      remove.setAttribute('aria-label', `Удалить чат «${chat.title}»`);
      remove.title = 'Удалить чат';
      row.append(open, remove);
      return row;
    }));
  }

  const occupied = () => S.busy || S.recorder?.state === 'recording';

  // Кнопка с часами: сразу пустой чат, ниже — прежние. На компьютере пока ничего не создаётся.
  function newChat() {
    if (occupied()) return;
    vision.reset();
    if (!draft) { setChat(newId()); setDraft(true); }
    errors.length = 0;
    show('chat');
    if (state) { renderChats(); renderFeed(true); }
    $('feed').scrollTop = 0;
    $('text').focus({ preventScroll: true });
    sync(true);
  }

  function openChat(id) {
    if (occupied()) return;
    if (id !== chatId) vision.reset();
    setChat(id);
    setDraft(false);
    errors.length = 0;
    sync(true);
  }

  async function deleteChat(chat, control) {
    if (occupied()) return;
    if (!window.confirm(`Удалить чат?\n\n«${chat.title}» и вся переписка в нём пропадут на компьютере и на телефоне. Вернуть будет нельзя.`)) return;
    control.disabled = true;
    try { await api('/api/chats/' + encodeURIComponent(chat.id), { method: 'DELETE', signal: AbortSignal.timeout(15000) }); }
    catch (e) { toast(explain(e.status ? e : { network: true })); }
    control.disabled = false;
    await sync(true);
  }

  function oldChats() {
    const old = state.chats.filter((c) => c.id !== chatId).sort((a, b) => b.updated - a.updated);
    const box = document.createElement('div');
    box.id = 'oldChats';
    box.append(heading(old.length ? 'Прежние чаты' : 'Прежних чатов нет'));
    const limit = state.max_chats || 3; // прежний сервер числа не сообщает и хранит три чата
    if (state.chats.length >= limit) {
      box.append(Object.assign(document.createElement('p'), { className: 'warn',
        textContent: `Хранится ${limit} чатов: с первым сообщением нового самый давний удалится.` }));
    }
    for (const chat of old) {
      const when = new Date(chat.updated * 1000).toLocaleString('ru-RU', { dateStyle: 'short', timeStyle: 'short' });
      const remove = button('', () => deleteChat(chat, remove));
      remove.append(Icons.make('trash'));
      remove.setAttribute('aria-label', `Удалить чат «${chat.title}»`);
      remove.title = 'Удалить чат';
      const row = card('chat', chat.title, when, remove);
      const into = row.querySelector('.what');
      into.classList.add('into');
      into.setAttribute('role', 'button');
      into.tabIndex = 0;
      into.onclick = () => openChat(chat.id);
      into.onkeydown = (e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); openChat(chat.id); } };
      box.append(row);
    }
    return box;
  }

  // Карточка нагрузки: цифры только из самого ответа, те же правила, что в Load.java.
  function loadOf(text) {
    const row = (name) => new RegExp(`^[\\s*•-]*${name}[\\s*:—–-]*(?:загрузка|занято)?[\\s*:—–-]*(\\d{1,3})(?:[.,]\\d+)?\\s?%`, 'imu');
    const found = ['(?:процессор|cpu|цп)', '(?:оперативная память|память|ram|озу)', 'диск'].map((name) => Number(row(name).exec(text)?.[1] ?? NaN));
    return found.every((n) => n <= 100) ? found : null;
  }
  function loadCard(values) {
    const box = document.createElement('div');
    box.className = 'card load';
    ['Процессор', 'Память', 'Диск'].forEach((name, i) => {
      const line = document.createElement('div');
      line.append(Object.assign(document.createElement('span'), { textContent: name }),
        Object.assign(document.createElement('b'), { textContent: values[i] + '%' }));
      box.append(line);
    });
    return box;
  }

  function renderFeed(force) {
    if (S.busy && !force) return;
    const messages = state.chat === chatId ? state.messages : [];
    const due = state.reminders.due;
    const tasks = state.chat === chatId ? state.tasks || [] : [];
    const signature = JSON.stringify([chatId, messages, due, errors, draft && state.chats, tasks]);
    if (signature === shownFeed && !force) return;
    const opened = !shownFeed.startsWith(JSON.stringify([chatId]).slice(0, -1)); // другой чат
    shownFeed = signature;
    const feed = $('feed');
    const top = feed.scrollTop;
    const atEnd = feed.scrollHeight - top - feed.clientHeight < 80; // читали последнее — остаёмся у последнего
    bulk = true;
    feed.replaceChildren();
    for (const m of messages) {
      const box = addMsg(m.role === 'user' ? 'user' : 'bot', m.text, null, m.role !== 'user');
      const load = m.role === 'user' ? null : loadOf(m.text);
      if (load) box.append(loadCard(load));
      if (m.images?.length) vision.thumbs(m.images, box);
      if (m.search?.items?.length) box.append(searchCards(m.search));
      (m.confirm || []).forEach((item) => askConfirm(item, box));
      (m.files || []).forEach((file) => offerFile(file, box));
      if (m.studio?.length) box.append(studio.cards(m.studio)); // созданные материалы (server/STUDIO.md)
    }
    const job = jobs.render(tasks, messages); // карточка сложной задачи — под её сообщениями
    if (job) { $('empty')?.remove(); $('feed').append(job); }
    for (const r of due) {
      const again = REPEATS[r.repeat] ? `, ${REPEATS[r.repeat]}` : ''; // у прежнего сервера поля нет
      const box = addMsg('bot', `Напоминание (${r.due}${again}): ${r.text}`);
      box.classList.add('reminder');
      const done = button('Готово', async () => {
        done.disabled = true;
        try { await api(`/api/reminders/${r.id}/done`, { method: 'POST' }); await sync(true); }
        catch { done.disabled = false; }
      });
      box.append(document.createElement('br'), done);
    }
    errors.forEach((t) => addMsg('err', t));
    if (!feed.children.length || draft) feed.append(welcome());
    if (draft) feed.append(oldChats());
    bulk = false;
    if (draft) feed.scrollTop = top;
    else if (force || opened || atEnd) feed.scrollTop = feed.scrollHeight;
    else feed.scrollTop = top; // фоновое обновление не уводит от того, что читают
  }

  // Быстрые действия: открывают раздел или вписывают начало фразы; отправляет её только сам пользователь.
  const QUICK = [
    ['globe', 'Исследование', 'Найти и разобрать информацию', () => compose('Найди и кратко разбери: ')],
    ['monitor', 'Управление ПК', 'Программы, окна, громкость, файлы', () => compose('На компьютере ')],
    ['bolt', 'Автоматизации', 'Работа по расписанию и событию', () => { show('tasks'); auto.tab('automations'); }],
    ['tasks', 'Мои задачи', 'Напоминания и расписание', () => { show('tasks'); auto.tab('reminders'); }],
  ];
  function quickCards() {
    return QUICK.map(([icon, title, note, run]) => {
      const b = document.createElement('button');
      b.type = 'button';
      b.className = 'qcard';
      const words = document.createElement('span');
      words.append(Object.assign(document.createElement('b'), { textContent: title }),
        Object.assign(document.createElement('small'), { textContent: note }));
      b.append(Icons.make(icon), words);
      b.onclick = run;
      return b;
    });
  }
  $('quick').replaceChildren(...quickCards());
  // Свои быстрые кнопки пользователя (вкладка «Память» → «Профиль») — первыми, перед встроенными.
  function renderQuick() {
    if (!changed('quick', [state.quick || []])) return;
    $('quick').replaceChildren(...hub.quickButtons(), ...quickCards());
  }
  // Приветствие пустого чата: один элемент со своей сферой, вставляется заново при перерисовке ленты.
  let greeting = null;
  function welcome() {
    if (!greeting) {
      greeting = document.createElement('div');
      greeting.id = 'empty';
      greeting.className = 'welcome';
      const orb = document.createElement('div');
      orb.className = 'welcome-orb';
      const quick = document.createElement('div');
      quick.className = 'quick';
      quick.append(...quickCards());
      greeting.append(orb, Object.assign(document.createElement('h2'), { className: 'greet', textContent: 'Чем могу помочь?' }),
        Object.assign(document.createElement('p'), { className: 'muted', textContent: 'Напишите сообщение или нажмите на микрофон.' }), quick);
      JarvisOrb.welcomeOrb(orb);
    }
    return greeting;
  }

  // Каждое напоминание озвучивается на устройстве один раз.
  const spoken = new Set(store.get('spoken').split(',').filter(Boolean));
  function askNotifications() {
    if (window.Notification?.permission === 'default') Notification.requestPermission();
  }
  function remind(due) {
    for (const r of due.filter((x) => !spoken.has(`${x.id}@${x.at}`))) {
      spoken.add(`${r.id}@${r.at}`);
      store.set('spoken', [...spoken].slice(-50).join(','));
      try { if (window.Notification?.permission === 'granted') new Notification('Напоминание', { body: r.text }); } catch {}
      if (!talk.quiet) speak('Напоминание. ' + r.text); // микрофон принял бы это за слова пользователя
    }
  }

  // Сработавшие триггеры. Голосом их говорит компьютер, здесь — только уведомление, каждое один раз.
  function showAlerts(list) {
    if (!list) return; // прежний сервер
    const seen = Number(store.get('alertSeen', '-1'));
    const newest = Math.max(seen, 0, ...list.map((a) => a.id));
    if (newest !== seen) store.set('alertSeen', String(newest));
    if (seen < 0) return; // первый запуск: прежнее не показываем
    const fresh = list.filter((a) => a.id > seen);
    for (const a of fresh) {
      try { if (window.Notification?.permission === 'granted') new Notification('Триггер', { body: a.text }); } catch {}
    }
    if (fresh.length) toast(fresh.map((a) => a.text).join('\n'));
  }

  // Права на ПК и сведения для телефона.
  function renderRights() {
    $('rights').replaceChildren(...Object.entries(state.permission_titles).map(([key, title]) => {
      const label = document.createElement('label');
      label.className = 'inline';
      const box = document.createElement('input');
      box.type = 'checkbox';
      box.checked = state.permissions[key];
      box.onchange = async () => {
        try {
          state.permissions = await (await api('/api/permissions', {
            method: 'PUT', headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ [key]: box.checked }),
          })).json();
        } catch (e) {
          box.checked = !box.checked;
          // 400 — отказ сервера (например, экран включается только на самом ПК): его текст и показываем.
          err(e.status === 400 && e.detail ? e.detail : explain(e.status ? e : { network: true }));
        }
      };
      label.append(box, title);
      return label;
    }));
    renderAutonomy();
    const t = state.tunnel;
    $('info').textContent = [
      '«Джарвис»: ' + state.jarvis,
      t.enabled ? 'Туннель: ' + (t.url || 'запускается') : 'Автотуннель выключен (TUNNEL=1 в .env)',
      t.gist_id ? 'ID для телефона: ' + t.gist_id : '',
      t.error,
    ].filter(Boolean).join('\n');
  }

  // Опасные действия выполняются только после нажатия кнопки.
  const api = async (path, options = {}) => {
    const r = await fetch(serverUrl().replace(/\/+$/, '') + path, {
      ...options, headers: { 'X-API-Key': store.get('apiKey'), ...options.headers },
    });
    if (!r.ok) throw { status: r.status, detail: (await r.json().catch(() => ({}))).detail };
    return r;
  };

  // Карточки результатов поиска (server/AUTONOMY.md): все сведения — из ответа источника, ссылки не основной интерфейс.
  // more — что делает «Ещё результаты»: в чате — фраза, в голосовых режимах — подсказка сказать её.
  function searchCards(found, more) {
    const box = document.createElement('div');
    box.className = 'results';
    for (const item of found.items) {
      const card = document.createElement('div');
      card.className = 'result';
      if (found.kind === 'youtube' && item.thumbnail?.startsWith('https://')) {
        const img = Object.assign(document.createElement('img'), { src: item.thumbnail, alt: '', loading: 'lazy', referrerPolicy: 'no-referrer' });
        img.onerror = () => img.remove();
        card.append(img);
      }
      const words = document.createElement('div');
      words.className = 'result-words';
      const meta = [item.channel, item.duration, item.published, item.views].filter(Boolean).join(' · ');
      words.append(Object.assign(document.createElement('b'), { textContent: `${item.n}. ${item.title}` }),
        Object.assign(document.createElement('small'), { textContent: meta }));
      if (item.description) words.append(Object.assign(document.createElement('p'), { textContent: item.description }));
      const open = button('Открыть', async () => {
        open.disabled = true;
        try {
          const r = await api('/api/search/open', {
            method: 'POST', headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ chat_id: chatId, search_id: found.search_id, number: item.n }),
          });
          toast((await r.json()).text);
        } catch (e) { err(e.status === 400 && e.detail ? e.detail : explain(e)); }
        open.disabled = false;
      });
      open.classList.add('primary');
      words.append(open);
      card.append(words);
      box.append(card);
    }
    const foot = Object.assign(document.createElement('small'), { className: 'muted', textContent: 'Источник: ' + found.source });
    box.append(foot);
    if (found.more) {
      box.append(button('Ещё результаты', more || (() => { $('text').value = 'Покажи ещё результаты'; sendText(); })));
    }
    return box;
  }

  // Уровень автономности: сколько обычных действий выполняется без кнопки. Меняет только пользователь.
  function renderAutonomy() {
    if (!state.autonomy_levels) return; // прежний сервер
    const select = document.createElement('select');
    for (const [key, title] of Object.entries(state.autonomy_levels)) {
      select.append(Object.assign(document.createElement('option'), { value: key, textContent: title, selected: key === state.autonomy }));
    }
    select.onchange = async () => {
      try {
        state.autonomy = (await (await api('/api/autonomy', {
          method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ level: select.value }),
        })).json()).level;
      } catch (e) { select.value = state.autonomy; err(explain(e)); }
    };
    $('autonomy').replaceChildren(select);
  }

  function button(label, onClick) {
    const b = document.createElement('button');
    b.type = 'button'; b.className = 'btn'; b.textContent = label; b.onclick = onClick;
    return b;
  }

  function askConfirm(item, parent) {
    const box = document.createElement('div');
    box.className = 'ask';
    // Текст целиком: длинный (данные для MCP, письмо) — в прокручиваемом блоке, без обрезки.
    const text = document.createElement('div');
    text.className = item.text.length > 1200 ? 'ask-text long' : 'ask-text';
    text.textContent = item.text;
    if (item.text.length > 1200) text.tabIndex = 0;
    box.append(text);
    const answer = async (approve) => {
      box.querySelectorAll('button').forEach((b) => { b.disabled = true; });
      try {
        await api('/api/confirm', {
          method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ id: item.id, approve }),
        });
      } catch (e) { err(explain(e.status ? e : { network: true })); }
      await sync(true);
    };
    const row = document.createElement('div');
    row.className = 'row';
    row.append(button('Отмена', () => answer(false)), button('Разрешить', () => answer(true)));
    box.append(row);
    parent.append(box);
  }

  const saveFile = async (file) => saveBlob(await (await api('/api/files/' + file.id)).blob(), file.name);
  function saveBlob(blob, name) {
    const a = document.createElement('a');
    a.href = URL.createObjectURL(blob);
    a.download = name;
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 60000);
  }

  // Карточка файла (server/FILES.md): имя, размер, вид, «Скачать», на этом ПК — «Открыть на ПК».
  function offerFile(file, parent) {
    parent.append(hub.fileCards([file]));
  }

  function send(blob, ext, ids = []) {
    const base = serverUrl().replace(/\/+$/, '');
    return new Promise((resolve, reject) => {
      const fd = new FormData();
      fd.append('audio', blob, 'voice.' + ext);
      fd.append('session_id', sessionId());
      if (ids.length) fd.append('attachments', ids.join(','));
      const x = new XMLHttpRequest();
      x.open('POST', base + (ids.length ? '/api/vision/voice' : '/api/voice'));
      x.setRequestHeader('X-API-Key', store.get('apiKey'));
      x.timeout = 180000;
      x.upload.onload = () => setStatus('Ассистент думает...', 'busy');
      x.onload = () => { let data = null; try { data = JSON.parse(x.responseText); } catch {} resolve({ status: x.status, data }); };
      x.onerror = () => reject({ network: true });
      x.ontimeout = () => reject({ timeout: true });
      x.send(fd);
    });
  }

  function explain(e) {
    if (e.timeout) return 'Сервер слишком долго не отвечает. Проверьте, что бэкенд запущен, и попробуйте ещё раз.';
    if (e.network) {
      const mixed = location.protocol === 'https:' && /^http:\/\//i.test(serverUrl()) && !/localhost|127\.0\.0\.1/.test(serverUrl());
      return mixed
        ? 'Страница открыта по HTTPS, а сервер — по HTTP, браузер блокирует такой запрос. Используйте HTTPS-адрес сервера (например, туннель).'
        : 'Нет связи с сервером. Проверьте Server URL, что бэкенд и туннель запущены и что на сервере включён CORS.';
    }
    const d = e.detail ? ` Ответ сервера: ${typeof e.detail === 'string' ? e.detail : JSON.stringify(e.detail)}` : '';
    if (e.status === 401) return 'Неверный API Key (401). Откройте «Настройки» и введите значение API_ACCESS_KEY с сервера.' + d;
    if (e.status === 429) return 'Превышен лимит запросов к Gemini API (429). Подождите около минуты и повторите.' + d;
    if (e.status === 400) return 'Сервер не принял запись (400). Попробуйте записать ещё раз, говорите чуть дольше.' + d;
    return `Ошибка сервера (${e.status}). Попробуйте позже или проверьте логи бэкенда.` + d;
  }

  // since — когда запрос отправлен: «стоп», нажатый позже, отменяет и ещё не прозвучавший ответ.
  function speak(text, since = performance.now()) {
    if (!S.tts || !text || !synth || talk.quiet || since <= voice.mutedAt) return;
    const u = new SpeechSynthesisUtterance(Markup.plain(text));
    u.lang = /[а-яё]/i.test(text) ? 'ru-RU' : 'en-US';
    u.rate = voice.rate;
    voice.since = voice.since && (synth.speaking || synth.pending) ? Math.min(voice.since, since) : since;
    synth.speak(u);
    watchStop();
  }

  // Гасит звук и всю очередь на этом устройстве. Текст, запросы и ответы, запрошенные позже, не трогает.
  function silence(at = performance.now()) {
    voice.mutedAt = Math.max(voice.mutedAt, at);
    const hush = () => {
      if (voice.since > voice.mutedAt) return;
      clearQueue();
      synth?.resume(); // иначе после паузы браузер молчал бы и дальше
      document.querySelectorAll('audio').forEach((a) => a.pause());
    };
    hush();
    // Браузер запускает фразы с задержкой: гасим и ту, что успела начаться сразу после отмены.
    setTimeout(hush, 60);
    setTimeout(hush, 300);
  }

  // «Стоп озвучка»: сразу здесь, затем на ПК и на остальных устройствах.
  async function stopSpeech() {
    silence();
    try {
      const r = await api('/api/tts/stop', { method: 'POST', signal: AbortSignal.timeout(5000) });
      voice.seenStop = Math.max(voice.seenStop ?? 0, (await r.json()).stop_id);
    } catch (e) {
      if (!e.status) err('Звук на этом устройстве остановлен, но до компьютера команда не дошла: нет связи.');
    }
  }

  // Скорость речи и «стоп», нажатый на другом устройстве.
  function noticeStop(speech) {
    if (!speech) return; // сервер прежней версии
    if (speech.rate !== voice.rate) { voice.rate = speech.rate; store.set('ttsRate', speech.rate); }
    const known = voice.seenStop;
    voice.seenStop = Math.max(known ?? 0, speech.stop_id);
    if (known !== null && speech.stop_id > known) silence(performance.now() - speech.stopped_ago * 1000);
  }

  // Пока звучит речь, ждём «стоп» с другого устройства, чтобы замолчать сразу, а не при очередном опросе.
  async function watchStop() {
    if (voice.watching) return;
    voice.watching = true;
    try {
      await pause(300); // браузер начинает говорить не сразу
      while (synth.speaking || synth.pending) {
        const r = await api('/api/tts/wait?seen=' + (voice.seenStop ?? 0), { signal: AbortSignal.timeout(10000) });
        noticeStop(await r.json());
        await pause(100);
      }
    } catch {} // нет связи или сервер прежней версии: остаётся обычный опрос
    voice.watching = false;
  }

  const talk = Voice({
    api, explain, sessionId, sync, cards: searchCards, files: (list) => hub.fileCards(list), studio: (list) => studio.cards(list),
    rate: () => voice.rate,
    isLocal: () => state?.local === true,
    began: (since) => { voice.since = since; }, // «стоп» отменяет лишь то, что запрошено до него
    hush: () => silence(),
    barge: () => store.get('barge', '1') === '1',
    followUp: () => state?.voice?.follow_up || 8, // прежний сервер числа не сообщает
    stopSpeech,
  });

  const vision = Vision({ api, explain, button, toast, sessionId, getState: () => state });
  const files = Files({ api, explain, button, card, size: fileSize, toast, saveBlob, getState: () => state,
    onTransfers: () => hub.history() });
  const hub = Hub({ api, explain, button, card, size: fileSize, toast, saveFile, getState: () => state, show, compose, files });
  const profile = ProfileView({ api, explain, button, card, toast, sync });
  const memory = MemoryView({ api, explain, button, card, toast });
  const integrations = IntegrationsView({ api, explain, button, toast });
  $('openInteg').onclick = () => { $('dlg').close(); show('integrations'); };
  const jobs = TaskCard({ api, button, explain, err, sync, research: (r) => studio.progress(r) });
  // Служебный чат автоматизации: в списке чатов его нет, но открыть его можно из карточки или уведомления.
  const showChat = (id) => { if (occupied()) return; show('chat'); openChat(id); };
  const studio = StudioView({ api, explain, button, card, size: fileSize, toast, saveFile, getState: () => state, show,
    openChat: (id) => showChat(id), chatId: () => chatId, sync });
  const control = ControlCenter({ api, explain, button, toast, sync });
  const auto = Automations({ api, button, explain, err, toast, openChat: showChat, store, show, marked: () => markNav() });

  // Настройки
  const dlg = $('dlg');
  function openSettings() { $('url').value = serverUrl(); $('key').value = store.get('apiKey'); dlg.showModal(); if (state) { vision.settings(); live.settings(); } }
  $('clock').onclick = newChat;
  $('newChat').onclick = newChat;
  $('chatFind').oninput = renderChatList;
  const side = (on) => { document.body.classList.toggle('side-off', !on); store.set('side', on ? '1' : '0'); };
  side(store.get('side', '1') === '1');
  $('sideHide').onclick = () => { side(false); $('sideShow').focus(); };
  $('sideShow').onclick = () => { side(true); $('chatFind').focus(); };
  $('settingsBtn').onclick = () => { openSettings(); sync(); };
  $('railSettings').onclick = () => { openSettings(); sync(); };
  // Тема — только в этом браузере.
  $('lightTheme').checked = store.get('theme') === 'light';
  $('lightTheme').onchange = (e) => {
    store.set('theme', e.target.checked ? 'light' : 'dark');
    if (e.target.checked) document.documentElement.dataset.theme = 'light';
    else delete document.documentElement.dataset.theme;
    document.querySelector('meta[name=theme-color]').content = e.target.checked ? '#C9D6F7' : '#060B14';
  };
  $('cancelBtn').onclick = () => dlg.close();
  $('showKey').onchange = (e) => { $('key').type = e.target.checked ? 'text' : 'password'; };
  $('resetBtn').onclick = () => { dlg.close(); newChat(); };
  $('form').onsubmit = (e) => {
    e.preventDefault();
    store.set('serverUrl', $('url').value.trim().replace(/\/+$/, ''));
    store.set('apiKey', $('key').value.trim());
    dlg.close();
    sync(true);
  };

  // Озвучка
  const syncTts = () => { $('ttsBtn').setAttribute('aria-pressed', S.tts); $('ttsBtn').textContent = 'Озвучка: ' + (S.tts ? 'вкл' : 'выкл'); };
  $('ttsBtn').onclick = () => { S.tts = !S.tts; store.set('tts', S.tts ? '1' : '0'); if (!S.tts) silence(); syncTts(); };
  syncTts();
  $('barge').checked = store.get('barge', '1') === '1';
  $('barge').onchange = (e) => store.set('barge', e.target.checked ? '1' : '0');
  $('stopTts').onclick = stopSpeech; // работает всегда: и пока идёт ответ, и при выключенной озвучке
  document.addEventListener('keydown', (e) => { if (e.key === 'Escape' && !dlg.open && !talk.active && !live.active) stopSpeech(); });

  $('talk').onclick = () => {
    if (S.busy || S.recorder?.state === 'recording') return;
    if (!serverUrl() || !store.get('apiKey')) { openSettings(); return err('Сначала укажите API Key в настройках.'); }
    if (!state) return toast('Нет связи с ассистентом. Нажмите «Повторить».');
    // Прежний сервер паузы не умеет: фразу услышали бы и окно, и «Джарвис».
    const here = ['localhost', '127.0.0.1'].includes(new URL(serverUrl()).hostname);
    if (state.local === undefined && here && state.permissions.mic) {
      return toast('Перезапустите ассистента: прежняя версия не умеет ставить «Джарвиса» на паузу.');
    }
    store.get('voiceMode') === 'live' ? live.open() : talk.open();
  };
  // Режим выбирает пользователь: Live сам не включается, Standard — по умолчанию.
  const live = Live({ api, explain, button, sync, store, serverUrl, sessionId, cards: searchCards, files: (list) => hub.fileCards(list),
    studio: (list) => studio.cards(list), toast,
    isLocal: () => state?.local === true,
    standard: () => talk.open() });
  $('voiceMode').onclick = () => { talk.close(); store.set('voiceMode', 'live'); live.open(); };
  $('rec').onclick = () => { if (S.busy) return; S.recorder?.state === 'recording' ? stop() : start(); };
  $('sendBtn').onclick = sendText;
  $('text').onkeydown = (e) => {
    if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) { e.preventDefault(); sendText(); }
  };
  $('text').oninput = (e) => { e.target.style.height = 'auto'; e.target.style.height = e.target.scrollHeight + 2 + 'px'; };
  show('home');
  setInterval(sync, 4000);
  sync();
  if (!serverUrl() || !store.get('apiKey')) setStatus('Укажите API Key в «Настройках»', 'idle');
})();

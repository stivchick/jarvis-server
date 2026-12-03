// Автоматизации и уведомления (раздел «Задачи»). Тот же API, что у телефона: /api/automations, /api/notifications,
// /api/proactive. Решает сервер: клиент шлёт поля конфигурации и выбор действия. Создание и изменение — в два шага:
// предпросмотр (что, когда, расход, права) и «Включить» — только после него. Ход сложной задачи запуска — в её
// служебном чате (кнопки подтверждения там же, как у обычных просьб).
// app: api, button, explain, err, toast, openChat, store
const Automations = (app) => {
  const $ = (id) => document.getElementById(id);
  const el = (tag, className, text) => Object.assign(document.createElement(tag), { className: className || '', textContent: text ?? '' });
  const A = { list: [], usage: null, enabled: true, open: '', tab: 'reminders', seen: Number(app.store.get('notifSeen', '-1')), unread: 0, latest: 0, settings: null };
  const why = (e) => (e.status === 404 ? 'Перезапустите ассистента: его версия ещё не умеет этого.'
    : (e.status === 400 || e.status === 409) && e.detail ? String(e.detail) : app.explain(e.status ? e : { network: true }));
  const when = (s) => (s ? new Date(s * 1000).toLocaleString('ru-RU', { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' }) : '—');
  const json = (method, body) => ({ method, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body), signal: AbortSignal.timeout(30000) });
  const call = async (path, options) => (await app.api(path, options || { signal: AbortSignal.timeout(20000) })).json();
  const note = (text) => el('p', 'empty', text);
  const id = () => (crypto.randomUUID ? crypto.randomUUID() : String(Date.now()) + Math.random().toString(16).slice(2));

  // ---------- вкладки раздела ----------
  function tab(name) {
    A.tab = name;
    document.querySelectorAll('#taskTabs [data-tab]').forEach((b) => b.setAttribute('aria-pressed', String(b.dataset.tab === name)));
    $('tasks').hidden = name !== 'reminders';
    $('autoList').hidden = name !== 'automations';
    $('inbox').hidden = name !== 'inbox';
    if (name === 'automations') load();
    if (name === 'inbox') inbox();
    app.marked?.();
  }
  document.querySelectorAll('#taskTabs [data-tab]').forEach((b) => { b.onclick = () => tab(b.dataset.tab); });

  // ---------- список ----------
  async function load() {
    try {
      const data = await call('/api/automations');
      Object.assign(A, { list: data.automations, usage: data.usage, enabled: data.enabled });
      render();
    } catch (e) { $('autoList').replaceChildren(note(why(e)), app.button('Повторить', load)); }
  }

  // Отбор по статусу — только над уже загруженным списком, без запросов.
  const FILTERS = [['', 'Все'], ['active', 'Работают'], ['paused', 'На паузе'], ['attention', 'Требуют внимания']];
  function render() {
    const head = el('div', 'bar');
    const add = app.button('Новая автоматизация', () => form());
    add.classList.add('primary');
    head.append(add, app.button('Общие настройки', settings));
    const parts = [head];
    if (A.list.length > 1) {
      const filters = el('div', 'filters');
      filters.setAttribute('role', 'group');
      filters.setAttribute('aria-label', 'Показать');
      for (const [status, title] of FILTERS) {
        const count = status ? A.list.filter((a) => a.status === status).length : A.list.length;
        if (status && !count) continue;
        const chip = app.button(`${title} · ${count}`, () => { A.filter = status; render(); });
        chip.className = 'chip';
        chip.setAttribute('aria-pressed', String((A.filter || '') === status));
        filters.append(chip);
      }
      parts.push(filters);
    }
    if (!A.enabled) parts.push(el('p', 'card warn', 'Автоматические запуски выключены. Ручной запуск работает; включить — в общих настройках.'));
    if (A.usage) {
      const u = A.usage;
      parts.push(el('p', 'hint', `Сегодня: Gemini ${u.model} из ${u.model_max}, новых задач ${u.tasks} из ${u.tasks_max}, проверок сайтов ${u.web} из ${u.web_max}.`));
    }
    if (!A.list.length) parts.push(note('Автоматизаций нет. Скажите, например: «Каждый понедельник в 9 утра собирай новости по ИИ» или нажмите «Новая автоматизация».'));
    const shown = A.list.filter((a) => !A.filter || a.status === A.filter);
    if (A.list.length && !shown.length) parts.push(note('С таким статусом автоматизаций нет.'));
    for (const a of shown) parts.push(item(a));
    $('autoList').replaceChildren(...parts);
  }

  function item(a) {
    const box = el('div', 'card auto');
    box.dataset.status = a.status;
    const head = el('div', 'taskcard-head');
    head.append(el('b', '', a.title), el('span', 'taskcard-status', a.status_title));
    const top = el('div', 'auto-head');
    top.append(head);
    // Переключатель — та же пауза/включение на сервере; после ответа список перечитывается и показывает его состояние.
    if (['active', 'attention', 'paused'].includes(a.status)) {
      const toggle = el('label', 'switch');
      const box2 = Object.assign(document.createElement('input'), { type: 'checkbox', checked: a.status !== 'paused' });
      box2.setAttribute('role', 'switch');
      box2.setAttribute('aria-label', `Автоматизация «${a.title}» включена`);
      box2.onchange = () => { box2.disabled = true; act(a, box2.checked ? 'resume' : 'pause'); };
      toggle.append(box2);
      top.append(toggle);
    }
    box.append(top, el('p', 'muted', `${a.kind_title} · ${a.when}`));
    if (a.next_at) box.append(el('p', '', 'Следующий запуск: ' + when(a.next_at)));
    if (a.reason) box.append(el('p', 'taskcard-reason', a.reason));
    if (a.running) box.append(el('p', 'taskcard-note', `Идёт запуск: ${a.running.task_status_title || a.running.status_title}`));
    if (a.last) box.append(el('p', 'muted', `Последний итог (${when(a.last.finished)}): ${a.last.result.split('\n')[0]}`));
    if (a.monitor?.errors) box.append(el('p', 'taskcard-reason', `Источник недоступен (${a.monitor.errors} подряд): ${a.monitor.error}`));
    const acts = el('div', 'bar');
    acts.append(app.button(A.open === a.id ? 'Скрыть' : 'Подробнее', () => { A.open = A.open === a.id ? '' : a.id; render(); }));
    if (!['active', 'attention', 'paused'].includes(a.status)) acts.append(app.button('Включить', () => act(a, 'resume')));
    acts.append(app.button('Запустить сейчас', () => act(a, 'run')));
    if (a.chat_id) acts.append(app.button('Открыть ход', () => app.openChat(a.chat_id)));
    box.append(acts);
    if (A.open === a.id) box.append(details(a));
    return box;
  }

  function details(a) {
    const box = el('div', 'auto-details');
    const list = el('dl');
    const add = (name, value) => { if (value) list.append(el('dt', '', name), el('dd', '', value)); };
    add('Что', a.what);
    add('Слова пользователя', a.request !== a.what ? a.request : '');
    add('Когда', a.when + (a.tz !== 'local' ? ` (${a.tz})` : ''));
    add('Пропуски', { skip: 'опоздавший пропускается', grace: 'опоздавший недолго — выполняется', latest: 'выполняется последний из пропущенных' }[a.misfire]);
    add('Срок', a.expires ? 'до ' + when(a.expires) : 'пока не выключите');
    add('Согласие', `${a.consent.by === 'button' ? 'кнопкой в чате' : 'в форме'}, ${when(a.consent.at)}, версия ${a.version}`);
    box.append(list);
    const runs = el('ol', 'auto-runs');
    box.append(el('b', '', 'История запусков'), runs);
    call(`/api/automations/${a.id}`).then((full) => {
      runs.replaceChildren(...(full.runs || []).map((r) => {
        const line = el('li', r.status);
        line.append(el('span', 'when', when(r.created)), el('span', '', ` ${r.status_title}`));
        const text = r.reason || r.result;
        if (text) line.append(el('div', 'muted', text));
        if (['reserved', 'running'].includes(r.status)) line.append(app.button('Отменить запуск', () => cancelRun(r)));
        return line;
      }));
      if (!(full.runs || []).length) runs.replaceChildren(el('li', 'muted', 'Запусков ещё не было.'));
    }).catch((e) => runs.replaceChildren(el('li', 'muted', why(e))));
    const acts = el('div', 'bar');
    const off = app.button('Удалить', () => remove(a));
    off.classList.add('danger');
    acts.append(app.button('Изменить', () => form(a)), off);
    box.append(acts);
    return box;
  }

  async function act(a, action) {
    try {
      const body = action === 'run' ? { request_id: id() } : {};
      const data = await call(`/api/automations/${a.id}/${action}`, json('POST', body));
      if (action === 'run' && data.run?.reason) app.toast(data.run.reason);
      else if (action === 'run') app.toast('Запуск начат. Итог придёт уведомлением.');
    } catch (e) { app.err(why(e)); }
    load();
  }

  async function cancelRun(r) {
    if (!window.confirm('Отменить этот запуск? Уже сделанное не откатывается, начатое действие закончится.')) return;
    try { await call(`/api/automation-runs/${r.id}/cancel`, json('POST', {})); } catch (e) { app.err(why(e)); }
    load();
  }

  async function remove(a) {
    if (!window.confirm(`Удалить автоматизацию «${a.title}»?\nИстория её запусков и служебный чат удалятся; уведомления останутся.`)) return;
    try { await app.api(`/api/automations/${a.id}?version=${a.version}`, { method: 'DELETE' }); } catch (e) { app.err(why(e)); }
    A.open = '';
    load();
  }

  // ---------- форма с предпросмотром ----------
  const FIELDS = `
    <h2 id="autoTitle"></h2>
    <label>Название<input name="title" maxlength="80" placeholder="Например: Новости ИИ"></label>
    <label>Что делать<select name="kind"><option value="task">Сложная задача (Gemini)</option><option value="monitor">Мониторинг без модели</option><option value="digest">Сводка без модели</option></select></label>
    <div data-for="task"><label>Цель<textarea name="goal" rows="2" maxlength="500" placeholder="Собери главные новости об ИИ за неделю"></textarea></label></div>
    <div data-for="monitor">
      <label>Источник<select name="source"><option value="page">Страница</option><option value="search">Новые публикации по запросу</option></select></label>
      <label data-source="page">Адрес<input name="url" type="url" placeholder="https://…"></label>
      <label data-source="search">Запрос<input name="query" maxlength="200"></label>
      <label data-source="page">Условие<select name="mode"><option value="change">Любое заметное изменение</option><option value="below">Число стало ниже</option><option value="above">Число стало выше</option></select></label>
      <label data-number>Слова рядом с числом<input name="anchor" maxlength="60" placeholder="Цена"></label>
      <label data-number>Порог<input name="value" type="number" step="any"></label>
    </div>
    <div data-for="digest"><p class="hint">Части сводки:</p>
      <label class="inline"><input type="checkbox" name="parts" value="reminders" checked> напоминания</label>
      <label class="inline"><input type="checkbox" name="parts" value="pc"> состояние ПК</label>
      <label class="inline"><input type="checkbox" name="parts" value="weather"> погода</label>
      <label>Город<input name="city" maxlength="60"></label></div>
    <label>Когда<select name="type"><option value="schedule">По расписанию</option><option value="once">Один раз</option><option value="event">По событию</option></select></label>
    <div data-type="once"><label>Дата и время<input name="when" type="datetime-local"></label></div>
    <div data-type="schedule">
      <label>Повтор<select name="every"><option value="daily">Каждый день</option><option value="weekdays">По будням</option><option value="weekends">По выходным</option><option value="days">По дням недели</option><option value="monthly">Раз в месяц</option><option value="interval">Через интервал</option></select></label>
      <label data-every="clock">Время<input name="at" type="time" value="09:00"></label>
      <div data-every="days">${['mon', 'tue', 'wed', 'thu', 'fri', 'sat', 'sun'].map((d, i) => `<label class="inline"><input type="checkbox" name="days" value="${d}">${['пн', 'вт', 'ср', 'чт', 'пт', 'сб', 'вс'][i]}</label>`).join('')}</div>
      <label data-every="monthly">Число месяца<input name="day" type="number" min="1" max="31" value="1"></label>
      <label data-every="interval">Каждые, часов<input name="hours" type="number" min="0.5" step="0.5" value="6"></label>
    </div>
    <div data-type="event"><label>Событие<select name="event"><option value="download">Закончилась загрузка файла</option><option value="reminder">Наступило напоминание №</option><option value="task">Завершилась задача №</option></select></label>
      <label>Номер (для напоминания или задачи)<input name="target" maxlength="40"></label></div>
    <label>Действует до (необязательно)<input name="until" type="date"></label>
    <label>Если ПК был выключен<select name="misfire"><option value="grace">Выполнить, если опоздание небольшое</option><option value="latest">Выполнить последний пропущенный</option><option value="skip">Пропустить</option></select></label>
    <label class="inline"><input type="checkbox" name="only_changes"> Уведомлять только об изменениях</label>
    <div id="autoPreview"></div>
    <div class="row"><button type="button" class="btn" id="autoCancel">Отмена</button><button type="button" class="btn" id="autoCheck">Проверить</button><button type="button" class="btn primary" id="autoSave" disabled>Включить</button></div>`;

  function form(a) {
    const dlg = $('autoDlg');
    const f = $('autoForm');
    f.innerHTML = FIELDS;
    $('autoTitle').textContent = a ? `Изменить «${a.title}»` : 'Новая автоматизация';
    const v = a?.form || {};
    const set = (name, value) => { if (value !== undefined && f.elements[name] && f.elements[name].type !== 'checkbox') f.elements[name].value = value; };
    for (const [k, value] of Object.entries(v)) if (!['days', 'parts', 'only_changes'].includes(k)) set(k, value);
    if (v.when) set('type', 'once'); else if (v.event) set('type', 'event'); else set('type', 'schedule');
    if (v.days) f.querySelectorAll('[name=days]').forEach((c) => { c.checked = v.days.includes(c.value); });
    if (v.parts) f.querySelectorAll('[name=parts]').forEach((c) => { c.checked = v.parts.includes(c.value); });
    f.elements.only_changes.checked = Boolean(v.only_changes);
    let previewed = '';
    const shape = () => {
      const kind = f.elements.kind.value, type = f.elements.type.value, every = f.elements.every.value;
      f.querySelectorAll('[data-for]').forEach((d) => { d.hidden = d.dataset.for !== kind; });
      f.querySelectorAll('[data-type]').forEach((d) => { d.hidden = d.dataset.type !== type; });
      f.querySelectorAll('[data-source]').forEach((d) => { d.hidden = d.dataset.source !== f.elements.source.value; });
      f.querySelectorAll('[data-number]').forEach((d) => { d.hidden = f.elements.source.value !== 'page' || f.elements.mode.value === 'change'; });
      f.querySelectorAll('[data-every]').forEach((d) => {
        const k = d.dataset.every;
        d.hidden = k === 'clock' ? every === 'interval' : k === 'days' ? every !== 'days' : k !== every;
      });
      $('autoSave').disabled = true; // любая правка — новый предпросмотр
      previewed = '';
      $('autoPreview').replaceChildren();
    };
    f.onchange = shape;
    f.oninput = shape;
    shape();
    const body = () => {
      const g = (n) => f.elements[n].value.trim();
      const b = { kind: g('kind'), title: g('title'), misfire: g('misfire'), only_changes: f.elements.only_changes.checked };
      if (g('until')) b.until = g('until');
      if (b.kind === 'task') b.goal = g('goal');
      if (b.kind === 'monitor') {
        b.source = g('source');
        if (b.source === 'search') b.query = g('query');
        else { b.url = g('url'); b.mode = g('mode'); if (b.mode !== 'change') { b.anchor = g('anchor'); b.value = Number(g('value')); } }
      }
      if (b.kind === 'digest') { b.parts = [...f.querySelectorAll('[name=parts]:checked')].map((c) => c.value); b.city = g('city'); }
      const type = g('type');
      if (type === 'once') b.when = g('when');
      else if (type === 'event') { b.event = g('event'); b.target = g('target'); }
      else {
        b.every = g('every');
        if (b.every === 'interval') b.hours = Number(g('hours'));
        else b.at = g('at');
        if (b.every === 'days') b.days = [...f.querySelectorAll('[name=days]:checked')].map((c) => c.value);
        if (b.every === 'monthly') b.day = Number(g('day'));
      }
      if (a) b.version = a.version;
      return b;
    };
    const send = (confirm) => call(a ? `/api/automations/${a.id}` : '/api/automations', json(a ? 'PATCH' : 'POST', { ...body(), confirm, request_id: confirm ? requestId : '' }));
    const requestId = id(); // повтор после сетевой ошибки не создаст вторую
    $('autoCheck').onclick = async () => {
      try {
        const data = await send(false);
        const list = el('dl', 'preview');
        for (const p of data.preview.items) list.append(el('dt', '', p.name), el('dd', '', p.value));
        $('autoPreview').replaceChildren(el('b', '', `Проверьте перед включением «${data.preview.title}»:`), list);
        previewed = JSON.stringify(body());
        $('autoSave').disabled = false;
      } catch (e) { $('autoPreview').replaceChildren(el('p', 'taskcard-reason', why(e))); }
    };
    $('autoSave').onclick = async () => {
      if (previewed !== JSON.stringify(body())) return shape(); // изменили после предпросмотра
      $('autoSave').disabled = true;
      try { await send(true); dlg.close(); app.toast(a ? 'Изменения сохранены.' : 'Автоматизация включена.'); load(); }
      catch (e) { $('autoPreview').append(el('p', 'taskcard-reason', why(e))); $('autoSave').disabled = false; }
    };
    $('autoCancel').onclick = () => dlg.close();
    dlg.showModal();
  }

  // ---------- общие настройки ----------
  async function settings() {
    let data;
    try { data = await call('/api/proactive'); } catch (e) { return app.err(why(e)); }
    const s = data.settings;
    const f = $('autoForm');
    f.innerHTML = `<h2>Автоматизации: общие настройки</h2>
      <label class="inline"><input type="checkbox" name="enabled"> Автоматические запуски включены</label>
      <label class="inline"><input type="checkbox" name="suggestions"> Предложения (по известным событиям, без Gemini)</label>
      <label>Тихие часы: с<input name="quiet_from" type="time"></label><label>до<input name="quiet_to" type="time"></label>
      <label>Сигнал на ПК<select name="sound"><option value="beep">Короткий звук</option><option value="voice">Короткая фраза голосом</option><option value="off">Без звука</option></select></label>
      <p class="hint">Не создавать уведомления:</p>
      ${['result', 'change', 'missed', 'error', 'suggestion'].map((c) => `<label class="inline"><input type="checkbox" name="muted" value="${c}">${data.categories[c]}</label>`).join('')}
      <p class="hint">Сегодня: Gemini ${data.usage.model} из ${data.usage.model_max}, задач ${data.usage.tasks} из ${data.usage.tasks_max}, проверок сайтов ${data.usage.web} из ${data.usage.web_max}. В тихие часы работа идёт, уведомления сохраняются, но без звука.</p>
      <div class="row"><button type="button" class="btn" id="autoCancel">Отмена</button><button type="button" class="btn primary" id="autoSave">Сохранить</button></div>`;
    f.elements.enabled.checked = s.enabled;
    f.elements.suggestions.checked = s.suggestions;
    f.elements.quiet_from.value = s.quiet_from;
    f.elements.quiet_to.value = s.quiet_to;
    f.elements.sound.value = s.sound;
    f.querySelectorAll('[name=muted]').forEach((c) => { c.checked = s.muted.includes(c.value); });
    f.onchange = null; f.oninput = null;
    $('autoCancel').onclick = () => $('autoDlg').close();
    $('autoSave').onclick = async () => {
      try {
        await call('/api/proactive', json('PATCH', {
          enabled: f.elements.enabled.checked, suggestions: f.elements.suggestions.checked,
          quiet_from: f.elements.quiet_from.value, quiet_to: f.elements.quiet_to.value, sound: f.elements.sound.value,
          muted: [...f.querySelectorAll('[name=muted]:checked')].map((c) => c.value),
        }));
        $('autoDlg').close();
        load();
      } catch (e) { app.err(why(e)); }
    };
    $('autoDlg').showModal();
  }

  // ---------- уведомления ----------
  async function inbox() {
    let data;
    try { data = await call('/api/notifications?limit=50'); } catch (e) { return $('inbox').replaceChildren(note(why(e)), app.button('Повторить', inbox)); }
    const head = el('div', 'bar');
    head.append(app.button('Прочитать все', async () => {
      try { await call('/api/notifications/read-all', json('POST', { upto: data.latest })); } catch (e) { app.err(why(e)); }
      inbox();
    }));
    if (!data.items.length) return $('inbox').replaceChildren(head, note('Уведомлений нет.'));
    $('inbox').replaceChildren(head, ...data.items.map((n) => {
      const box = el('div', 'card notice' + (n.read ? '' : ' unread'));
      box.dataset.level = n.level;
      box.dataset.category = n.category;
      const top = el('div', 'taskcard-head');
      top.append(el('b', '', n.title), el('span', 'when', when(n.at)));
      box.append(top, el('small', 'muted', n.category_title));
      if (n.text) box.append(el('p', 'notice-text', n.text));
      // Кнопка из старого уведомления уже не действует (срок вышел, задача ушла дальше): не выглядит доступной.
      if (n.stale) { box.classList.add('stale'); box.append(el('small', 'warn', 'Это подтверждение уже не действует. Откройте ход задачи: новая кнопка появится после новой проверки.')); }
      const acts = el('div', 'bar');
      const answer = (n.category === 'confirm' && !n.stale) || n.category === 'input';
      if (n.chat_id) acts.append(app.button(answer ? 'Ответить' : 'Открыть ход', () => { read(n); app.openChat(n.chat_id); }));
      if (n.automation_id && !n.chat_id) acts.append(app.button('К автоматизации', () => { read(n); A.open = n.automation_id; tab('automations'); }));
      if (n.action.startsWith('pause:')) acts.append(app.button('Приостановить', () => decide(n, 'accept')));
      if (n.action) acts.append(app.button('Не сейчас', () => decide(n, 'dismiss')));
      if (!n.read) acts.append(app.button('Прочитано', () => read(n).then(inbox)));
      box.append(acts);
      return box;
    }));
  }
  const read = (n) => call(`/api/notifications/${n.id}/read`, json('POST', {})).catch(() => {});
  async function decide(n, choice) {
    try { await call(`/api/notifications/${n.id}/${choice}`, json('POST', {})); } catch (e) { app.err(why(e)); }
    inbox();
  }

  // Из общего опроса /api/state: счётчик на колокольчике и системные уведомления браузера о новом (один раз).
  async function sync(summary) {
    if (!summary) return; // прежний сервер
    $('bellBtn').hidden = false;
    $('bellCount').textContent = summary.unread ? String(summary.unread) : '';
    $('railCount').textContent = summary.unread ? String(summary.unread) : '';
    $('bellBtn').classList.toggle('unread', summary.unread > 0);
    if (A.seen < 0) { A.seen = summary.latest; app.store.set('notifSeen', String(A.seen)); return; } // первый запуск
    if (summary.latest <= A.seen) return;
    try {
      const data = await call(`/api/notifications?after=${A.seen}&limit=20`);
      for (const n of data.items) {
        // На ПК — только заголовок (название автоматизации — слова пользователя); подробности — в разделе.
        try { if (window.Notification?.permission === 'granted') new Notification('J.a.r.v.i.s.', { body: n.title, tag: 'jarvis-' + n.id }); } catch {}
      }
      if (data.items.length) app.toast(data.items.map((n) => n.title).join('\n'));
      A.seen = Math.max(A.seen, ...data.items.map((n) => n.id), 0);
      app.store.set('notifSeen', String(A.seen));
    } catch {}
    if (A.tab === 'inbox' && document.body.dataset.view === 'tasks') inbox();
    if (A.tab === 'automations' && document.body.dataset.view === 'tasks' && !$('autoDlg').open) load();
  }

  $('bellBtn').onclick = () => { app.show('tasks'); tab('inbox'); };
  return { sync, tab, current: () => A.tab, open: () => { if (A.tab !== 'reminders') tab(A.tab); } };
};

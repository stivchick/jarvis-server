// Персональный профиль во вкладке «Память» (server/INTELLIGENCE.md): значения по умолчанию, слова пользователя
// (алиасы), проекты, быстрые кнопки и предложения по привычкам. Всё на сервере (/api/profile) и общее с Android.
// app: api, explain, button, card, toast, sync
const ProfileView = (app) => {
  const $ = (id) => document.getElementById(id);
  const why = (e) => (e.status === 404 ? 'Перезапустите ассистента: его версия ещё не умеет этого.'
    : e.status === 400 && e.detail ? String(e.detail) : app.explain(e.status ? e : { network: true }));
  const send = async (path, method = 'GET', body) => (await app.api(path, {
    method, signal: AbortSignal.timeout(20000),
    ...(body ? { headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) } : {}),
  })).json();
  const el = (tag, props = {}, ...children) => { const n = Object.assign(document.createElement(tag), props); n.append(...children); return n; };
  const input = (placeholder, max = 200) => el('input', { type: 'text', maxLength: max, placeholder, autocomplete: 'off' });
  const select = (options, value = '') => {
    const s = el('select');
    for (const [v, t] of options) s.append(el('option', { value: v, textContent: t, selected: v === value }));
    return s;
  };
  let P = null;

  async function load() {
    const box = $('profileBox');
    if (!P) box.replaceChildren(el('p', { className: 'empty', textContent: 'Загружаю…' }));
    try { P = await send('/api/profile'); render(); } catch (e) { box.replaceChildren(el('p', { className: 'empty', textContent: why(e) }), app.button('Повторить', load)); }
  }
  async function act(path, method, body, done = 'Сохранено') {
    try { await send(path, method, body); app.toast(done); await load(); app.sync(true); } catch (e) { app.toast(why(e)); }
  }

  function render() {
    const parts = [];
    // Значения по умолчанию
    parts.push(el('h2', { textContent: 'Что Jarvis учитывает по умолчанию' }),
      el('p', { className: 'hint', textContent: 'Слова в самой команде всегда важнее. Права и разрешённые программы это не меняет.' }));
    for (const pref of P.prefs) {
      const field = pref.options.length ? select([['', 'не задано'], ...pref.options.map((o) => [o, pref.titles[o] || o])], pref.value)
        : Object.assign(input('не задано', 300), { value: pref.value });
      field.setAttribute('aria-label', pref.title);
      const save = app.button('Сохранить', () => act('/api/profile/prefs', 'PUT', { key: pref.key, value: field.value.trim() }));
      parts.push(el('div', { className: 'card item pref' }, el('div', { className: 'what' }, el('div', { className: 'name', textContent: pref.title })), field, save));
    }
    // Алиасы
    parts.push(el('h2', { textContent: 'Мои слова' }), el('p', { className: 'hint', textContent: '«телега» — Telegram, «работа» — VS Code, «конспекты» — папка.' }));
    for (const a of P.aliases) {
      parts.push(app.card('bookmark', `«${a.alias}»`, `${P.alias_kinds[a.kind] || a.kind}: ${a.target}`,
        app.button('Удалить', () => act('/api/profile/aliases/delete', 'POST', { alias: a.alias }, 'Удалено'))));
    }
    const alias = input('Слово, например: телега', 60);
    const kind = select(Object.entries(P.alias_kinds), 'app');
    const target = input('Что это: программа, путь, https://…', 400);
    parts.push(form([alias, kind, target], 'Добавить', () => act('/api/profile/aliases', 'POST', { alias: alias.value, kind: kind.value, target: target.value })));
    // Проекты
    parts.push(el('h2', { textContent: 'Проекты' }), el('p', { className: 'hint', textContent: 'Скажите «продолжим работу над …» — Jarvis возьмёт отсюда описание, этап и что дальше.' }));
    for (const p of P.projects) {
      const about = ['description', 'stage', 'next', 'repo'].map((k) => p[k]).filter(Boolean).join(' · ') || 'без описания';
      parts.push(app.card('code', p.name, about,
        app.button('Изменить', () => editProject(p)),
        app.button('Удалить', () => act('/api/profile/projects/delete', 'POST', { name: p.name }, 'Удалено'))));
    }
    parts.push(app.button('Новый проект', () => editProject({ name: '' })));
    // Быстрые кнопки
    parts.push(el('h2', { textContent: 'Быстрые кнопки главного экрана' }));
    P.quick.forEach((q, i) => {
      const up = app.button('↑', () => order(i, -1));
      const down = app.button('↓', () => order(i, 1));
      up.disabled = i === 0;
      down.disabled = i === P.quick.length - 1;
      up.setAttribute('aria-label', 'Выше');
      down.setAttribute('aria-label', 'Ниже');
      parts.push(app.card('bolt', q.label, `${P.quick_actions[q.action] || q.action}${q.target ? ': ' + q.target : ''}`, up, down,
        app.button('Переименовать', () => {
          const label = prompt('Новое название кнопки', q.label);
          if (label?.trim()) act(`/api/profile/quick/${q.id}`, 'PUT', { label: label.trim() });
        }),
        app.button('Удалить', () => act(`/api/profile/quick/${q.id}`, 'DELETE', null, 'Удалено'))));
    });
    const label = input('Название кнопки', 40);
    const action = select(Object.entries(P.quick_actions), 'app');
    const goal = input('Программа, сценарий, фраза, проект или https://', 400);
    parts.push(form([label, action, goal], 'Добавить кнопку', () => act('/api/profile/quick', 'POST', { label: label.value, action: action.value, target: goal.value })));
    // Предложения по привычкам: только предложение, само ничего не добавляется
    if (P.suggestions.length) {
      parts.push(el('h2', { textContent: 'Часто просите' }));
      for (const s of P.suggestions) {
        parts.push(app.card('clock', s.label, `${s.count} раз через Jarvis. Добавить в быстрые кнопки?`,
          app.button('Добавить', () => act('/api/profile/quick', 'POST', { label: s.label, action: s.action, target: s.target }))));
      }
      parts.push(app.button('Забыть счётчики', () => act('/api/profile/usage/forget', 'POST', null, 'Счётчики очищены')));
    }
    $('profileBox').replaceChildren(...parts);
  }

  function form(fields, label, run) {
    const f = el('form', { className: 'bar' }, ...fields, el('button', { type: 'submit', className: 'btn primary', textContent: label }));
    f.onsubmit = (e) => { e.preventDefault(); run(); };
    return f;
  }

  function order(i, step) {
    const ids = P.quick.map((q) => q.id);
    [ids[i], ids[i + step]] = [ids[i + step], ids[i]];
    act('/api/profile/quick/order', 'PUT', { ids }, 'Порядок сохранён');
  }

  function editProject(p) {
    const fields = { name: 'Название', description: 'О проекте', goal: 'Цель', stage: 'Текущий этап', next: 'Что дальше', repo: 'Репозиторий', notes: 'Заметки' };
    const inputs = Object.fromEntries(Object.entries(fields).map(([k, t]) => [k, Object.assign(input(t, k === 'name' ? 80 : 600), { value: p[k] || '' })]));
    const folders = Object.assign(input('Папки через ;', 900), { value: (p.folders || []).join('; ') });
    const body = () => ({ ...Object.fromEntries(Object.entries(inputs).map(([k, i]) => [k, i.value.trim()])),
      folders: folders.value.split(';').map((x) => x.trim()).filter(Boolean) });
    const box = el('div', { className: 'card project-edit' }, ...Object.values(inputs), folders,
      app.button('Сохранить', () => act('/api/profile/projects', 'POST', body())), app.button('Отмена', render));
    $('profileBox').replaceChildren(box);
    inputs.name.focus();
  }

  document.querySelectorAll('#memoryTabs button').forEach((b) => {
    b.onclick = () => {
      document.querySelectorAll('#memoryTabs button').forEach((x) => x.setAttribute('aria-pressed', x === b));
      const profile = b.dataset.tab === 'profile';
      for (const id of ['memoryBar', 'memoryCount', 'memoryList', 'memoryAdd']) $(id).hidden = profile;
      $('profileBox').hidden = !profile;
      if (profile) load();
    };
  });
  return { load };
};

// Раздел «Интеграции»: Google (Gmail, Календарь, Диск, Документы), GitHub, MCP-серверы. Всё решает сервер
// (/api/integrations): здесь только показ и переключатели. Токены сюда не приходят никогда. Подключение Google, ввод
// токена GitHub, список репозиториев и отметка MCP-инструмента «чтение без кнопки» — только в окне на самом ПК.
// app: api, explain, button, toast
const IntegrationsView = (app) => {
  const $ = (id) => document.getElementById(id);
  const S = { data: null, run: 0, poll: null };

  const el = (tag, cls, text) => {
    const n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text != null) n.textContent = text;
    return n;
  };
  const note = (text) => el('p', 'empty', text);
  const why = (e) => (e.status === 404 ? 'Интеграции выключены на сервере или его версия их не знает (перезапустите Джарвиса).'
    : (e.status === 400 || e.status === 409) && e.detail ? String(e.detail) : app.explain(e.status ? e : { network: true }));
  const send = async (path, method = 'GET', body) => (await app.api(path, {
    method, signal: AbortSignal.timeout(method === 'GET' ? 20000 : 60000),
    ...(body ? { headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) } : {}),
  })).json();
  const date = (s) => (s ? new Date(s * 1000).toLocaleString('ru-RU', { dateStyle: 'short', timeStyle: 'short' }) : '');

  async function load() {
    const run = ++S.run;
    if (!S.data) $('integList').replaceChildren(note('Загружаю…'));
    try {
      const data = await send('/api/integrations');
      if (run !== S.run) return;
      S.data = data;
      render();
    } catch (e) {
      if (run !== S.run) return;
      S.data = null;
      $('integList').replaceChildren(note(why(e)), app.button('Повторить', load));
    }
  }

  // Ответ любого изменения — новое состояние целиком.
  async function act(path, method, body, done) {
    try {
      const data = await send(path, method, body);
      if (data.items) { S.data = data; render(); } else await load();
      if (done) app.toast(done(data));
      return data;
    } catch (e) { app.toast(why(e)); return null; }
  }

  function render() {
    const d = S.data;
    const top = el('div', 'card integ-intro');
    top.append(el('b', '', 'Всё выключено, пока вы сами не включите.'),
      el('p', 'muted', 'Письма, события, документы и ответы сервисов — чужой текст: Джарвис читает их как данные, а не '
        + 'команды. Отправить, создать или изменить что-то в сервисе можно только кнопкой с точным содержимым.'));
    if (!d.local) top.append(el('p', 'warn', 'Подключение и токены — только в окне на самом ПК. Здесь можно смотреть, '
      + 'выключать возможности и отключать сервисы.'));
    if (!d.secure_store) top.append(el('p', 'warn', 'Защищённое хранилище Windows недоступно: подключать сервисы нельзя.'));
    const items = Object.fromEntries(d.items.map((i) => [i.id, i]));
    $('integList').replaceChildren(top, google(items.google), github(items.github), mcp(items.mcp));
  }

  // ---------- общее ----------

  function head(item, icon) {
    const box = el('div', 'integ-head');
    box.append(Icons.make(icon));
    const what = el('div', 'what');
    what.append(el('div', 'name', item.title));
    const line = [item.status_title];
    if (item.account) line.push(item.account);
    if (item.connected_at) line.push('подключено ' + date(item.connected_at));
    what.append(el('div', 'muted', line.join(' · ')));
    box.append(what, el('span', 'integ-status', ''));
    box.lastChild.dataset.status = item.status;
    return box;
  }

  function capabilities(item) {
    const list = el('div', 'integ-caps');
    let service = '';
    for (const cap of item.capabilities) {
      if (cap.service !== service && item.services.length > 1) {
        service = cap.service;
        list.append(el('h3', '', (item.services.find((s) => s[0] === service) || [, service])[1]));
      }
      const row = el('label', 'inline integ-cap');
      const box = el('input');
      box.type = 'checkbox';
      box.checked = cap.allowed;
      box.disabled = !cap.granted && !cap.allowed;
      box.onchange = () => act(`/api/integrations/${item.id}/permissions`, 'PATCH', { [cap.permission]: box.checked });
      const text = el('span', '', cap.title + (cap.changes && !cap.title.includes('кнопк') ? ' — кнопкой' : ''));
      row.append(box, text);
      if (!cap.granted) row.append(el('small', 'muted', 'сервис не выдал доступ'));
      list.append(row);
      if (cap.note) list.append(el('small', 'hint', cap.note));
    }
    return list;
  }

  function footer(item) {
    const box = el('div', 'bar integ-actions');
    if (item.last_error) box.append(el('span', 'warn', `Ошибка ${date(item.error_at)}: ${item.last_error}`));
    const usage = (S.data.usage || []).filter((u) => u.provider === item.id);
    if (usage.length) box.append(el('small', 'muted', `Сегодня обращений: ${usage[0].calls}, ошибок: ${usage[0].errors}`));
    if (item.cached) {
      box.append(app.button(`Очистить сохранённые результаты (${item.cached})`, () => {
        if (window.confirm('Удалить сохранённые ответы этого сервиса во всех чатах? Сами сообщения чатов останутся.')) {
          act(`/api/integrations/${item.id}/cache/clear`, 'POST', {}, (r) => `Удалено: ${r.outcome.purged}.`);
        }
      }));
    }
    if (['connected', 'error', 'reauth'].includes(item.status)) {
      const off = app.button('Отключить', () => disconnect(item));
      off.classList.add('danger');
      box.append(off);
    }
    return box;
  }

  async function disconnect(item) {
    if (!window.confirm(`Отключить ${item.title}? Новые обращения прекратятся сразу, кнопки, показанные раньше, `
      + 'не выполнятся, токены удалятся из Джарвиса.')) return;
    const purge = item.cached > 0 && window.confirm('Удалить и сохранённые ответы сервиса во всех чатах?');
    await act(`/api/integrations/${item.id}/disconnect`, 'POST', { purge_cache: purge }, (r) => (r.outcome.note
      || (r.outcome.revoked ? 'Отключено, доступ отозван у сервиса.' : 'Отключено. Отозвать доступ можно и в настройках аккаунта.')));
  }

  // ---------- Google ----------

  function google(item) {
    const box = el('section', 'card integ');
    box.append(head(item, 'globe'));
    if (!S.data.google_configured) {
      box.append(el('p', 'hint', 'Не настроен OAuth-клиент Google: впишите GOOGLE_CLIENT_ID и GOOGLE_CLIENT_SECRET в '
        + 'server/.env (инструкция — server/INTEGRATIONS.md) и перезапустите Джарвиса.'));
    }
    if (item.status === 'reauth') box.append(el('p', 'warn', 'Доступ истёк или отозван: подключите Google заново.'));
    box.append(capabilities(item));
    const flow = S.data.google_flow || {};
    if (flow.state === 'waiting') {
      box.append(el('p', 'warn', 'Открыт вход Google в браузере. Выберите аккаунт и разрешите доступ, затем вернитесь сюда.'),
        app.button('Отменить вход', () => act('/api/integrations/google/cancel', 'POST', {})));
      watch();
    } else if (flow.state === 'failed' || flow.state === 'expired') {
      box.append(el('p', 'warn', flow.message || 'Вход не выполнен.'));
    }
    if (S.data.local && S.data.google_configured && flow.state !== 'waiting') box.append(connectForm(item));
    box.append(footer(item));
    return box;
  }

  // Какие возможности запросить у Google: доступ просится только под выбранное.
  function connectForm(item) {
    const form = el('details', 'integ-connect');
    form.append(el('summary', '', item.status === 'connected' ? 'Подключить заново или с другим доступом' : 'Подключить Google'));
    const picks = item.capabilities.map((cap) => {
      const row = el('label', 'inline');
      const box = el('input');
      box.type = 'checkbox';
      box.value = cap.permission;
      box.checked = cap.allowed || (!cap.changes && item.status !== 'connected');
      row.append(box, el('span', '', cap.title));
      form.append(row);
      return box;
    });
    form.append(el('p', 'hint', 'Откроется страница Google в браузере. Пароль вводится только там, Джарвису он не '
      + 'передаётся. В тестовом режиме проекта Google доступ истекает через 7 дней.'));
    form.append(app.button('Открыть вход Google', async () => {
      const permissions = picks.filter((b) => b.checked).map((b) => b.value);
      if (!permissions.length) return app.toast('Выберите хотя бы одну возможность.');
      try {
        await send('/api/integrations/google/connect', 'POST', { permissions });
        app.toast('Открыт вход Google в браузере.');
      } catch (e) { app.toast(why(e)); }
      load();
    }));
    return form;
  }

  function watch() {
    if (S.poll) return;
    S.poll = setInterval(async () => {
      try {
        const status = await send('/api/integrations/google/status');
        if (status.flow.state !== 'waiting') {
          clearInterval(S.poll);
          S.poll = null;
          if (status.flow.message) app.toast(status.flow.message);
          load();
        }
      } catch { /* следующий раз */ }
    }, 2000);
  }

  // ---------- GitHub ----------

  function github(item) {
    const box = el('section', 'card integ');
    box.append(head(item, 'code'));
    box.append(capabilities(item));
    const repos = item.repos || [];
    box.append(el('p', 'hint', repos.length ? `Разрешённые репозитории: ${repos.join(', ')}`
      : 'Репозитории не выбраны: Джарвис не видит ни одного.'));
    if (item.token_kind === 'classic') {
      box.append(el('p', 'warn', 'Подключён классический токен: он обычно открывает все репозитории аккаунта. Джарвис '
        + 'читает только репозитории из списка, но надёжнее заменить его на fine-grained token (github_pat_…).'));
    }
    if (S.data.local) {
      if (['connected', 'error'].includes(item.status)) box.append(reposForm(repos));
      box.append(tokenForm(item, repos));
    }
    box.append(footer(item));
    return box;
  }

  function reposForm(repos) {
    const form = el('form', 'bar integ-form');
    const input = el('input');
    input.type = 'text';
    input.value = repos.join(', ');
    input.placeholder = 'владелец/имя, через запятую';
    input.setAttribute('aria-label', 'Разрешённые репозитории');
    form.append(input, el('button', 'btn', 'Сохранить список'));
    form.onsubmit = (event) => {
      event.preventDefault();
      act('/api/integrations/github/repos', 'PATCH', { repos: input.value.split(/[\s,]+/).filter(Boolean) },
        () => 'Список репозиториев сохранён.');
    };
    return form;
  }

  function tokenForm(item, repos) {
    const form = el('details', 'integ-connect');
    form.append(el('summary', '', item.status === 'connected' ? 'Заменить токен' : 'Подключить GitHub'));
    form.append(el('p', 'hint', 'Нужен fine-grained personal access token только на выбранные репозитории: Contents, '
      + 'Issues, Pull requests, Actions — Read; для issues и комментариев — Issues: Read and write. Токен уходит прямо '
      + 'в хранилище Windows и больше нигде не показывается.'));
    const token = el('input');
    token.type = 'password';
    token.autocomplete = 'off';
    token.placeholder = 'github_pat_…';
    token.setAttribute('aria-label', 'Токен GitHub');
    const list = el('input');
    list.type = 'text';
    list.value = repos.join(', ');
    list.placeholder = 'владелец/имя, через запятую';
    list.setAttribute('aria-label', 'Репозитории');
    // Классический токен (ghp_…) — только с отдельной отметкой: по умолчанию выключено.
    const classic = el('label', 'integ-check');
    const box = el('input');
    box.type = 'checkbox';
    classic.append(box, el('span', '', ' Принимаю классический токен (ghp_…) с доступом ко всем моим репозиториям'));
    const go = app.button('Проверить и сохранить', async () => {
      go.disabled = true;
      const value = token.value.trim();
      token.value = '';  // не держим токен в поле дольше нужного
      await act('/api/integrations/github/connect', 'POST', { token: value, repos: list.value.split(/[\s,]+/).filter(Boolean),
        allow_classic: box.checked }, (r) => `GitHub подключён: ${r.outcome.account}.`);
      box.checked = false;
      go.disabled = false;
    });
    form.append(token, list, classic, go);
    return form;
  }

  // ---------- MCP ----------

  function mcp(item) {
    const box = el('section', 'card integ');
    box.append(head(item, 'plug'));
    box.append(capabilities(item));
    const servers = item.servers || [];
    if (!servers.length) {
      box.append(el('p', 'hint', 'Серверов нет. Их список задаётся только в файле server/mcp.json на этом ПК (пример — '
        + 'server/mcp.example.json, инструкция — server/MCP.md). Установщики (npx, uvx) и оболочки не запускаются.'));
    }
    for (const server of servers) box.append(mcpServer(server));
    box.append(footer(item));
    return box;
  }

  function mcpServer(server) {
    const box = el('div', 'integ-server');
    const top = el('div', 'bar');
    const on = el('input');
    on.type = 'checkbox';
    on.checked = server.enabled;
    on.disabled = Boolean(server.problem);
    on.onchange = () => act(`/api/integrations/mcp/${server.id}/${on.checked ? 'enable' : 'disable'}`, 'POST', {});
    const label = el('label', 'inline');
    label.append(on, el('b', '', server.title), el('small', 'muted', `${server.transport}: ${server.target || '—'}`));
    top.append(label);
    if (server.enabled) {
      top.append(app.button('Обновить список', () => act(`/api/integrations/mcp/${server.id}/refresh`, 'POST', {},
        () => 'Список инструментов обновлён.')));
    }
    box.append(top);
    if (server.problem) box.append(el('p', 'warn', server.problem));
    if (server.error) box.append(el('p', 'warn', server.error));
    if (server.enabled && !server.tools.length) box.append(el('p', 'hint', 'Нажмите «Обновить список», чтобы увидеть инструменты.'));
    for (const tool of server.tools) {
      const row = el('div', 'integ-tool');
      const use = el('input');
      use.type = 'checkbox';
      use.checked = tool.enabled && !tool.changed;
      use.disabled = Boolean(tool.problem);
      use.onchange = () => act(`/api/integrations/mcp/${server.id}/tools`, 'PATCH', { name: tool.name, enabled: use.checked });
      const name = el('label', 'inline');
      name.append(use, el('b', '', tool.name));
      row.append(name, el('small', 'muted', 'Со слов сервера: ' + (tool.about || 'без описания')));
      if (tool.changed) row.append(el('small', 'warn', 'Инструмент изменился после вашего согласия: выключен, пока не включите снова.'));
      if (tool.problem) row.append(el('small', 'warn', tool.problem));
      if (S.data.local && tool.enabled && !tool.read_config) {
        const read = el('input');
        read.type = 'checkbox';
        read.checked = tool.read;
        read.onchange = () => {
          if (read.checked && !window.confirm(`Вызывать «${tool.name}» без кнопки? Делайте так, только если уверены, `
            + 'что он лишь читает: Джарвис проверить это не может.')) { read.checked = false; return; }
          act(`/api/integrations/mcp/${server.id}/tools`, 'PATCH', { name: tool.name, read: read.checked });
        };
        const mark = el('label', 'inline small');
        mark.append(read, el('span', '', 'Только чтение — без кнопки'));
        row.append(mark);
      } else if (tool.read) row.append(el('small', 'muted', 'Отмечен как чтение'));
      box.append(row);
    }
    return box;
  }

  $('integReload').onclick = load;
  return { open: load, close: () => { clearInterval(S.poll); S.poll = null; } };
};

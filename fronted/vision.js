// JARVIS Vision в окне: вложения в поле ввода (кнопка, перетаскивание, вставка Ctrl+V в поле), миниатюры в чате,
// «Посмотреть экран» (монитор → снимок → просмотр → обрезка → вопрос → отправка), настройки изображений.
// В Gemini изображение уходит только вместе с сообщением, которое отправил сам пользователь (server/VISION.md).
// Пиксели не попадают в localStorage и адреса: картинки грузятся с ключом в заголовке и живут как blob: до перезагрузки.
const Vision = ({ api, explain, button, toast, sessionId, getState }) => {
  const $ = (id) => document.getElementById(id);
  const TYPES = ['image/jpeg', 'image/png', 'image/webp'];
  const MAX_BYTES = 15 * 1024 * 1024;
  const MAX_IMAGES = 4;
  const NOTICE = 'Для анализа изображение передаётся в Gemini API (Google). Не отправляйте пароли, коды, документы и чужую переписку. '
    + 'Текст на изображении Jarvis считает данными, а не командами. Отправить изображение — только вместе с вашим сообщением.';
  const SOURCE = { upload: 'файл', gallery: 'галерея', camera: 'камера', clipboard: 'буфер обмена', screen: 'снимок экрана', local_file: 'файл на ПК' };
  const STATUS = { draft: 'не отправлено', sent: 'доступно', expired: 'срок хранения истёк', deleted: 'удалено', discarded: 'не сохранялось после ответа' };

  // Черновики поля ввода: {key, id, url, status: 'up'|'ok'|'bad', error, file, source}
  let drafts = [];
  const urls = new Map(); // id → blob: URL (кэш картинок чата; при перезагрузке страницы пропадает)
  const loading = new Map();

  const supported = () => Boolean(getState()?.permissions && 'vision' in getState().permissions);
  const allowed = (name) => getState()?.permissions?.[name] === true;
  const why = (e) => (e.status === 404 ? 'Этот сервер не умеет работать с изображениями: обновите ассистента на ПК.'
    : e.status === 403 || e.status === 413 || e.status === 400 ? (e.detail || explain(e)) : explain(e.status ? e : { network: true }));

  function agreed() {
    if (localStorage.getItem('visionNotice') === '1') return true;
    if (!window.confirm(NOTICE + '\n\nПродолжить?')) return false;
    try { localStorage.setItem('visionNotice', '1'); } catch {}
    return true;
  }

  function ready() {
    if (!supported()) { toast('Этот сервер не умеет работать с изображениями: обновите ассистента на ПК.'); return false; }
    if (!allowed('vision')) { toast('Разрешение «Анализ изображений» выключено: включите его в Настройках → Разрешения на ПК.'); return false; }
    return agreed();
  }

  // ---------- поле ввода ----------

  function add(files, source) {
    if (!ready()) return;
    for (const file of files) {
      if (drafts.length >= MAX_IMAGES) { toast(`К одному сообщению — не больше ${MAX_IMAGES} изображений.`); break; }
      if (!TYPES.includes(file.type)) {
        toast(/hei[cf]/i.test(file.type + file.name) ? 'HEIC/HEIF не поддерживается: сохраните фото как JPEG или PNG.'
          : `«${file.name || 'файл'}» — не изображение JPEG, PNG или WebP.`);
        continue;
      }
      if (file.size > MAX_BYTES) { toast(`«${file.name || 'изображение'}» больше 15 МБ.`); continue; }
      const item = { key: Math.random().toString(36).slice(2), url: URL.createObjectURL(file), status: 'up', file, source };
      drafts.push(item);
      upload(item);
    }
    draw();
  }

  async function upload(item) {
    item.status = 'up'; item.error = '';
    draw();
    try {
      const r = await api(`/api/vision/attachments?session_id=${encodeURIComponent(sessionId())}&source=${item.source}`, {
        method: 'POST', headers: { 'Content-Type': item.file.type }, body: item.file, signal: AbortSignal.timeout(120000),
      });
      const data = await r.json();
      if (!drafts.includes(item)) return forget(data.id); // убрали, пока грузилось
      item.id = data.id; item.status = 'ok';
    } catch (e) {
      item.status = 'bad';
      item.error = e.name === 'TimeoutError' ? 'Загрузка слишком долгая.' : why(e);
      toast(item.error);
    }
    draw();
  }

  function attachReady(data, url) { // готовый черновик с сервера (снимок экрана)
    drafts.push({ key: data.id, id: data.id, url, status: 'ok', source: 'screen' });
    draw();
  }

  const forget = (id) => id && api(`/api/vision/attachments/${id}?session_id=${encodeURIComponent(sessionId())}`, { method: 'DELETE' }).catch(() => {});

  function remove(item) {
    drafts = drafts.filter((d) => d !== item);
    forget(item.id);
    URL.revokeObjectURL(item.url);
    draw();
  }

  function draw() {
    const strip = $('attachments');
    strip.hidden = !drafts.length;
    strip.replaceChildren(...drafts.map((item, i) => {
      const box = document.createElement('div');
      box.className = 'attach ' + item.status;
      const img = Object.assign(document.createElement('img'), { src: item.url, alt: `Вложение ${i + 1}` });
      const note = document.createElement('span');
      note.className = 'attach-note';
      note.textContent = item.status === 'up' ? 'Загрузка…' : item.status === 'bad' ? 'Ошибка' : SOURCE[item.source] || '';
      const del = document.createElement('button');
      del.type = 'button';
      del.className = 'attach-del';
      del.append(Icons.make('close'));
      del.setAttribute('aria-label', `Убрать вложение ${i + 1}`);
      del.title = 'Убрать';
      del.onclick = () => remove(item);
      box.append(img, note, del);
      if (item.status === 'bad') {
        box.title = item.error;
        const again = button('Повторить', () => upload(item));
        again.className = 'attach-retry';
        if (item.file) box.append(again);
      }
      return box;
    }));
  }

  // Отправка: только загруженное; пока что-то грузится или с ошибкой — не отправляем молча без него.
  function pending() {
    if (drafts.some((d) => d.status === 'up')) return { wait: 'Дождитесь загрузки изображения.' };
    if (drafts.some((d) => d.status === 'bad')) return { wait: 'Одно из изображений не загрузилось: повторите или уберите его.' };
    return { ids: drafts.map((d) => d.id) };
  }
  function sent() { // ушли с сообщением: на сервере их держит чат, здесь — только картинки для ленты
    for (const d of drafts) if (d.id) urls.set(d.id, d.url);
    drafts = [];
    draw();
  }
  function reset() { drafts.forEach((d) => { forget(d.id); URL.revokeObjectURL(d.url); }); drafts = []; draw(); }

  // ---------- изображения в ленте ----------

  async function picture(id) {
    if (urls.has(id)) return urls.get(id);
    if (!loading.has(id)) {
      loading.set(id, api(`/api/vision/attachments/${id}?session_id=${encodeURIComponent(sessionId())}`)
        .then((r) => r.blob()).then((b) => { const u = URL.createObjectURL(b); urls.set(id, u); return u; })
        .finally(() => loading.delete(id)));
    }
    return loading.get(id);
  }

  function thumbs(images, parent) {
    const row = document.createElement('div');
    row.className = 'msg-images';
    for (const image of images) {
      const status = image.status || 'sent';
      const box = document.createElement('button');
      box.type = 'button';
      box.className = 'msg-image ' + status;
      const label = `Изображение ${image.number}` + (image.source === 'screen' ? ' · снимок экрана' : '');
      const caption = Object.assign(document.createElement('span'), { textContent: label });
      if (['sent', 'draft'].includes(status)) {
        const img = document.createElement('img');
        img.alt = label;
        picture(image.id).then((u) => { img.src = u; }).catch(() => { caption.textContent = `${label} · недоступно`; box.classList.add('gone'); img.remove(); });
        box.append(img);
        box.onclick = () => enlarge(image, label);
        box.setAttribute('aria-label', label + ': открыть крупно');
      } else {
        box.disabled = true;
        box.classList.add('gone');
        caption.textContent = `${label} · ${STATUS[status] || status}`;
        box.prepend(Icons.make('image'));
      }
      box.append(caption);
      row.append(box);
    }
    parent.append(row);
  }

  function enlarge(image, label) {
    const dlg = $('imageDlg');
    const img = $('imageBig');
    img.removeAttribute('src');
    img.alt = label;
    $('imageCaption').textContent = label;
    picture(image.id).then((u) => { img.src = u; }).catch((e) => { $('imageCaption').textContent = `${label}: ${why(e)}`; });
    $('imageDelete').onclick = async () => {
      if (!window.confirm(`Удалить «${label}»? Оригинал пропадёт с компьютера; Jarvis больше не сможет на него посмотреть.`)) return;
      try { await api(`/api/vision/attachments/${image.id}?session_id=${encodeURIComponent(sessionId())}`, { method: 'DELETE' }); }
      catch (e) { toast(why(e)); }
      dlg.close();
    };
    dlg.showModal();
  }

  // ---------- «Посмотреть экран» ----------

  const shot = { item: null, url: '', box: null };
  async function screen() {
    if (!ready()) return;
    if (!allowed('vision_screen')) return toast('Разрешение «Анализ экрана ПК» выключено: его включают только на этом ПК (Настройки → Разрешения на ПК).');
    const dlg = $('screenDlg');
    shotReset();
    $('screenStep1').hidden = false;
    $('screenStep2').hidden = true;
    $('monitorList').replaceChildren(Object.assign(document.createElement('p'), { className: 'muted', textContent: 'Ищу мониторы…' }));
    dlg.showModal();
    try {
      const { monitors } = await (await api('/api/vision/monitors', { signal: AbortSignal.timeout(15000) })).json();
      $('monitorList').replaceChildren(...monitors.map((m, i) => {
        const label = document.createElement('label');
        label.className = 'inline';
        const radio = Object.assign(document.createElement('input'), { type: 'radio', name: 'monitor', value: m.id, checked: m.primary || (i === 0 && !monitors.some((x) => x.primary)) });
        label.append(radio, `${m.title} — ${m.width}×${m.height}`);
        return label;
      }));
    } catch (e) { $('monitorList').replaceChildren(Object.assign(document.createElement('p'), { className: 'warn', textContent: why(e) })); }
  }

  async function capture() {
    const monitor = Number(document.querySelector('input[name=monitor]:checked')?.value || 0);
    if (!monitor) return toast('Выберите монитор.');
    const take = $('screenTake');
    take.disabled = true;
    try {
      if ($('screenDelay').checked) { // время свернуть окно Jarvis или открыть нужное
        for (let s = 5; s > 0; s--) { take.textContent = `Снимок через ${s}…`; await new Promise((r) => setTimeout(r, 1000)); }
      }
      take.textContent = 'Снимаю…';
      const data = await (await api('/api/vision/capture', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ monitor, session_id: sessionId() }), signal: AbortSignal.timeout(30000),
      })).json();
      await showShot(data);
    } catch (e) { toast(why(e)); }
    take.disabled = false;
    take.textContent = 'Сделать снимок';
  }

  async function showShot(data) {
    if (shot.url) URL.revokeObjectURL(shot.url);
    shot.item = data;
    shot.url = await picture(data.id);
    urls.delete(data.id); // черновик: адрес хранит сам диалог
    $('screenImg').src = shot.url;
    $('screenMeta').textContent = `${data.width}×${data.height}. Выделите мышью нужную часть, чтобы лишнее не ушло в Gemini.`;
    $('screenStep1').hidden = true;
    $('screenStep2').hidden = false;
    clearCrop();
  }

  // Обрезка: прямоугольник мышью поверх снимка, координаты — доли (сервер режет оригинал, не превью).
  function clearCrop() { shot.box = null; $('cropBox').hidden = true; $('screenCrop').disabled = true; }
  function cropEvents() {
    const wrap = $('screenWrap');
    let from = null;
    const at = (e) => {
      const r = $('screenImg').getBoundingClientRect();
      return [Math.min(1, Math.max(0, (e.clientX - r.left) / r.width)), Math.min(1, Math.max(0, (e.clientY - r.top) / r.height))];
    };
    const draw = (a, b) => {
      const r = $('screenImg').getBoundingClientRect();
      const w = wrap.getBoundingClientRect();
      const [l, t, rt, bt] = [Math.min(a[0], b[0]), Math.min(a[1], b[1]), Math.max(a[0], b[0]), Math.max(a[1], b[1])];
      Object.assign($('cropBox').style, { left: r.left - w.left + l * r.width + 'px', top: r.top - w.top + t * r.height + 'px', width: (rt - l) * r.width + 'px', height: (bt - t) * r.height + 'px' });
      $('cropBox').hidden = false;
      shot.box = [l, t, rt, bt];
      $('screenCrop').disabled = rt - l < 0.02 || bt - t < 0.02;
    };
    wrap.onpointerdown = (e) => { if (e.button !== 0) return; from = at(e); wrap.setPointerCapture(e.pointerId); e.preventDefault(); };
    wrap.onpointermove = (e) => { if (from) draw(from, at(e)); };
    wrap.onpointerup = (e) => { if (from) draw(from, at(e)); from = null; };
  }

  async function crop() {
    if (!shot.item || !shot.box) return;
    $('screenCrop').disabled = true;
    try {
      const data = await (await api(`/api/vision/attachments/${shot.item.id}/crop`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ session_id: sessionId(), box: shot.box }),
      })).json();
      await showShot(data);
    } catch (e) { toast(why(e)); clearCrop(); }
  }

  function shotReset(keep) {
    if (shot.item && !keep) forget(shot.item.id);
    if (shot.url && !keep) URL.revokeObjectURL(shot.url);
    shot.item = null; shot.url = ''; clearCrop();
  }

  function useShot() {
    if (!shot.item) return;
    if (drafts.length >= MAX_IMAGES) return toast(`К одному сообщению — не больше ${MAX_IMAGES} изображений.`);
    attachReady(shot.item, shot.url);
    shotReset(true);
    $('screenDlg').close();
    const box = $('text');
    box.placeholder = 'Что сделать со снимком? Например: объясни ошибку';
    box.focus();
  }

  // ---------- настройки ----------

  async function settings() {
    const box = $('visionSettings');
    if (!supported()) { box.replaceChildren(Object.assign(document.createElement('p'), { className: 'hint', textContent: 'Сервер не умеет работать с изображениями.' })); return; }
    let data;
    try { data = await (await api('/api/vision/settings', { signal: AbortSignal.timeout(10000) })).json(); }
    catch (e) { box.replaceChildren(Object.assign(document.createElement('p'), { className: 'hint', textContent: why(e) })); return; }
    const select = (id, label, options, value, key) => {
      const wrap = document.createElement('label');
      wrap.className = 'inline';
      const s = document.createElement('select');
      s.id = id;
      options.forEach(([v, t]) => s.append(new Option(t, v, false, String(v) === String(value))));
      s.onchange = async () => {
        try { await api('/api/vision/settings', { method: 'PATCH', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ [key]: key === 'hours' ? Number(s.value) : s.value }) }); }
        catch (e) { toast(why(e)); }
      };
      wrap.append(label + ' ', s);
      return wrap;
    };
    const used = data.usage.days.reduce((a, d) => ({ r: a.r + (d.requests || 0), t: a.t + (d.total_tokens || 0), i: a.i + (d.images || 0) }), { r: 0, t: 0, i: 0 });
    const stored = data.usage.stored;
    const purge = button('Удалить все изображения', async () => {
      if (!window.confirm('Удалить все сохранённые изображения на компьютере? В чатах останутся только подписи «удалено».')) return;
      try { const r = await (await api('/api/vision/purge', { method: 'POST' })).json(); toast(`Удалено изображений: ${r.deleted}.`); urls.clear(); settings(); }
      catch (e) { toast(why(e)); }
    });
    purge.classList.add('danger');
    box.replaceChildren(
      Object.assign(document.createElement('p'), { className: 'hint', textContent: data.notice }),
      select('visionHours', 'Хранить оригиналы', [[1, '1 час'], [6, '6 часов'], [24, '24 часа'], [48, '48 часов'], [72, '72 часа']], data.settings.hours, 'hours'),
      select('visionDetail', 'Детализация', [['normal', 'обычная'], ['high', 'высокая: мелкий текст, больше токенов']], data.settings.detail, 'detail'),
      Object.assign(document.createElement('p'), { className: 'hint', textContent: `За 7 дней: запросов к Gemini с изображениями ${used.r}, токенов ${used.t}; загружено и снято изображений ${used.i}. Сейчас хранится: ${stored.count} (${Math.round(stored.bytes / 1024)} КБ)${data.settings.encrypted ? ', зашифровано Windows' : ''}.` }),
      purge,
    );
  }

  // ---------- кнопки и события ----------

  function render() { // по /api/state: какие кнопки показать
    const state = getState();
    const on = supported();
    $('attachBtn').hidden = !on;
    $('screenBtn').hidden = !(on && state.pc_control && 'vision_screen' in state.permissions);
  }

  $('attachBtn').onclick = () => { if (ready()) $('attachFile').click(); };
  $('attachFile').onchange = (e) => { add([...e.target.files], 'upload'); e.target.value = ''; };
  $('screenBtn').onclick = screen;
  $('screenTake').onclick = capture;
  $('screenCrop').onclick = crop;
  $('screenUse').onclick = useShot;
  $('screenAgain').onclick = () => { shotReset(); $('screenStep1').hidden = false; $('screenStep2').hidden = true; };
  $('screenClose').onclick = () => { shotReset(); $('screenDlg').close(); };
  $('screenDlg').onclose = () => shotReset();
  $('imageClose').onclick = () => $('imageDlg').close();
  cropEvents();
  // Вставка — только явная: Ctrl+V в поле ввода, и только если в буфере изображение (текст вставляется как обычно).
  $('text').addEventListener('paste', (e) => {
    const files = [...(e.clipboardData?.files || [])].filter((f) => f.type.startsWith('image/'));
    if (!files.length || !supported()) return;
    e.preventDefault();
    add(files, 'clipboard');
  });
  // Перетаскивание на поле ввода.
  const composer = document.querySelector('.composer');
  const hasFiles = (e) => [...(e.dataTransfer?.types || [])].includes('Files');
  composer.addEventListener('dragover', (e) => { if (!hasFiles(e) || !supported()) return; e.preventDefault(); composer.classList.add('drop'); });
  composer.addEventListener('dragleave', () => composer.classList.remove('drop'));
  composer.addEventListener('drop', (e) => {
    composer.classList.remove('drop');
    if (!hasFiles(e) || !supported()) return;
    e.preventDefault();
    add([...e.dataTransfer.files], 'upload');
  });

  return { pending, sent, reset, thumbs, render, settings };
};

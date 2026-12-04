// JARVIS Live на ПК: разговор в реальном времени (server/LIVE.md). Микрофон — только пока открыт этот экран и идёт
// сессия; после закрытия, ошибки или обрыва сам не включается и не переподключается. Звук нигде не сохраняется.
const Live = (app) => {
  const $ = (id) => document.getElementById(id);
  const LOOK = { connecting: 'wait', listening: 'listening', processing: 'thinking', speaking: 'speaking',
    interrupted: 'listening', waiting_confirmation: 'confirm', reconnecting: 'wait', closed: 'off', error: 'error' };
  const TITLE = { connecting: 'Подключаюсь', listening: 'Слушаю', processing: 'Думаю', speaking: 'Говорю',
    interrupted: 'Слушаю', waiting_confirmation: 'Жду кнопку', reconnecting: 'Переподключаюсь', closed: 'Завершено',
    error: 'Ошибка' };
  const HINT = { listening: 'Говорите. Можно перебивать.', speaking: 'Заговорите, чтобы перебить.',
    waiting_confirmation: 'Нажмите кнопку. Голосом подтвердить нельзя.' };
  const BATCH = 5;            // кадров по 20 мс в одном сообщении: 100 мс звука
  const MAX_AHEAD = 8;        // секунд ответа в очереди воспроизведения, не больше
  const L = { ws: null, stream: null, mic: null, out: null, playAt: 0, sources: new Set(), muted: false,
    screen: false, level: 0, pending: [], open: false, pause: null, state: 'closed' };

  JarvisOrb.follow(JarvisOrb.make($('liveIcon')), $('live'), 'data-live', (v) => LOOK[v] || 'idle', () => L.level);

  function show(state, hint) {
    L.state = state;
    $('live').dataset.live = state;
    $('liveTitle').textContent = TITLE[state] || state;
    if (hint !== undefined) $('liveHint').textContent = hint;
    else if (HINT[state]) $('liveHint').textContent = HINT[state];
    $('liveMicIcon').replaceChildren(Icons.make(L.muted ? 'micOff' : 'mic'));
  }

  async function open() {
    if (L.open) return;
    if (app.store.get('liveConsent') !== '1') {
      const ok = window.confirm('В режиме Live ваш голос в реальном времени передаётся в Gemini Live API (Google). '
        + 'Это может расходовать платную квоту. Камера и экран не включаются без отдельной кнопки. Продолжить?');
      if (!ok) return;
      app.store.set('liveConsent', '1');
    }
    L.open = true;
    L.muted = false;
    L.screen = false;
    for (const id of ['liveSaid', 'liveAnswer', 'liveAsk', 'liveMeter']) $(id).replaceChildren();
    $('liveScreen').hidden = !app.isLocal();
    $('liveScreen').textContent = 'Показать экран';
    $('live').hidden = false;
    $('menu').inert = $('page').inert = true;
    show('connecting', 'Проверяю, доступен ли Live…');
    let ticket;
    try {
      const status = await (await app.api('/api/live/status')).json();
      if (!status.available) return fallback(status.reason);
      $('liveMeter').textContent = status.cost_note || ''; // длинные сессии дороже: предупреждение до начала
      const count = app.isLocal() ? status.monitors || 0 : 0;
      $('liveMonitor').replaceChildren(...Array.from({ length: count }, (_, i) =>
        Object.assign(document.createElement('option'), { value: i + 1, textContent: 'Монитор ' + (i + 1) })));
      $('liveMonitor').hidden = count < 2;
      ticket = (await (await app.api('/api/live/ticket', { method: 'POST' })).json()).ticket;
    } catch (e) {
      return fallback(e?.status === 404 ? 'Сервер не поддерживает Live: обновите его.' : app.explain(e));
    }
    if (!L.open) return;
    // «Джарвис» на этом ПК молчит, пока говорим здесь (та же пауза, что у обычного разговора).
    L.pause = new WakePause(app.api, () => {});
    L.pause.take(app.isLocal());
    const url = new URL(app.serverUrl());
    url.protocol = url.protocol === 'https:' ? 'wss:' : 'ws:';
    url.pathname = url.pathname.replace(/\/+$/, '') + '/api/live/ws';
    url.search = '?ticket=' + encodeURIComponent(ticket);
    const ws = new WebSocket(url);
    ws.binaryType = 'arraybuffer';
    L.ws = ws;
    ws.onopen = async () => {
      ws.send(JSON.stringify({ type: 'start', chat_id: app.sessionId() }));
      try { await startMic(); } catch { end('Микрофон недоступен: проверьте устройство и разрешение браузера.', true); }
    };
    ws.onmessage = (e) => (typeof e.data === 'string' ? event(JSON.parse(e.data)) : play(e.data));
    ws.onclose = () => { if (L.ws === ws) end('Соединение закрыто.'); };
  }

  function fallback(reason) {
    show('error', reason || 'Live недоступен.');
    const b = app.button('Обычный режим', () => { close(); app.store.set('voiceMode', 'standard'); app.standard(); });
    $('liveAsk').replaceChildren(b); // повтора уже сказанного нет: обычный режим начинается с нуля
  }

  // ---------- микрофон: PCM16 16 кГц (mic-worklet.js), с эхоподавлением браузера ----------
  async function startMic() {
    L.stream = await navigator.mediaDevices.getUserMedia({
      audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true, channelCount: 1 } });
    if (!L.open) return stopMic();
    L.mic = new AudioContext({ sampleRate: 16000 });
    await L.mic.audioWorklet.addModule('mic-worklet.js?v=10');
    const node = new AudioWorkletNode(L.mic, 'mic-frames');
    L.mic.createMediaStreamSource(L.stream).connect(node);
    node.port.onmessage = ({ data }) => {
      let sum = 0;
      for (const v of data) sum += v * v;
      if (!L.sources.size) L.level = Math.min(1, Math.sqrt(sum / data.length) / 6000); // настоящая громкость
      if (L.muted || L.ws?.readyState !== 1) return;
      L.pending.push(data);
      if (L.pending.length < BATCH) return;
      const all = new Int16Array(L.pending.reduce((n, f) => n + f.length, 0));
      let at = 0;
      for (const f of L.pending) { all.set(f, at); at += f.length; }
      L.pending = [];
      if (L.ws.bufferedAmount < 64000) L.ws.send(all.buffer); // сеть не успевает — старое не копится
    };
    L.stream.getAudioTracks()[0].onended = () => end('Микрофон отключился.', true);
  }

  function stopMic() {
    L.stream?.getTracks().forEach((t) => t.stop());
    L.mic?.close().catch(() => {});
    L.stream = L.mic = null;
    L.pending = [];
  }

  // ---------- ответ: PCM16 24 кГц, играет по мере получения ----------
  function play(buffer) {
    if (!L.open) return;
    if (!L.out) L.out = new AudioContext({ sampleRate: 24000 });
    const pcm = new Int16Array(buffer);
    const now = L.out.currentTime;
    if (L.playAt - now > MAX_AHEAD) return;
    const data = new Float32Array(pcm.length);
    let sum = 0;
    for (let i = 0; i < pcm.length; i++) { data[i] = pcm[i] / 32768; sum += data[i] * data[i]; }
    const audio = L.out.createBuffer(1, data.length, 24000);
    audio.copyToChannel(data, 0);
    const source = L.out.createBufferSource();
    source.buffer = audio;
    source.connect(L.out.destination);
    L.playAt = Math.max(L.playAt, now + 0.04);
    source.start(L.playAt);
    L.playAt += audio.duration;
    L.sources.add(source);
    L.level = Math.min(1, Math.sqrt(sum / data.length) * 4);
    source.onended = () => { L.sources.delete(source); if (!L.sources.size) L.level = 0; };
  }

  function stopPlayback() {
    for (const s of L.sources) { try { s.stop(); } catch {} }
    L.sources.clear();
    L.playAt = 0;
    L.level = 0;
  }

  // ---------- события сервера ----------
  function event(m) {
    if (m.type === 'state') show(m.state);
    else if (m.type === 'transcript') $(m.role === 'user' ? 'liveSaid' : 'liveAnswer').textContent = m.text;
    else if (m.type === 'interrupted') stopPlayback();
    else if (m.type === 'confirm') $('liveAsk').replaceChildren(...m.items.map(ask));
    else if (m.type === 'usage') meter(m);
    else if (m.type === 'warning' || m.type === 'notice') $('liveHint').textContent = m.message;
    else if (m.type === 'muted') show(L.state);
    else if (m.type === 'video') {
      L.screen = m.source === 'screen';
      $('liveScreen').textContent = L.screen ? 'Остановить показ' : 'Показать экран';
      $('liveVideo').hidden = m.source === 'off';
    } else if (m.type === 'task') $('liveHint').textContent = 'Задача запущена. Результат появится в чате.';
    else if (m.type === 'files') { // карточка «Скачать», как в чате; файл ещё не на устройстве
      if (app.files) $('liveResults').replaceChildren(app.files(m.files));
    } else if (m.type === 'studio') { // созданный материал — карточкой, как в чате
      if (app.studio) $('liveResults').replaceChildren(app.studio(m.studio));
    } else if (m.type === 'search') { // те же карточки, что в чате; список живёт до нового поиска
      if (app.cards) $('liveResults').replaceChildren(app.cards(m.search, () => { $('liveHint').textContent = 'Скажите «покажи ещё».'; }));
    } else if (m.type === 'confirmed') { // кнопку нажали здесь или на другом устройстве: итог озвучит модель
      $('liveAsk').replaceChildren();
      $('liveAnswer').textContent = m.text || '';
    }
    else if (m.type === 'error') fallback(m.message);
    else if (m.type === 'closed') end(m.reason);
  }

  const clock = (s) => `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`;
  function meter(m) {
    // null — внутреннего предела нет (выбран «без ограничения» или «длинная сессия»)
    $('liveMeter').textContent = [clock(m.elapsed),
      m.session_left == null ? 'сессия без ограничения' : `до конца сессии ${clock(m.session_left)}`,
      m.daily_left == null ? `сегодня ${Math.round((m.used_today || 0) / 60)} мин` : `сегодня осталось ${Math.floor(m.daily_left / 60)} мин`]
      .join(' · ');
  }

  function ask(item) {
    const box = document.createElement('div');
    box.className = 'ask';
    box.textContent = item.text; // без разметки
    const row = document.createElement('div');
    row.className = 'row';
    for (const [label, approve] of [['Отмена', false], ['Разрешить', true]]) {
      row.append(app.button(label, async () => {
        box.remove();
        try {
          const r = await (await app.api('/api/confirm', { method: 'POST', headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ id: item.id, approve }) })).json();
          $('liveAnswer').textContent = r.reply_text || '';
        } catch (e) { $('liveAnswer').textContent = app.explain(e); }
        app.sync();
      }));
    }
    box.append(row);
    return box;
  }

  // ---------- кнопки ----------
  function send(data) { if (L.ws?.readyState === 1) L.ws.send(JSON.stringify(data)); }
  $('liveMic').onclick = () => { L.muted = !L.muted; L.pending = []; send({ type: L.muted ? 'mute' : 'unmute' }); show(L.state); };
  $('liveEnd').onclick = () => close();
  $('liveStd').onclick = () => { close(); app.store.set('voiceMode', 'standard'); app.standard(); };
  $('liveScreen').onclick = () => {
    if (!L.screen && !window.confirm('Кадры выбранного экрана (не чаще раза в секунду) будут передаваться в Gemini, '
      + 'пока показ включён. Включить?')) return;
    send({ type: 'video', source: L.screen ? 'off' : 'screen', monitor: Number($('liveMonitor').value) || 1 });
  };
  $('liveImage').onclick = () => $('liveFile').click();
  $('liveFile').onchange = async (e) => {
    const file = e.target.files[0];
    e.target.value = '';
    if (!file) return;
    if (file.size > 7 * 1024 * 1024) return void ($('liveHint').textContent = 'Изображение больше 7 МБ.');
    const data = await new Promise((ok) => { const r = new FileReader(); r.onload = () => ok(String(r.result).split(',')[1]); r.readAsDataURL(file); });
    send({ type: 'image', data });
    $('liveHint').textContent = 'Изображение отправлено в Gemini. Спросите о нём голосом.';
  };
  document.addEventListener('keydown', (e) => { if (e.key === 'Escape' && L.open) close(); });
  document.addEventListener('visibilitychange', () => { if (document.hidden && L.open) close(); });

  function end(reason, hard) {
    const ws = L.ws;
    L.ws = null;
    if (ws && ws.readyState <= 1) { try { ws.send(JSON.stringify({ type: 'end' })); } catch {} ws.close(); }
    stopMic();
    stopPlayback();
    L.out?.close().catch(() => {});
    L.out = null;
    L.pause?.release();
    L.pause = null;
    $('liveVideo').hidden = true;
    if (L.open) show(hard ? 'error' : 'closed', reason || 'Разговор завершён.');
  }

  function close() {
    end();
    L.open = false;
    $('liveResults').replaceChildren();
    $('live').hidden = true;
    $('menu').inert = $('page').inert = false;
    app.sync();
  }

  // ---------- настройки пределов (окно «Настройки») ----------
  const MINUTES = (v) => (v === 0 ? 'без внутреннего ограничения' : v < 60 ? `${v} мин` : `${v / 60} ч`);
  async function settings() {
    const box = $('liveSettings');
    let data;
    try { data = await (await app.api('/api/live/settings', { signal: AbortSignal.timeout(10000) })).json(); }
    catch (e) {
      box.replaceChildren(Object.assign(document.createElement('p'), { className: 'hint',
        textContent: e?.status === 404 ? 'Сервер не поддерживает Live.' : app.explain(e) }));
      return;
    }
    if (!data.choices) { // прежний сервер: пределы задаются только в .env
      box.replaceChildren(Object.assign(document.createElement('p'), { className: 'hint', textContent: 'Обновите сервер, чтобы менять пределы Live.' }));
      return;
    }
    const hint = (text) => Object.assign(document.createElement('p'), { className: 'hint', textContent: text });
    const note = hint(data.cost_note || '');
    const select = (key, label, title) => {
      const wrap = document.createElement('label');
      wrap.className = 'inline';
      const s = document.createElement('select');
      data.choices[key].forEach((v) => s.append(new Option(title(v), v, false, v === data[key])));
      s.onchange = async () => {
        try {
          const r = await (await app.api('/api/live/settings', { method: 'PATCH', headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ [key]: Number(s.value) }) })).json();
          Object.assign(data, r);
          note.textContent = r.cost_note || '';
        } catch (e) { app.toast?.(app.explain(e)); }
      };
      wrap.append(label + ' ', s);
      return wrap;
    };
    let used = '';
    try {
      const u = await (await app.api('/api/live/usage', { signal: AbortSignal.timeout(10000) })).json();
      used = `Сегодня в Live: ${Math.round((u.today?.connect_seconds || 0) / 60)} мин.`;
    } catch {}
    box.replaceChildren(
      select('max_daily_minutes', 'В день', MINUTES),
      select('max_session_minutes', 'Одна сессия', (v) => (v === 0 ? 'длинная (с переподключением)' : `${v} мин`)),
      select('idle_timeout_seconds', 'Завершать при тишине через', (v) => `${v / 60} мин`),
      hint((data.spend_cap_minutes ? `Предел расходов администратора: ${MINUTES(data.spend_cap_minutes)} в день. ` : '')
        + 'Соединение Gemini Live длится около 10 минут и продлевается само; закрытая вами сессия сама не возобновляется. ' + used),
      note,
    );
  }

  return { open, close, settings, get active() { return L.open; } };
};

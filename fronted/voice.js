// Разговор голосом, как VoiceActivity в Android: слушает одну фразу, шлёт её в /api/voice, озвучивает ответ и снова
// слушает. Пока идёт запрос или ждут кнопки, микрофон выключен, подтверждения даются только кнопкой. Пока звучит
// ответ, микрофон лишь замечает, что пользователь заговорил («Прерывание»): этот звук не хранится и не отправляется.
// После ответа ждёт продолжения недолго. Сам микрофон после тишины, ошибки или сворачивания не включается.

// Одна фраза с микрофона. Звук живёт только в памяти. После stop() вызовов больше не будет.
class VoiceCapture {
  static TAIL_FRAMES = 15;         // 0,3 с тишины остаётся в конце фразы
  static ASK_FRAMES = 200;         // последние 4 с: по ним ПК судит, закончена ли мысль
  static BOOST = 2;                // микрофоны ПК тише телефонных; влияет только на поиск паузы, не на запись
  static WARM_UP = 25;             // столько нулевых кадров микрофон может отдать при включении

  constructor(on, seconds) { this.on = on; this.silence = seconds * 50; this.stopped = false; }

  async start() {
    try {
      // Звук без обработки, как на телефоне: шумоподавление и автогромкость подстраиваются на ходу, и ровный шум
      // в начале становится похож на короткую фразу. Эхо не мешает: пока Джарвис говорит, микрофон выключен.
      const stream = await navigator.mediaDevices.getUserMedia({
        audio: { echoCancellation: false, noiseSuppression: false, autoGainControl: false, channelCount: 1 },
      });
      if (this.stopped) return stream.getTracks().forEach((t) => t.stop());
      this.stream = stream;
      stream.getTracks().forEach((t) => { t.onended = () => this.fail('Микрофон отключился.'); });
      this.context = new AudioContext({ sampleRate: VAD.RATE });
      await this.context.audioWorklet.addModule('mic-worklet.js?v=10');
      if (this.stopped) return;
      const node = new AudioWorkletNode(this.context, 'mic-frames', { numberOfOutputs: 0, channelCount: 1, channelCountMode: 'explicit' });
      this.vad = new Vad();
      this.before = [];
      this.phrase = [];
      this.total = this.zeros = 0;
      node.port.onmessage = (e) => this.frame(e.data);
      this.context.createMediaStreamSource(stream).connect(node);
      await this.context.resume();
      if (this.stopped) return;
      this.watch = setTimeout(() => { if (!this.total) this.fail('Микрофон не отдаёт звук.'); }, 4000);
      this.on.started();
    } catch (e) {
      const known = {
        NotAllowedError: 'Доступ к микрофону запрещён. Разрешите его для этого окна и повторите.',
        NotFoundError: 'Микрофон не найден.', NotReadableError: 'Микрофон занят другим приложением.',
      };
      this.fail(known[e.name] || 'Не удалось включить микрофон: ' + e.message);
    }
  }

  stop() {
    this.stopped = true;
    clearTimeout(this.watch);
    this.stream?.getTracks().forEach((t) => { t.onended = null; t.stop(); });
    this.context?.close().catch(() => {});
    this.stream = this.context = null;
    this.before = this.phrase = [];
  }

  fail(why) {
    if (this.stopped) return;
    this.stop();
    this.on.failed(why);
  }

  // «Готово»: отправить сказанное, не дожидаясь паузы.
  finish() {
    if (this.stopped || !this.vad) return;
    const event = this.vad.finish();
    if (event === 'finished') return this.ready();
    if (event === 'discarded') this.phrase = [];
    this.on.nothing();
  }

  ready() {
    const extra = Math.max(0, this.vad.quiet - VoiceCapture.TAIL_FRAMES);
    const wav = VoiceCapture.wav(this.phrase.slice(0, this.phrase.length - extra));
    this.stop();
    this.on.phrase(wav);
  }

  // Пауза: спросить ПК, закончена ли мысль. Не ответил вовремя — обычная пауза.
  async ask() {
    if (this.asking) return;
    this.asking = true;
    const pause = this.vad.pauses;
    const said = this.phrase.slice(0, this.phrase.length - (this.vad.quiet - VoiceCapture.TAIL_FRAMES));
    const state = await this.on.paused(VoiceCapture.wav(said.slice(-VoiceCapture.ASK_FRAMES))).catch(() => '');
    this.asking = false;
    if (!this.stopped) this.vad.decide(pause, state);
  }

  frame(samples) {
    if (this.stopped) return;
    const level = Vad.level(samples) * VoiceCapture.BOOST;
    if (!level && !this.total && ++this.zeros <= VoiceCapture.WARM_UP) return; // иначе фоном сочтётся тишина
    const was = this.vad.speech;
    const event = this.vad.add(level);
    if (was) this.phrase.push(samples);
    else if (this.before.push(samples) > VAD.LOOKBACK) this.before.shift();
    if (event === 'started') { this.phrase = this.before; this.before = []; }
    else if (event === 'discarded') this.phrase = [];
    else if (event === 'paused') this.ask();
    else if (event === 'finished') return this.ready();
    // Счётчик идёт и во время шума, который окажется не речью.
    if (++this.total >= this.silence && !this.vad.speech) {
      this.stop();
      return this.on.silence();
    }
    if (this.total % 3 === 0) this.on.level(Math.min(1, Math.sqrt(level / 6000)));
  }

  static wav(frames) {
    const size = frames.length * VAD.FRAME * 2;
    const out = new DataView(new ArrayBuffer(44 + size));
    const text = (at, s) => [...s].forEach((c, i) => out.setUint8(at + i, c.charCodeAt(0)));
    text(0, 'RIFF'); out.setUint32(4, 36 + size, true); text(8, 'WAVEfmt ');
    out.setUint32(16, 16, true); out.setUint16(20, 1, true); out.setUint16(22, 1, true);
    out.setUint32(24, VAD.RATE, true); out.setUint32(28, VAD.RATE * 2, true);
    out.setUint16(32, 2, true); out.setUint16(34, 16, true);
    text(36, 'data'); out.setUint32(40, size, true);
    let at = 44;
    for (const frame of frames) for (const s of frame) { out.setInt16(at, s, true); at += 2; }
    return new Blob([out.buffer], { type: 'audio/wav' });
  }
}

// Слушает, пока звучит ответ, только чтобы заметить речь. Звук не копится и не отправляется: в нём эхо ответа, и
// чужой текст не должен стать командой. Любая неудача молча оставляет клик и Esc.
class BargeIn {
  constructor(spoke) { this.spoke = spoke; this.stopped = false; }

  async start() {
    try {
      const stream = await navigator.mediaDevices.getUserMedia({
        audio: { echoCancellation: true, noiseSuppression: false, autoGainControl: false, channelCount: 1 },
      });
      if (this.stopped) return stream.getTracks().forEach((t) => t.stop());
      this.stream = stream;
      this.context = new AudioContext({ sampleRate: VAD.RATE });
      await this.context.audioWorklet.addModule('mic-worklet.js?v=10');
      if (this.stopped) return;
      const node = new AudioWorkletNode(this.context, 'mic-frames', { numberOfOutputs: 0, channelCount: 1, channelCountMode: 'explicit' });
      const barge = new Barge();
      node.port.onmessage = (e) => {
        if (this.stopped || !barge.add(Vad.level(e.data) * VoiceCapture.BOOST)) return;
        this.stop();
        this.spoke();
      };
      this.context.createMediaStreamSource(stream).connect(node);
      await this.context.resume();
    } catch { this.stop(); }
  }

  stop() {
    this.stopped = true;
    this.stream?.getTracks().forEach((t) => t.stop());
    this.context?.close().catch(() => {});
    this.stream = this.context = null;
  }
}

// Пауза слова «Джарвис» на этом ПК. Обрыв связи и падение окна безопасны: сервер снимает паузу сам.
class WakePause {
  static EVERY = 5000;
  static TRUST = 10000; // дольше без подтверждения микрофон не держим: через 15 с «Джарвис» снова слушает

  constructor(api, change) { this.api = api; this.change = change; this.id = ''; this.ready = false; this.problem = ''; }

  // needed(): сообщил ли сервер, что это окно на том же компьютере.
  take(needed) {
    if (this.id) return;
    this.id = crypto.randomUUID();
    this.ready = !needed;
    this.problem = '';
    this.okAt = 0;
    if (needed) this.beat(this.id);
  }

  get lost() { return Boolean(this.problem); }
  // Прямо перед отправкой: подтверждена ли пауза недавно (после сна компьютера — уже нет).
  fresh(needed) { return !needed || (this.ready && performance.now() - this.okAt < WakePause.TRUST); }

  async beat(id) {
    const asked = performance.now();
    try {
      const r = await this.api('/api/wake/pause', {
        method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ id }),
        signal: AbortSignal.timeout(4500),
      });
      const data = await r.json();
      if (this.id !== id) return this.drop(id);
      this.okAt = asked;
      this.ready = data.ready;
      this.problem = '';
    } catch (e) {
      if (this.id !== id) return;
      if (e.status || !this.okAt || performance.now() - this.okAt > WakePause.TRUST) {
        this.ready = false;
        this.problem = e.status ? String(e.detail || `Ошибка сервера ${e.status}.`) : 'Нет связи с ассистентом на компьютере.';
      }
    }
    if (!this.problem) this.timer = setTimeout(() => this.beat(id), this.ready ? WakePause.EVERY : 700);
    this.change();
  }

  release() {
    const id = this.id;
    clearTimeout(this.timer);
    this.id = '';
    this.ready = false;
    this.problem = '';
    if (id && this.okAt) this.drop(id);
  }

  drop(id) {
    this.api('/api/wake/resume', {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ id }), keepalive: true,
    }).catch(() => {});
  }
}

// app: api, explain, sessionId, sync, rate, isLocal, began(time), hush, barge() — включено ли «Прерывание»,
// followUp() — сколько секунд ждать продолжения, stopSpeech() — «стоп озвучка»
const Voice = (app) => {
  const $ = (id) => document.getElementById(id);
  const MAX_UNHEARD = 3;
  const FIRST_SECONDS = 30; // сколько ждать первой фразы; после ответа — app.followUp()
  const ECHO_PAUSE = 350; // хвост своего же голоса в микрофон не попадает
  const synth = window.speechSynthesis;
  const V = { open: false, micOn: true, failed: false, busy: false, speaking: false, muted: false, unheard: 0,
    capture: null, live: false, run: 0, speech: 0, offReason: '', timer: null, barge: null, follow: false };
  const pause = new WakePause(app.api, () => next());
  const local = () => app.isLocal();

  // Единственное место, решающее, что происходит дальше. Вызывается после любой перемены.
  function next() {
    if (!V.open || document.hidden) return;
    if (!V.speaking || !V.micOn || V.failed || pause.lost) stopBarge();
    if (pause.lost && !V.busy && !V.failed && V.micOn) fail(pause.problem);
    if (!V.busy && !V.speaking && !V.failed && V.micOn && !pause.lost) pause.take(local());
    if (V.busy) {
      stopCapture();
      display('thinking', 'Думаю…', V.muted ? 'Ответ не буду озвучивать: он появится на экране.' : 'Клик или Esc — не озвучивать ответ.');
    } else if (V.speaking) {
      stopCapture();
      display('speaking', 'Говорю', V.micOn && !V.failed && app.barge() ? 'Заговорите, чтобы перебить, или нажмите Esc.' : 'Клик или Esc — перебить.');
    } else if (V.failed) {
      stopCapture();
      display('error', 'Ошибка', 'Микрофон выключен. Нажмите на эмблему, чтобы продолжить.');
    } else if ($('voiceAsk').children.length) {
      stopCapture();
      display('confirm', 'Жду кнопку', 'Нажмите кнопку. Голосом подтвердить нельзя.');
    } else if (!V.micOn) {
      stopCapture();
      display('off', 'Выключен', V.offReason + ' Нажмите на эмблему, чтобы включить.');
    } else if (!pause.ready) {
      stopCapture();
      display('wait', 'Готовлюсь', 'Жду, пока «Джарвис» на компьютере освободит микрофон.');
    } else {
      display(V.live ? 'listening' : 'wait', V.live ? 'Слушаю' : 'Готовлюсь',
        V.live ? 'Говорите. Паузу я замечу сам.' : 'Включаю микрофон.');
      if (!V.capture && !V.timer) V.timer = setTimeout(listen, ECHO_PAUSE);
    }
    const wanted = V.micOn && !V.failed;
    $('voiceMicIcon').replaceChildren(Icons.make(wanted ? 'mic' : 'micOff'));
    $('voiceMic').title = wanted ? 'Выключить микрофон' : 'Включить микрофон';
    $('voiceMic').setAttribute('aria-label', $('voiceMic').title);
  }

  let face = '';
  function display(state, title, hint) {
    if (face !== state) {
      face = state;
      $('voice').dataset.voice = state;
      const label = { listening: 'Готово', speaking: 'Перебить', thinking: 'Не озвучивать', off: 'Включить', error: 'Включить' }[state];
      $('voiceDone').textContent = label || 'Готово';
      $('voiceDone').disabled = !label; // ждут кнопки подтверждения: «Готово» ничего не подтверждает
      if (state !== 'listening') $('voiceOrb').style.setProperty('--loud', 0);
    }
    if ($('voiceTitle').textContent !== title) $('voiceTitle').textContent = title;
    $('voiceHint').textContent = hint;
  }

  function tap() {
    if (V.speaking) stopSpeaking();
    else if (V.busy) V.muted = true; // запрос уже на компьютере и выполнится; отменяется только озвучка
    else if (V.failed || (!V.micOn && !$('voiceAsk').children.length)) turnOn();
    else return;
    next();
  }
  function turnOn() { V.micOn = true; V.failed = false; V.unheard = 0; V.follow = false; if (pause.lost) pause.release(); }
  function turnOff(why) { V.micOn = false; V.offReason = why; stopCapture(); }
  function fail(why) {
    turnOff('Микрофон выключен после ошибки.');
    V.failed = true;
    $('voiceAnswer').textContent = why;
  }

  // ---------- микрофон ----------
  function listen() {
    V.timer = null;
    if (!V.open || document.hidden || V.busy || V.speaking || V.failed || !V.micOn || V.capture
      || !pause.ready || $('voiceAsk').children.length) return;
    if (!window.isSecureContext || !navigator.mediaDevices?.getUserMedia || !window.AudioWorkletNode) {
      fail('Микрофон доступен только через localhost или HTTPS.');
      return next();
    }
    const capture = new VoiceCapture({
      started: () => { V.live = true; next(); },
      level: (value) => $('voiceOrb').style.setProperty('--loud', value.toFixed(2)),
      paused: async (wav) => (await (await app.api('/api/voice/pause', {
        method: 'POST', headers: { 'Content-Type': 'audio/wav' }, body: wav, signal: AbortSignal.timeout(2000),
      })).json()).state,
      phrase: (wav) => { forget(); send(wav); },
      nothing: () => { $('voiceHint').textContent = 'Пока ничего не слышно. Скажите и нажмите «Готово».'; },
      silence: () => { forget(); turnOff('Долго было тихо.'); next(); },
      failed: (why) => { forget(); fail(why); next(); },
    }, V.follow ? app.followUp() : FIRST_SECONDS);
    const forget = () => { if (V.capture === capture) { V.capture = null; V.live = false; } };
    V.capture = capture;
    capture.start();
  }
  function stopCapture() {
    clearTimeout(V.timer);
    V.timer = null;
    V.capture?.stop();
    V.capture = null;
    V.live = false;
  }

  // ---------- прерывание ----------
  function startBarge() {
    if (V.barge || !V.open || document.hidden || !V.speaking || V.busy || !V.micOn || V.failed || !app.barge()
      || !pause.fresh(local()) || !navigator.mediaDevices?.getUserMedia || !window.AudioWorkletNode) return;
    V.barge = new BargeIn(() => {
      V.barge = null;
      if (!V.speaking) return;
      stopSpeaking();
      app.stopSpeech(); // тем же путём, что кнопка «стоп»: замолчит и ПК, и остальные устройства
      next();
    });
    V.barge.start();
  }
  function stopBarge() { V.barge?.stop(); V.barge = null; }

  // ---------- запросы ----------
  // Один за раз. Любая неудача, включая 429, выключает микрофон: повторы тратили бы квоту.
  async function request(path, options, done) {
    const run = V.run;
    const asked = performance.now();
    V.busy = true;
    V.muted = false;
    next();
    let data = null;
    let problem = '';
    try {
      data = await (await app.api(path, { method: 'POST', signal: AbortSignal.timeout(180000), ...options })).json();
    } catch (e) {
      if (e.status === 429 || e.status === 401 || e.status >= 500) problem = app.explain(e);
      else if (e.status) problem = String(e.detail || `Ошибка сервера ${e.status}.`);
      else problem = 'Нет связи с компьютером. Если запрос успел дойти, он мог выполниться.';
    }
    if (run === V.run) { // иначе разговор уже закрыт: ответ останется в чате
      V.busy = false;
      V.follow = !problem; // окно продолжения — только после ответа
      if (problem) fail(problem);
      else done(data, asked);
      next();
    }
    app.sync(true);
  }

  function send(wav) {
    if (!pause.fresh(local())) { // сон компьютера или обрыв: «Джарвис» мог услышать эту же фразу
      fail('Пауза «Джарвиса» прервалась, фраза не отправлена. Повторите её.');
      pause.release();
      return next();
    }
    const body = new FormData();
    body.append('audio', wav, 'voice.wav');
    body.append('session_id', app.sessionId());
    request('/api/voice', { body }, (data, asked) => {
      if (!data.transcript) { // шум: не озвучиваем, а после нескольких подряд замолкаем
        $('voiceSaid').textContent = '';
        $('voiceAnswer').textContent = data.reply_text;
        if (++V.unheard >= MAX_UNHEARD) turnOff('Несколько раз подряд не расслышал.');
        return;
      }
      V.unheard = 0;
      $('voiceSaid').textContent = data.transcript;
      $('voiceAsk').replaceChildren(...(data.confirm || []).map(ask));
      results(data.search);
      if (data.files?.length && app.files) $('voiceResults').replaceChildren(app.files(data.files)); // «Скачать»
      if (data.studio?.length && app.studio) $('voiceResults').append(app.studio(data.studio)); // созданный файл
      answer(data.reply_text, asked);
      $('voiceAsk').lastElementChild?.scrollIntoView({ block: 'nearest' }); // кнопки видны и под длинным ответом
    });
  }

  // Карточки поиска — те же, что в чате; остаются, пока выбирают, и меняются только новым поиском.
  function results(found) {
    if (!found?.items?.length || !app.cards) return;
    $('voiceResults').replaceChildren(app.cards(found, () => { $('voiceHint').textContent = 'Скажите «покажи ещё».'; }));
  }

  function answer(text, asked) {
    $('voiceAnswer').replaceChildren();
    Markup.render($('voiceAnswer'), text);
    if (!V.muted && !document.hidden) say(text, asked);
  }

  function ask(item) {
    const box = document.createElement('div');
    box.className = 'ask';
    box.textContent = item.text; // без разметки
    box.onclick = (e) => e.stopPropagation();
    const row = document.createElement('div');
    row.className = 'row';
    for (const [label, approve] of [['Отмена', false], ['Разрешить', true]]) {
      const b = document.createElement('button');
      b.type = 'button';
      b.className = 'btn';
      b.textContent = label;
      b.onclick = () => {
        if (V.busy) return;
        stopSpeaking();
        box.remove();
        V.failed = false;
        request('/api/confirm', {
          headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ id: item.id, approve }),
        }, (data, asked) => {
          results(data.search);
          answer(data.reply_text, asked);
          if (data.files?.length && app.files) $('voiceResults').replaceChildren(app.files(data.files));
          if (data.studio?.length && app.studio) $('voiceResults').append(app.studio(data.studio));
        });
      };
      row.append(b);
    }
    box.append(row);
    return box;
  }

  // ---------- озвучка ----------
  let parts = []; // ссылки: иначе браузер может выбросить фразу и не сообщить о её конце

  function say(text, asked) {
    const words = Markup.plain(text);
    if (!words || !synth) return;
    const mine = ++V.speech;
    V.speaking = true;
    app.began(asked);
    const russian = /[а-яё]/i.test(words);
    const voices = synth.getVoices().filter((v) => v.lang.startsWith(russian ? 'ru' : 'en'));
    const voice = voices.find((v) => v.localService) || voices[0];
    synth.cancel();
    parts = split(words).map((piece) => {
      const u = new SpeechSynthesisUtterance(piece);
      u.lang = russian ? 'ru-RU' : 'en-US';
      if (voice) u.voice = voice;
      u.rate = app.rate();
      u.onerror = () => spoken(mine);
      return u;
    });
    parts[0].onstart = () => { if (mine === V.speech) startBarge(); }; // эхо меряется, когда звук уже идёт
    parts.at(-1).onend = () => spoken(mine);
    parts.forEach((u) => synth.speak(u));
    watchEnd(mine);
    watchStop(mine, asked);
  }

  // Короткими частями: длинные фразы браузер иногда обрывает.
  function split(words) {
    const out = [];
    while (words.length > 220) {
      const head = words.slice(0, 220);
      const cut = Math.max(head.lastIndexOf('\n'), head.lastIndexOf('. ') + 1, head.lastIndexOf('! ') + 1, head.lastIndexOf('? ') + 1);
      const at = cut > 40 ? cut : Math.max(head.lastIndexOf(' '), 0) || 220;
      out.push(words.slice(0, at));
      words = words.slice(at);
    }
    out.push(words);
    return out.filter((piece) => piece.trim());
  }

  function spoken(mine) {
    if (!V.speaking || mine !== V.speech) return;
    V.speaking = false;
    stopBarge();
    synth.cancel(); // после ошибки в середине не должно звучать продолжение
    next();
  }

  // На случай, если браузер не сообщит о конце.
  async function watchEnd(mine) {
    await new Promise((r) => setTimeout(r, 2500));
    for (let quiet = 0; V.speaking && mine === V.speech;) {
      quiet = synth.speaking || synth.pending ? 0 : quiet + 1;
      if (quiet >= 3) return spoken(mine);
      await new Promise((r) => setTimeout(r, 500));
    }
  }

  // «Стоп озвучка» с другого устройства.
  async function watchStop(mine, asked) {
    let seen = 0;
    try {
      while (V.speaking && mine === V.speech) {
        const at = performance.now();
        const data = await (await app.api('/api/tts/wait?seen=' + seen, { signal: AbortSignal.timeout(10000) })).json();
        const stopped = performance.now() - (data.stopped_ago ?? Infinity) * 1000;
        if (data.stop_id > seen && stopped > asked) {
          if (V.speaking && mine === V.speech) { stopSpeaking(); next(); }
          return;
        }
        seen = Math.max(seen, data.stop_id);
        if (performance.now() - at < 200) await new Promise((r) => setTimeout(r, 200));
      }
    } catch { /* нет связи или прежний сервер: остаются клик и Esc */ }
  }

  function stopSpeaking() {
    V.speech++;
    V.speaking = false;
    stopBarge();
    synth?.cancel();
    setTimeout(() => { if (!V.speaking) synth?.cancel(); }, 60); // фраза могла только начинаться
  }

  // ---------- жизнь экрана ----------
  // Другие вкладки этого браузера молчат, пока идёт разговор.
  const channel = window.BroadcastChannel ? new BroadcastChannel('jarvis-voice') : null;
  let others = 0;
  if (channel) channel.onmessage = (e) => { others = e.data ? performance.now() + 9000 : 0; if (e.data) app.hush(); };
  setInterval(() => { if (V.open && !document.hidden) channel?.postMessage(true); }, 3000);

  function open() {
    if (V.open) return;
    Object.assign(V, { open: true, micOn: true, failed: false, busy: false, speaking: false, muted: false, unheard: 0, follow: false, run: V.run + 1 });
    app.hush();
    channel?.postMessage(true);
    for (const id of ['voiceSaid', 'voiceAnswer', 'voiceAsk']) $(id).replaceChildren();
    face = '';
    $('voice').hidden = false;
    $('menu').inert = $('page').inert = true;
    $('voiceOrb').focus({ preventScroll: true });
    next();
  }

  function close() {
    if (!V.open) return;
    V.open = false;
    V.run++;
    V.busy = false;
    stopCapture();
    stopSpeaking();
    pause.release();
    channel?.postMessage(false);
    $('voice').hidden = true;
    $('menu').inert = $('page').inert = false;
    $('talk').focus({ preventScroll: true });
    app.sync(true);
  }

  $('voice').onclick = tap;
  $('voiceOrb').onclick = (e) => { e.stopPropagation(); tap(); };
  $('voiceMic').onclick = (e) => {
    e.stopPropagation();
    if (V.micOn && !V.failed) turnOff('Вы выключили его.');
    else turnOn();
    next();
  };
  $('voiceDone').onclick = (e) => { e.stopPropagation(); if (V.capture && V.live) V.capture.finish(); else tap(); };
  $('voiceExit').onclick = (e) => { e.stopPropagation(); close(); };
  document.addEventListener('keydown', (e) => {
    if (V.open && e.key === 'Escape' && !e.repeat && (V.speaking || V.busy)) tap();
  });
  document.addEventListener('visibilitychange', () => {
    if (!V.open) return;
    if (document.hidden) {
      if (V.micOn) turnOff('Окно было свёрнуто.');
      stopCapture();
      stopSpeaking();
      pause.release();
    } else {
      if (!pause.id) pause.take(local());
      next();
    }
  });
  window.addEventListener('pagehide', () => { if (V.open) close(); });

  return { open, close, get active() { return V.open; }, get quiet() { return V.open || performance.now() < others; } };
};

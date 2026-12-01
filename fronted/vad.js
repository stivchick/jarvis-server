// Где в звуке начинается и кончается фраза: те же правила и числа, что в Vad.java (их сверяет test_features.py).
const VAD = {
  RATE: 16000, FRAME: 320, LOOKBACK: 25, WINDOW: 12, NEEDED: 8, END_QUIET: 100, MIN_VOICED: 12, MAX_FRAMES: 3000,
  MIN_START: 400, MIN_KEEP: 260, MAX_START_FLOOR: 1500, BUCKETS: 6, BUCKET_FRAMES: 25,
  ASK_QUIET: 35, END_DONE: 75, END_MORE: 150, RESUME: 10, RESUME_LOUD: 4,
};

class Vad {
  constructor() {
    this.mins = new Array(VAD.BUCKETS).fill(Infinity);
    this.recent = new Array(VAD.WINDOW).fill(false);
    this.lead = new Array(VAD.WINDOW).fill(0);
    this.levels = [];
    this.bucket = this.inBucket = this.frames = this.quiet = 0;
    this.again = new Array(VAD.RESUME).fill(false);
    this.voice = this.pauses = 0;
    this.limit = VAD.END_QUIET;
    this.speech = false;
  }

  static level(samples) {
    let sum = 0;
    for (const s of samples) sum += s * s;
    return samples.length ? Math.sqrt(sum / samples.length) : 0;
  }

  // Громкость кадра -> '', 'started', 'paused' (возможно, конец), 'finished' (отправить), 'discarded' (шум).
  add(level) {
    const floor = this.track(level);
    if (!this.speech) {
      const slot = this.frames++ % VAD.WINDOW;
      this.recent[slot] = level > Math.max(VAD.MIN_START, Math.min(floor, VAD.MAX_START_FLOOR) * 3);
      this.lead[slot] = level;
      if (this.recent.filter(Boolean).length < VAD.NEEDED) return '';
      this.speech = true;
      this.quiet = 0;
      this.levels = this.lead.map((_, i) => this.lead[(this.frames + i) % VAD.WINDOW]);
      this.again.fill(false);
      this.voice = Math.max(...this.levels) / 2;
      this.limit = VAD.END_QUIET;
      return 'started';
    }
    this.levels.push(level);
    // Паузу прерывает только речь: заметно громче фона и дольше щелчка.
    const loud = level > Math.max(VAD.MIN_KEEP, floor * 2, this.voice * 0.3);
    if (loud) this.voice += (level - this.voice) * (level > this.voice ? 0.05 : 0.002);
    this.again[this.levels.length % VAD.RESUME] = loud;
    if (loud && this.again.filter(Boolean).length >= VAD.RESUME_LOUD) {
      if (this.quiet >= VAD.ASK_QUIET) this.pauses++; // ответ про прежнюю паузу уже не нужен
      this.limit = VAD.END_QUIET;
      this.quiet = 0;
    } else this.quiet++;
    if (this.quiet < this.limit && this.levels.length < VAD.MAX_FRAMES) {
      return this.quiet === VAD.ASK_QUIET && this.voiced(Math.max(VAD.MIN_KEEP, floor * 2.5)) ? 'paused' : '';
    }
    // Окончательная проверка по фону, который виден уже после фразы: ровный шум её не пройдёт.
    return this.close(Math.max(VAD.MIN_KEEP, floor * 2.5));
  }

  // Что решил ПК про паузу с этим номером: мысль закончена ('done') или нет ('more').
  decide(pause, state) {
    if (!this.speech || pause !== this.pauses || this.quiet < VAD.ASK_QUIET) return;
    this.limit = state === 'done' ? VAD.END_DONE : state === 'more' ? VAD.END_MORE : VAD.END_QUIET;
  }

  // Фразу закончил сам пользователь. Фон уже не уточнить, поэтому отсекаются только щелчки и тишина.
  finish() { return this.speech ? this.close(VAD.MIN_KEEP) : ''; }

  close(threshold) {
    const voiced = this.voiced(threshold);
    this.pauses++;
    this.speech = false;
    this.recent.fill(false);
    this.lead.fill(0);
    return voiced ? 'finished' : 'discarded';
  }

  voiced(threshold) { return this.levels.filter((one) => one > threshold).length >= VAD.MIN_VOICED; }

  track(level) {
    this.mins[this.bucket] = Math.min(this.mins[this.bucket], level);
    const floor = Math.min(...this.mins);
    if (++this.inBucket === VAD.BUCKET_FRAMES) {
      this.inBucket = 0;
      this.bucket = (this.bucket + 1) % VAD.BUCKETS;
      this.mins[this.bucket] = Infinity;
    }
    return floor;
  }
}

// Заговорил ли пользователь поверх ответа: те же правила и числа, что в Barge.java. Громкое эхо порог только
// поднимает, поэтому ошибка — не перебить, а не замолчать зря.
const BARGE = { WARM: 25, SPAN: 15, LOUD: 12, LEAST: 1200, RATIO: 2 };

class Barge {
  constructor() { this.recent = new Array(BARGE.SPAN).fill(false); this.frames = this.echo = 0; }

  // Громкость кадра -> true, когда пора замолчать.
  add(level) {
    if (this.frames++ < BARGE.WARM) { // в начале ответа только измеряется эхо
      this.echo = Math.max(this.echo, level);
      return false;
    }
    const loud = level > Math.max(BARGE.LEAST, this.echo * BARGE.RATIO);
    this.recent[this.frames % BARGE.SPAN] = loud;
    if (!loud) this.echo = Math.max(this.echo * 0.995, level);
    return this.recent.filter(Boolean).length >= BARGE.LOUD;
  }
}

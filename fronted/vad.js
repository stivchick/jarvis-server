// Где в звуке начинается и кончается фраза: те же правила и числа, что в Vad.java (их сверяет test_features.py).
const VAD = {
  RATE: 16000, FRAME: 320, LOOKBACK: 25, WINDOW: 12, NEEDED: 8, END_QUIET: 60, MIN_VOICED: 12, MAX_FRAMES: 3000,
  MIN_START: 400, MIN_KEEP: 260, MAX_START_FLOOR: 1500, BUCKETS: 6, BUCKET_FRAMES: 25,
};

class Vad {
  constructor() {
    this.mins = new Array(VAD.BUCKETS).fill(Infinity);
    this.recent = new Array(VAD.WINDOW).fill(false);
    this.lead = new Array(VAD.WINDOW).fill(0);
    this.levels = [];
    this.bucket = this.inBucket = this.frames = this.quiet = 0;
    this.speech = false;
  }

  static level(samples) {
    let sum = 0;
    for (const s of samples) sum += s * s;
    return samples.length ? Math.sqrt(sum / samples.length) : 0;
  }

  // Громкость кадра -> '', 'started', 'finished' (отправить) или 'discarded' (шум).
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
      return 'started';
    }
    this.levels.push(level);
    this.quiet = level > Math.max(VAD.MIN_KEEP, floor * 2) ? 0 : this.quiet + 1;
    if (this.quiet < VAD.END_QUIET && this.levels.length < VAD.MAX_FRAMES) return '';
    // Окончательная проверка по фону, который виден уже после фразы: ровный шум её не пройдёт.
    const threshold = Math.max(VAD.MIN_KEEP, floor * 2.5);
    const voiced = this.levels.filter((one) => one > threshold).length;
    this.speech = false;
    this.recent.fill(false);
    this.lead.fill(0);
    return voiced >= VAD.MIN_VOICED ? 'finished' : 'discarded';
  }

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

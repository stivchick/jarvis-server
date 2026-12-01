package app.jarvis.remote;

/**
 * Где в звуке начинается и кончается фраза. Только громкость относительно фона, без Android и библиотек.
 * Фон — самый тихий отрезок за последние 3 секунды: в речи паузы есть всегда, а ровный шум их не даёт,
 * поэтому такой шум быстро сам становится фоном и не отправляется.
 */
final class Vad {
    static final int RATE = 16000;
    static final int FRAME = RATE / 50; // 20 мс

    static final int NONE = 0;
    static final int STARTED = 1;   // началась фраза; в неё входят и последние LOOKBACK кадров
    static final int FINISHED = 2;  // фраза закончена, её стоит отправить
    static final int DISCARDED = 3; // это был шум или щелчок: отправлять нечего

    static final int LOOKBACK = 25;          // 0,5 с звука до начала, чтобы не обрезать первый слог
    private static final int WINDOW = 12;    // из стольких последних кадров
    private static final int NEEDED = 8;     // столько громких означают начало речи
    private static final int END_QUIET = 60; // 1,2 с тишины заканчивают фразу
    private static final int MIN_VOICED = 12;
    static final int MAX_FRAMES = 60 * 50;   // 60 с
    private static final int MIN_START = 400;
    private static final int MIN_KEEP = 260;
    private static final int MAX_START_FLOOR = 1500; // иначе заговоривший сразу задал бы слишком высокий порог
    private static final int BUCKETS = 6;
    private static final int BUCKET_FRAMES = 25;

    private final double[] mins = new double[BUCKETS];
    private final boolean[] recent = new boolean[WINDOW];
    private final double[] levels = new double[MAX_FRAMES + WINDOW];
    private final double[] lead = new double[WINDOW];
    private int bucket;
    private int inBucket;
    private int frames;
    private boolean speech;
    private int length;
    private int quiet;

    Vad() {
        for (int i = 0; i < BUCKETS; i++) {
            mins[i] = Double.MAX_VALUE;
        }
    }

    static double level(short[] samples, int count) {
        double sum = 0;
        for (int i = 0; i < count; i++) {
            sum += (double) samples[i] * samples[i];
        }
        return count == 0 ? 0 : Math.sqrt(sum / count);
    }

    boolean speaking() {
        return speech;
    }

    /** Сколько последних кадров законченной фразы были тишиной. */
    int trailingQuiet() {
        return quiet;
    }

    /** level — громкость очередного кадра (см. level()). */
    int add(double level) {
        double floor = track(level);
        if (!speech) {
            int slot = frames++ % WINDOW;
            recent[slot] = level > Math.max(MIN_START, Math.min(floor, MAX_START_FLOOR) * 3);
            lead[slot] = level;
            int loud = 0;
            for (boolean one : recent) {
                loud += one ? 1 : 0;
            }
            if (loud < NEEDED) {
                return NONE;
            }
            speech = true;
            quiet = 0;
            length = 0;
            for (int i = 0; i < WINDOW; i++) {
                levels[length++] = lead[(frames + i) % WINDOW];
            }
            return STARTED;
        }
        levels[length++] = level;
        quiet = level > Math.max(MIN_KEEP, floor * 2) ? 0 : quiet + 1;
        if (quiet < END_QUIET && length < MAX_FRAMES) {
            return NONE;
        }
        // Окончательная проверка по фону, который виден уже после фразы: ровный шум её не пройдёт.
        return close(Math.max(MIN_KEEP, floor * 2.5));
    }

    /** Фразу закончил сам пользователь. Фон уже не уточнить, поэтому отсекаются только щелчки и тишина. */
    int finish() {
        return speech ? close(MIN_KEEP) : NONE;
    }

    private int close(double threshold) {
        int voiced = 0;
        for (int i = 0; i < length; i++) {
            voiced += levels[i] > threshold ? 1 : 0;
        }
        speech = false;
        for (int i = 0; i < WINDOW; i++) {
            recent[i] = false;
            lead[i] = 0;
        }
        return voiced >= MIN_VOICED ? FINISHED : DISCARDED;
    }

    private double track(double level) {
        mins[bucket] = Math.min(mins[bucket], level);
        double floor = Double.MAX_VALUE;
        for (double one : mins) {
            floor = Math.min(floor, one);
        }
        if (++inBucket == BUCKET_FRAMES) {
            inBucket = 0;
            bucket = (bucket + 1) % BUCKETS;
            mins[bucket] = Double.MAX_VALUE;
        }
        return floor;
    }
}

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

    static final int PAUSED = 4;    // возможно, конец фразы: запись продолжается

    static final int LOOKBACK = 25;          // 0,5 с звука до начала, чтобы не обрезать первый слог
    private static final int WINDOW = 12;    // из стольких последних кадров
    private static final int NEEDED = 8;     // столько громких означают начало речи
    private static final int END_QUIET = 100; // 2 с тишины заканчивают фразу
    private static final int ASK_QUIET = 35; // через 0,7 с паузы спрашиваем ПК, закончена ли мысль
    private static final int END_DONE = 75;  // закончена: ждём 1,5 с
    private static final int END_MORE = 150; // явно нет («потому что…»): 3 с
    private static final int RESUME = 10;    // из стольких последних кадров
    private static final int RESUME_LOUD = 4; // столько громких прерывают паузу: щелчок её не прервёт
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
    private final boolean[] again = new boolean[RESUME];
    private double voice; // обычная громкость этого голоса
    private int pauses;
    private int limit = END_QUIET;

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
            voice = 0;
            for (int i = 0; i < length; i++) {
                voice = Math.max(voice, levels[i] / 2);
            }
            for (int i = 0; i < RESUME; i++) {
                again[i] = false;
            }
            limit = END_QUIET;
            return STARTED;
        }
        levels[length++] = level;
        // Паузу прерывает только речь: заметно громче фона и дольше щелчка.
        boolean loud = level > Math.max(Math.max(MIN_KEEP, floor * 2), voice * 0.3);
        if (loud) {
            voice += (level - voice) * (level > voice ? 0.05 : 0.002);
        }
        again[length % RESUME] = loud;
        int resumed = 0;
        for (boolean one : again) {
            resumed += one ? 1 : 0;
        }
        if (loud && resumed >= RESUME_LOUD) {
            if (quiet >= ASK_QUIET) {
                pauses++; // ответ про прежнюю паузу уже не нужен
            }
            limit = END_QUIET;
            quiet = 0;
        } else {
            quiet++;
        }
        if (quiet < limit && length < MAX_FRAMES) {
            return quiet == ASK_QUIET && voiced(Math.max(MIN_KEEP, floor * 2.5)) ? PAUSED : NONE;
        }
        // Окончательная проверка по фону, который виден уже после фразы: ровный шум её не пройдёт.
        return close(Math.max(MIN_KEEP, floor * 2.5));
    }

    /** Номер паузы, про которую спрашивают. */
    int pause() {
        return pauses;
    }

    /** Что решил ПК про паузу с этим номером: мысль закончена («done») или нет («more»). */
    void decide(int pause, String state) {
        if (speech && pause == pauses && quiet >= ASK_QUIET) {
            limit = state.equals("done") ? END_DONE : state.equals("more") ? END_MORE : END_QUIET;
        }
    }

    /** Фразу закончил сам пользователь. Фон уже не уточнить, поэтому отсекаются только щелчки и тишина. */
    int finish() {
        return speech ? close(MIN_KEEP) : NONE;
    }

    private int close(double threshold) {
        boolean voiced = voiced(threshold);
        pauses++;
        speech = false;
        for (int i = 0; i < WINDOW; i++) {
            recent[i] = false;
            lead[i] = 0;
        }
        return voiced ? FINISHED : DISCARDED;
    }

    private boolean voiced(double threshold) {
        int count = 0;
        for (int i = 0; i < length; i++) {
            count += levels[i] > threshold ? 1 : 0;
        }
        return count >= MIN_VOICED;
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

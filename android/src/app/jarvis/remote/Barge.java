package app.jarvis.remote;

/**
 * Заговорил ли пользователь поверх ответа. Порог выше обычного и зависит от эха: оно измеряется в начале ответа и
 * подстраивается дальше. Громкое эхо порог только поднимает, поэтому ошибка — не перебить, а не замолчать зря. Без
 * Android. Те же правила и числа в fronted/vad.js (сверяет test_features.py).
 */
final class Barge {
    static final int WARM = 25;      // 0,5 с в начале ответа только измеряется эхо
    static final int SPAN = 15;      // из стольких последних кадров
    static final int LOUD = 12;      // столько громких — человек говорит: короткая задержка против хлопков
    static final int LEAST = 1200;   // тише этого не считается речью вовсе
    static final int RATIO = 2;      // во сколько раз громче эха надо говорить
    private static final double FADE = 0.995;

    private final boolean[] recent = new boolean[SPAN];
    private int frames;
    private double echo;

    /** level — громкость очередного кадра (см. Vad.level). true — пора замолчать. */
    boolean add(double level) {
        if (frames++ < WARM) {
            echo = Math.max(echo, level);
            return false;
        }
        boolean loud = level > Math.max(LEAST, echo * RATIO);
        recent[frames % SPAN] = loud;
        if (!loud) {
            echo = Math.max(echo * FADE, level);
        }
        int total = 0;
        for (boolean one : recent) {
            total += one ? 1 : 0;
        }
        return total >= LOUD;
    }
}

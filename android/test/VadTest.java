package app.jarvis.remote;

import java.util.Random;

/**
 * Проверка определения паузы на искусственной громкости. Без Android; в APK не входит. Из папки android:
 * javac -d /tmp/vad src/app/jarvis/remote/Vad.java test/VadTest.java && java -cp /tmp/vad app.jarvis.remote.VadTest
 */
public final class VadTest {
    private static final Random RANDOM = new Random(1);

    public static void main(String[] args) {
        Vad vad = new Vad();
        check("тишина не начинает фразу", feed(vad, seconds(10), 60, 20), "");

        check("речь, затем пауза", words(new Vad(), 60, 3000), "SF");

        vad = new Vad();
        feed(vad, seconds(2), 60, 20);
        check("щелчок не фраза", feed(vad, 4, 5000, 100) + feed(vad, seconds(3), 60, 20), "");

        // Включился вентилятор: ровный шум сам становится фоном и не отправляется.
        vad = new Vad();
        feed(vad, seconds(2), 60, 20);
        check("ровный шум отброшен", feed(vad, seconds(20), 900, 40), "SD");

        // Речь поверх этого шума после этого всё равно слышна.
        check("речь поверх шума", words(vad, 900, 6000), "SF");

        check("заговорил сразу", words(new Vad(), 0, 2500), "SF");

        vad = new Vad();
        feed(vad, seconds(1), 60, 20);
        StringBuilder events = new StringBuilder();
        for (int i = 0; i < 200; i++) { // 80 секунд без длинных пауз
            events.append(feed(vad, 15, 3000, 500)).append(feed(vad, 5, 80, 20));
        }
        check("фраза не длиннее минуты", events.substring(0, 2), "SF");
        check("обычная пауза — 2 с", "" + end(""), "100");
        check("мысль закончена — 1,5 с", "" + end("done"), "75");
        check("мысль не закончена — 3 с", "" + end("more"), "150");
        check("непонятно — 2 с", "" + end("unknown"), "100");
        for (int noise : new int[]{60, 150, 250, 400, 600}) { // неровный фон и щелчки паузу не растягивают
            int worst = 0;
            for (int run = 0; run < 200; run++) {
                worst = Math.max(worst, noisyEnd(noise));
            }
            check("фон " + noise + ", худшая пауза " + worst, "" + (worst <= 150), "true");
        }
        vad = new Vad();
        speak(vad);
        feed(vad, 40, 60, 10);
        int old = vad.pause();
        feed(vad, 20, 3000, 300); // заговорил снова: запоздавший ответ про прежнюю паузу не действует
        feed(vad, 40, 60, 10);
        vad.decide(old, "done");
        check("запоздавший ответ не обрывает", feed(vad, 45, 60, 10), "");
        check("тишина не перебивает", "" + barge(400, 50), "-1");
        check("эхо не перебивает", "" + barge(400, 3000), "-1");
        check("эхо с колебаниями не перебивает", "" + barge(25, 3000, 100, 5000, 100, 2000, 100, 5900), "-1");
        check("хлопок не перебивает", "" + barge(25, 100, 10, 9000, 100, 100), "-1");
        check("тихая речь не перебивает", "" + barge(25, 100, 200, 1100), "-1");
        check("речь перебивает через 0,24 с", "" + barge(25, 100, 50, 4000), "36");
        check("в начале ответа не перебивает", "" + barge(25, 9000), "-1");
        check("речь поверх эха", "" + (barge(25, 1500, 50, 100, 50, 6000) > 75), "true");

        System.out.println("OK");
    }

    private static String words(Vad vad, int noise, int voice) {
        StringBuilder events = new StringBuilder();
        if (noise > 0) {
            events.append(feed(vad, seconds(1), noise, noise / 20));
        }
        for (int i = 0; i < 5; i++) {
            events.append(feed(vad, 15, voice, voice / 5));
            events.append(feed(vad, 5, Math.max(noise, 80), 10));
        }
        events.append(feed(vad, seconds(3), Math.max(noise, 60), 10));
        return events.toString();
    }

    private static void speak(Vad vad) {
        feed(vad, seconds(1), 60, 10);
        for (int i = 0; i < 5; i++) {
            feed(vad, 15, 3000, 300);
            feed(vad, 5, 80, 10);
        }
        feed(vad, 15, 3000, 300);
    }

    /** Сколько кадров тишины заканчивают фразу, если про паузу ответили так. */
    private static int end(String state) {
        Vad vad = new Vad();
        speak(vad);
        for (int n = 1; n < 1000; n++) {
            int event = vad.add(60);
            if (event == Vad.PAUSED) {
                vad.decide(vad.pause(), state);
            } else if (event == Vad.FINISHED) {
                return n;
            }
        }
        return -1;
    }

    private static double background(int noise) {
        return noise * Math.exp(0.3 * RANDOM.nextGaussian()) + (RANDOM.nextInt(50) == 0 ? 2500 : 0);
    }

    private static int noisyEnd(int noise) {
        Vad vad = new Vad();
        for (int i = 0; i < 100; i++) {
            vad.add(background(noise));
        }
        for (int w = 0; w < 5; w++) {
            for (int i = 0; i < 20; i++) {
                vad.add(i < 15 ? 4000 * (0.7 + 0.6 * RANDOM.nextDouble()) : background(noise));
            }
        }
        for (int n = 1; n < 1500; n++) {
            if (vad.add(background(noise)) == Vad.FINISHED) {
                return n;
            }
        }
        return 1500;
    }

    private static int seconds(int value) {
        return value * 50;
    }

    private static String feed(Vad vad, int frames, int level, int spread) {
        StringBuilder events = new StringBuilder();
        for (int i = 0; i < frames; i++) {
            int event = vad.add(level + (RANDOM.nextDouble() * 2 - 1) * spread);
            if (event != Vad.NONE && event != Vad.PAUSED) {
                events.append(event == Vad.STARTED ? "S" : event == Vad.FINISHED ? "F" : "D");
            }
        }
        return events.toString();
    }

    /** Номер кадра, на котором прерывание сработало; levels — пары «сколько кадров, громкость». */
    private static int barge(int... levels) {
        Barge barge = new Barge();
        int frame = 0;
        for (int i = 0; i < levels.length; i += 2) {
            for (int n = 0; n < levels[i]; n++, frame++) {
                if (barge.add(levels[i + 1])) {
                    return frame;
                }
            }
        }
        return -1;
    }

    private static void check(String name, String got, String expected) {
        if (!got.equals(expected)) {
            throw new AssertionError(name + ": ожидалось «" + expected + "», получено «" + got + "»");
        }
        System.out.println("ok  " + name);
    }
}

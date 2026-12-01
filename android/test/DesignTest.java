package app.jarvis.remote;

import java.util.Arrays;
import java.util.TimeZone;

/** Проверка правил дизайна без Android: даты, проценты, карточка нагрузки, фон, «Готово». Запуск — test/run.sh. */
public final class DesignTest {
    public static void main(String[] args) {
        TimeZone zone = TimeZone.getTimeZone("UTC");
        long now = 1796256000L * 1000; // 02.12.2026 24:00 — полночь третьего
        check("полночь", When.day(1796256000L - 60, now - 120000, zone), "сегодня");
        check("после полуночи", When.day(1796256000L, now - 120000, zone), "завтра");
        check("послезавтра", When.day(1796256000L + 86400, now - 120000, zone), "04.12");
        check("другой год", When.day(1796256000L + 40L * 86400, now, zone), "12.01.2027");
        check("время", When.time(1796256000L - 60, zone), "23:59");
        String words = "";
        for (int n : new int[] {0, 1, 2, 5, 11, 12, 21, 22, 111}) {
            words += When.folders(n) + ";";
        }
        check("склонение", words, "0 папок;1 папка;2 папки;5 папок;11 папок;12 папок;21 папка;22 папки;111 папок;");

        check("нагрузка списком", load("Всё спокойно:\n- **Процессор:** 1%\n- **Память:** 26,4%\n- **Диск:** 40 %"),
                "[1, 26, 40]");
        check("CPU и ОЗУ", load("CPU — 5%\nОЗУ: 30%\nДиск: 99%"), "[5, 30, 99]");
        check("двух цифр мало", load("Процессор: 1%\nПамять: 26%"), "null");
        check("не проценты", load("Процессор: 45 °C\nПамять: 26%\nДиск: 40%"), "null");
        check("больше ста", load("Процессор: 400%\nПамять: 26%\nДиск: 40%"), "null");
        check("чужой процент в строке", load("Процессор горячий, заряд 5%\nПамять: 26%\nДиск: 40%"), "null");
        check("обычный текст", load("Привет!"), "null");

        check("полоса", Gauge.part(-1) + " " + Gauge.part(0) + " " + Gauge.part(26) + " " + Gauge.part(250) + " "
                + Gauge.part(Double.NaN), "0.0 0.0 0.26 1.0 0.0");
        check("фон в узком окне", Arrays.toString(Backdrop.cover(415, 739, 415, 1478)), "[103, 0, 311, 739]");
        check("фон в широком окне", Arrays.toString(Backdrop.cover(415, 739, 830, 739)), "[0, 184, 415, 554]");

        Vad vad = new Vad();
        check("«Готово» в тишине", "" + vad.finish(), "" + Vad.NONE);
        for (int i = 0; i < 50; i++) {
            vad.add(60);
        }
        for (int i = 0; i < 10; i++) {
            vad.add(5000);
        }
        for (int i = 0; i < 20; i++) {
            vad.add(3000);
        }
        check("идёт фраза", "" + vad.speaking(), "true");
        check("«Готово» без паузы", "" + vad.finish(), "" + Vad.FINISHED);
        check("после «Готово» фразы нет", vad.speaking() + " " + vad.finish(), "false " + Vad.NONE);
        System.out.println("Правила дизайна: всё верно.");
    }

    private static String load(String reply) {
        return Arrays.toString(Load.parse(reply));
    }

    private static void check(String name, String got, String wanted) {
        if (!got.equals(wanted)) {
            throw new AssertionError(name + ": получилось " + got + ", нужно " + wanted);
        }
    }
}

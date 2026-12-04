package app.jarvis.remote;

import java.util.Arrays;

/** Расчёты «Управления ПК» (Remote.java) без Android: доли монитора, масштаб, сдвиг, частота кадров, клавиши. */
public final class ControlTest {
    public static void main(String[] args) {
        // Картинка 1000×500 на экране с левого края 100, сверху 50; палец в середине — середина монитора.
        check("середина", Arrays.toString(Remote.fraction(600, 300, 100, 50, 1000, 500)), "[0.5, 0.5]");
        check("угол", Arrays.toString(Remote.fraction(100, 50, 100, 50, 1000, 500)), "[0.0, 0.0]");
        check("мимо картинки", Arrays.toString(Remote.fraction(99, 300, 100, 50, 1000, 500)), "null");
        check("ниже картинки", Arrays.toString(Remote.fraction(600, 551, 100, 50, 1000, 500)), "null");
        // Увеличенная вдвое и сдвинутая влево картинка: та же точка монитора под другим местом экрана.
        check("с увеличением", Arrays.toString(Remote.fraction(500, 500, -500, 0, 2000, 1000)), "[0.5, 0.5]");
        check("вписать широкий", "" + Remote.fit(1080, 1080, 1920, 1080), "0.5625");
        check("вписать высокий", "" + Remote.fit(400, 1000, 1920, 1080), "0.20833333");
        check("масштаб в пределах", Remote.zoom(0.2f) + " " + Remote.zoom(3f) + " " + Remote.zoom(40f), "1.0 3.0 5.0");
        check("малая по центру", "" + Remote.pan(-300, 600, 1000), "200.0");
        check("большая не уходит внутрь", Remote.pan(50, 2000, 1000) + " " + Remote.pan(-1500, 2000, 1000) + " "
                + Remote.pan(-400, 2000, 1000), "0.0 -1000.0 -400.0");
        check("кадры: изменился", "" + Remote.nextDelay(true, 2500), "600");
        check("кадры: тише", Remote.nextDelay(false, 600) + " " + Remote.nextDelay(false, 2000), "900 2500");
        check("ширина кадра", Remote.frameWidth(100, 1) + " " + Remote.frameWidth(1080, 1) + " "
                + Remote.frameWidth(1440, 4), "320 1080 1920");
        check("клавиши", Remote.knownKey("alt+tab") + " " + Remote.knownKey("ctrl+alt+delete"), "true false");
        check("текст", Remote.typable("Привет,\nмир\u0007!"), "Привет,\nмир!");
        System.out.println("ControlTest: всё сходится");
    }

    private static void check(String name, String got, String wanted) {
        if (!got.equals(wanted)) {
            throw new AssertionError(name + ": " + got + " вместо " + wanted);
        }
    }
}

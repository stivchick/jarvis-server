package app.jarvis.remote;

/**
 * Расчёты экрана «Управление ПК» без Android (проверяются в test/ControlTest.java): точка на телефоне -> доля
 * монитора, масштаб и сдвиг картинки, частота кадров, клавиши. Пикселей и масштаба Windows телефон не знает:
 * сервер получает доли 0..1 и сам переводит их в настоящие координаты монитора.
 */
final class Remote {
    static final float MIN_ZOOM = 1f, MAX_ZOOM = 5f;
    static final int FAST_MS = 600, SLOW_MS = 2500, STATE_EVERY = 3;

    /** Подписи клавиш и их имена на сервере (REMOTE_KEYS в server/assistant/api/control.py). */
    static final String[][] KEYS = {
            {"Переключить программу (Alt+Tab)", "alt+tab"}, {"Пуск (Win)", "win"}, {"Enter", "enter"},
            {"Esc", "esc"}, {"Tab", "tab"}, {"Shift+Tab", "shift+tab"}, {"Стереть (Backspace)", "backspace"},
            {"Delete", "delete"}, {"Пробел", "space"}, {"Вверх", "up"}, {"Вниз", "down"}, {"Влево", "left"},
            {"Вправо", "right"}, {"Home", "home"}, {"End", "end"}, {"Page Up", "pageup"}, {"Page Down", "pagedown"},
            {"Копировать (Ctrl+C)", "ctrl+c"}, {"Вставить (Ctrl+V)", "ctrl+v"}, {"Вырезать (Ctrl+X)", "ctrl+x"},
            {"Отменить (Ctrl+Z)", "ctrl+z"}, {"Выделить всё (Ctrl+A)", "ctrl+a"}, {"Сохранить (Ctrl+S)", "ctrl+s"},
            {"Найти (Ctrl+F)", "ctrl+f"}, {"Новая вкладка (Ctrl+T)", "ctrl+t"}, {"Закрыть вкладку (Ctrl+W)", "ctrl+w"},
            {"Следующая вкладка (Ctrl+Tab)", "ctrl+tab"}, {"Назад (Alt+←)", "alt+left"},
            {"Вперёд (Alt+→)", "alt+right"}, {"Обновить (F5)", "f5"}, {"Во весь экран (F11)", "f11"},
            {"Закрыть окно (Alt+F4)", "alt+f4"},
    };

    private Remote() {
    }

    /**
     * Доля монитора под пальцем. offset — где на экране телефона левый край картинки, shown — её ширина на экране
     * (с учётом масштаба). null — палец мимо картинки: нажатие никуда не отправляется.
     */
    static float[] fraction(float x, float y, float left, float top, float shownWidth, float shownHeight) {
        if (shownWidth <= 0 || shownHeight <= 0) {
            return null;
        }
        float fx = (x - left) / shownWidth, fy = (y - top) / shownHeight;
        if (fx < 0 || fx > 1 || fy < 0 || fy > 1) {
            return null;
        }
        return new float[] {fx, fy};
    }

    /** Масштаб «вписать»: картинка целиком в поле. */
    static float fit(int viewWidth, int viewHeight, int pictureWidth, int pictureHeight) {
        if (pictureWidth <= 0 || pictureHeight <= 0) {
            return 1f;
        }
        return Math.min(viewWidth / (float) pictureWidth, viewHeight / (float) pictureHeight);
    }

    static float zoom(float value) {
        return Math.max(MIN_ZOOM, Math.min(MAX_ZOOM, value));
    }

    /**
     * Сдвиг картинки по одной оси: если она меньше поля — по центру, иначе край картинки не уходит внутрь поля.
     */
    static float pan(float offset, float shown, int view) {
        if (shown <= view) {
            return (view - shown) / 2f;
        }
        return Math.max(view - shown, Math.min(0, offset));
    }

    /** Пауза до следующего кадра: после изменения или своего нажатия — часто, на неизменном экране — реже. */
    static int nextDelay(boolean changed, int current) {
        if (changed) {
            return FAST_MS;
        }
        return Math.min(SLOW_MS, Math.max(FAST_MS, current) * 3 / 2);
    }

    /** Ширина кадра, которую просить у сервера: по экрану телефона, в пределах сервера (320..1920). */
    static int frameWidth(int screenWidth, float zoom) {
        return Math.max(320, Math.min(1920, Math.round(screenWidth * Math.min(zoom, 2f))));
    }

    static boolean knownKey(String key) {
        for (String[] item : KEYS) {
            if (item[1].equals(key)) {
                return true;
            }
        }
        return false;
    }

    /** Текст для набора на ПК: без служебных знаков (кроме перевода строки и табуляции), не длиннее 500. */
    static String typable(String text) {
        StringBuilder out = new StringBuilder();
        for (int i = 0; i < text.length() && out.length() < 500; i++) {
            char c = text.charAt(i);
            if (c >= 32 || c == '\n' || c == '\t') {
                out.append(c);
            }
        }
        return out.toString();
    }
}

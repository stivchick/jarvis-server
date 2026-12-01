package app.jarvis.remote;

/** Цвета дизайна v4 (DESIGN.md). Единственное место, где они заданы. */
final class Palette {
    static final int INK = 0xFF0F1B33;
    static final int TEXT = INK;
    static final int MUTED = 0xFF4B5570;
    static final int ACCENT = 0xFF93B4FF;
    static final int ON_ACCENT = 0xFFFFFFFF;
    static final int GLASS = 0xB8FFFFFF;      // белый 72%
    static final int LINE = 0x990F1B33;       // рамки и разделитель под шапкой
    static final int LINE_SOFT = 0x1F0F1B33;  // разделители строк
    static final int TICK = 0x590F1B33;       // деления полосы нагрузки
    static final int BG = 0xFFC9D6F7;         // если картинка фона не загрузилась
    static final int NAV_BAR = 0xFFEFF3FD;    // системная панель: непрозрачная, под цвет меню
    static final int MARKED = 0x5593B4FF;     // отмеченная строка
    static final int RIPPLE = 0x220F1B33;

    static final int ONLINE_TEXT = 0xFF15803D;
    static final int ONLINE = 0xFF22C55E;
    static final int CPU = 0xFFDC2626;
    static final int RAM = 0xFF2563EB;
    static final int DISK = 0xFF16A34A;
    static final int DISK_TEXT = 0xFF15803D;
    static final int DANGER = 0xFFC8361F;
    static final int DANGER_TEXT = 0xFFB02E1A;
    static final int LIME = 0xFFD4F53C;

    static final int EMBLEM = 0xFF46CFFF;
    static final int EMBLEM_LIGHT = 0xFF7FDBFF;
    static final int EMBLEM_MID = 0xFF5CC2F2;
    static final int EMBLEM_AMBER = 0xFFF5B83D;
    static final int EMBLEM_CORE = 0xFF0A1426;

    // Сообщения, которых в макете нет: светлая заливка под тёмный текст.
    static final int ERROR_BUBBLE = 0xFFFBE0DB;
    static final int REMINDER_BUBBLE = 0xFFDDF5E4;
    static final int CONFIRM_BUBBLE = 0xFFFFF0CC;

    private Palette() {
    }
}

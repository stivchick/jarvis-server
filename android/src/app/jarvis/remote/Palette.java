package app.jarvis.remote;

/** Цвета JARVIS UI 2.0 (DESIGN.md в корне проекта). Единственное место, где они заданы; окно на ПК — те же (style.css). */
final class Palette {
    // Фон и поверхности: почти чёрный с синим, слои стекла.
    static final int BG = 0xFF060B14;
    static final int BG_2 = 0xFF0A1423;       // верх фона, под свечением
    static final int SURFACE = 0xFF101D30;    // окна, поля
    static final int SURFACE_2 = 0xFF15263D;  // приподнятое: пузырь пользователя, кнопка-круг
    static final int GLASS = 0xB314263D;      // карточки, кнопки, меню: 70 %
    static final int NAV_BAR = 0xFF08101C;    // системная панель снизу, под цвет меню

    // Текст.
    static final int TEXT = 0xFFE9F2FF;
    static final int MUTED = 0xFF9AAFC8;
    static final int FAINT = 0xFF7389A6;      // служебное: время, подсказки

    // Акцент.
    static final int ACCENT = 0xFF348BFF;     // значки, рамки, выбранное
    static final int ACCENT_FILL = 0xFF2468D8; // заливка основной кнопки: белый текст читается
    static final int ACCENT_SOFT = 0x38348BFF; // мягкая заливка выбранного пункта меню
    static final int CYAN = 0xFF42D9EF;
    static final int ON_ACCENT = 0xFFFFFFFF;

    // Линии.
    static final int LINE = 0x2981ACE1;       // рамки карточек и кнопок: 16 %
    static final int LINE_SOFT = 0x1781ACE1;  // разделители строк: 9 %
    static final int LINE_STRONG = 0x8C4EA8FF; // рамка выбранного и поля в фокусе: 55 %
    static final int TICK = 0x3881ACE1;       // подложка полосы нагрузки
    static final int MARKED = 0x47348BFF;     // отмеченная строка
    static final int RIPPLE = 0x3381ACE1;

    // Состояния.
    static final int ONLINE = 0xFF43D9A3;
    static final int ONLINE_TEXT = ONLINE;
    static final int WARNING = 0xFFF4BE70;
    static final int DANGER = 0xFFF27785;
    static final int DANGER_TEXT = DANGER;
    static final int OFFLINE = 0xFF687B92;

    // Нагрузка ПК.
    static final int CPU = 0xFFF2836B;
    static final int RAM = 0xFF4EA8FF;
    static final int DISK = 0xFF43D9A3;
    static final int DISK_TEXT = DISK;

    // Сообщения: тёмная подложка оттенка состояния, текст — TEXT.
    static final int ERROR_BUBBLE = 0xFF2A1620;
    static final int REMINDER_BUBBLE = 0xFF0F2A26;
    static final int CONFIRM_BUBBLE = 0xFF2C2414;

    // Сфера: основной и второй цвет каждого состояния (emblem.js — те же).
    static final int ORB_IDLE = 0xFF348BFF;
    static final int ORB_IDLE_2 = 0xFF42D9EF;
    static final int ORB_LISTENING = 0xFF42D9EF;
    static final int ORB_LISTENING_2 = 0xFF3EE6C8;
    static final int ORB_THINKING = 0xFF5B7CFF;
    static final int ORB_THINKING_2 = 0xFF9B7BFF;
    static final int ORB_SPEAKING = 0xFF4EA8FF;
    static final int ORB_SPEAKING_2 = 0xFF42D9EF;
    static final int ORB_CONFIRM = 0xFFF4BE70;
    static final int ORB_CONFIRM_2 = 0xFFFFD9A0;
    static final int ORB_OFF = 0xFF687B92;
    static final int ORB_OFF_2 = 0xFF4A5B70;
    static final int ORB_ERROR = 0xFFF27785;
    static final int ORB_ERROR_2 = 0xFFFF9AA5;
    static final int ORB_DEEP = 0xFF060E22;   // край ядра

    private Palette() {
    }
}

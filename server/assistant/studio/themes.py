"""Стили оформления: одна система для презентаций, документов, таблиц и графиков.

Тёмные стили — для слайдов. Документы и PDF печатаются на светлой бумаге: от стиля берутся акценты и шрифты."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Theme:
    name: str
    title: str
    bg: str          # фон слайда
    text: str        # основной текст на фоне
    accent: str
    accent2: str
    muted: str       # подписи, второстепенное
    surface: str     # карточки, полосы таблиц
    heading_font: str
    body_font: str
    dark: bool = False
    doc_size: int = 11       # кегль основного текста документа
    doc_spacing: float = 1.15

    def rgb(self, name: str) -> tuple[int, int, int]:
        value = getattr(self, name).lstrip("#")
        return int(value[0:2], 16), int(value[2:4], 16), int(value[4:6], 16)


THEMES: dict[str, Theme] = {
    "light": Theme("light", "Минималистичный светлый", "FFFFFF", "1F2937", "2563EB", "0EA5E9", "6B7280", "F1F5F9",
                   "Segoe UI Semibold", "Segoe UI"),
    "dark": Theme("dark", "Минималистичный тёмный", "111827", "F9FAFB", "60A5FA", "34D399", "9CA3AF", "1F2937",
                  "Segoe UI Semibold", "Segoe UI", dark=True),
    "academic": Theme("academic", "Академический", "FFFFFF", "1A1A1A", "7F1D1D", "1E3A8A", "555555", "F5F1EA",
                      "Cambria", "Times New Roman", doc_size=14, doc_spacing=1.5),
    "business": Theme("business", "Деловой", "FFFFFF", "0F172A", "0F4C81", "F59E0B", "64748B", "EEF2F7",
                      "Calibri", "Calibri"),
    "tech": Theme("tech", "Современный технологичный", "0B1020", "E5E7EB", "22D3EE", "A78BFA", "94A3B8", "151B2E",
                  "Segoe UI Semibold", "Segoe UI", dark=True),
    "jarvis": Theme("jarvis", "JARVIS Dark", "05070D", "E6F1FF", "348BFF", "42D9EF", "8BA3C7", "0E1626",
                    "Segoe UI Semibold", "Segoe UI", dark=True),
}
STYLE_WORDS = {  # как пользователь называет стиль словами: «в современном тёмном стиле»
    "jarvis": ("джарвис", "jarvis"), "tech": ("технолог", "современ", "tech", "футурист"),
    "academic": ("академ", "научн", "учебн", "academic"), "business": ("делов", "бизнес", "корпорат", "business"),
    "dark": ("тёмн", "темн", "dark", "ночн"), "light": ("светл", "минимал", "light", "белый"),
}


def theme(name: str | None) -> Theme:
    return THEMES.get(name or "", THEMES["light"])


def from_words(text: str) -> str:
    """Стиль по словам («современный тёмный» — tech). Пусто — не названо."""
    low = (text or "").lower()
    for name, words in STYLE_WORDS.items():
        if any(word in low for word in words):
            return name
    return ""


def series_colors(t: Theme, count: int) -> list[str]:
    """Цвета рядов графика: акценты стиля, затем спокойные дополнительные."""
    extra = ["F59E0B", "10B981", "EF4444", "8B5CF6", "EC4899", "14B8A6", "64748B"]
    base = [t.accent, t.accent2, *[c for c in extra if c not in (t.accent, t.accent2)]]
    return [base[i % len(base)] for i in range(max(1, count))]

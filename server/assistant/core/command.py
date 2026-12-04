"""Что пользователь велел сам: сверка действия с его словами. Решает код, а не модель.

Нужно там, где в чате уже был чужой текст: без кнопки выполняется только действие, которое пользователь
сам назвал, над тем, что он сам назвал. Остальное — по кнопке."""

import re
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass
from urllib.parse import unquote_plus

from google.genai import types

# Начала слов (ё заменено на е).
OPEN = ("откро", "откры", "запус", "запущ", "включ", "вруби", "врубай", "стартуй", "покаж", "зайд", "зайти", "заход",
        "open", "launch", "start", "run")
CLOSE = ("закро", "закры", "выключ", "выруб", "заверш", "убей", "убить", "выйд", "выйти", "выход", "close", "quit",
         "exit", "kill")
FOCUS = (*OPEN, "переключ", "перейд", "активир", "вывед", "верн", "switch", "focus", "show", "back")
WINDOW = (*FOCUS, *CLOSE, "сверн", "разверн", "восстан", "minimize", "maximize", "restore")
WRITE = ("созда", "запиш", "запис", "напиш", "допиш", "добав", "сохран", "измен", "замен", "перепиш", "исправ", "внес",
         "create", "write", "save", "append", "edit")
FOLDER = ("созда", "сдела", "заведи", "добав", "create", "make")
COPY = ("скопир", "копир", "дублир", "copy", "duplicate")
MOVE = ("перемест", "перемещ", "перенес", "перенос", "перелож", "переимен", "назов", "убери", "move", "rename")
DELETE = ("удали", "удаля", "сотри", "стерет", "стира", "убери", "убира", "выброс", "выкин", "снеси", "delete",
          "remove", "erase", "trash")
# Пересказ ролика по ссылке: просьбы «перескажи», «о чём видео», «что дальше».
RETELL = ("переска", "расскаж", "кратк", "вкратц", "суть", "содержан", "субтитр", "чем", "продолж", "дальше",
          "summar", "retell", "continue")
DOWNLOAD = ("скача", "загруз", "загружа", "выкача", "download")
# Долговременная память. «Не забудь…» — не просьба забыть: отрицание проверяет orders().
REMEMBER = ("запомн", "запомин", "запиш", "сохран", "remember", "memorize", "save")
FORGET = ("забуд", "забыв", *DELETE, "forget")
# Отправить файл себе на телефон (File Hub): «отправь», «скинь», «пришли», «перекинь», «дай».
SEND = ("отправ", "отправл", "скин", "скидыв", "пришл", "присыл", "перекин", "перешл", "кинь", "дай", "передай",
        "send", "share")
# Создать или изменить материал Studio (документ, презентацию, таблицу, PDF, график) — server/STUDIO.md.
CREATE = ("сдела", "делай", "созда", "подготов", "состав", "напиш", "оформ", "построй", "нарису", "сгенер", "экспорт",
          "конверт", "перевед", "сохран", "собер", "объедин", "раздел", "извлек", "вырез", "измен", "передел",
          "поправ", "исправ", "добав", "допиш", "дополн", "замен", "обнов", "make", "create", "build", "draft",
          "write", "export", "generate", "convert", "merge", "split", "edit", "update")
# Исследование (server/RESEARCH.md): начать — только явной просьбой.
RESEARCH = ("исследов", "изучи", "изучить", "разбер", "проанализ", "анализ", "обзор", "research", "investigate")
# Постоянное правило пользователя («когда я говорю…», «по умолчанию…», «всегда…», «под X я имею в виду Y»).
TEACH = (*REMEMBER, "говор", "скаж", "всегда", "умолчан", "имею", "подразум", "теперь", "отныне", "впредь", "называ",
         "зови", "означа", "считай", "пусть", "сохраня", "открыва", "ищи", "отвеча", "default", "always", "means")

# Повседневное (Tool.everyday): поиск, выбор результата, браузер, воспроизведение и звук.
SEARCH = ("найд", "найт", "наход", "ищи", "ище", "поищ", "искат", "загугл", "погугл", "гугл", "подбер", "search", "find",
          "google", "look")
SELECT = (*OPEN, "давай", "выбер", "хочу", "смотр", "посмотр", "постав", "перв", "втор", "трет", "четв", "пят",
          "шест", "седьм", "восьм", "девят", "десят", "послед", "first", "second", "third", "last", "play", "watch")
BROWSER = (*FOCUS, *CLOSE, "вклад", "назад", "вперед", "обнов", "перезагр", "полноэкран", "экран", "разверн",
           "следующ", "предыдущ", "tab", "forward", "reload", "refresh", "fullscreen")
MEDIA = ("пауз", "постав", "продолж", "включ", "вруби", "следующ", "предыдущ", "дальше", "стоп", "останов",
         "пропуст", "скип", "верн", "play", "pause", "resume", "next", "previous", "stop", "skip")
VOLUME = ("громч", "тише", "тиш", "звук", "громкост", "убав", "прибав", "выключ", "включ", "сдела", "постав",
          "mute", "unmute", "volume", "louder", "quieter")
SHOW = (*SEARCH, *SELECT, "ещё", "еще", "друг", "покаж", "верн", "предыдущ", "more", "other")

RUN = (*OPEN, "начн", "начин", "активир", "перейд", "переключ")
POLITE = {"джарвис", "пожалуйста", "давай"}

STOP_WORDS = {
    "что", "как", "мой", "моя", "мое", "мои", "моего", "моей", "моих", "мне", "меня", "мной", "это", "этот", "эта",
    "эти", "про", "для", "все", "всё", "его", "она", "они", "оно", "так", "там", "тут", "был", "была", "было", "были",
    "есть", "ещё", "еще", "уже", "или", "если", "чтобы", "когда", "где", "кто", "чем", "тебе", "тебя", "твой", "ты",
    "помнишь", "помню", "знаешь", "запомни", "запомнил", "забудь", "вспомни", "скажи", "расскажи", "напомни", "ли",
    "какой", "какая", "какое", "какие", "каком", "какую", "the", "and", "what", "about", "you", "remember",
}

NEGATIONS = {"не", "ни", "нельзя", "никогда", "not", "never", "don"}  # «don» — от don't
WORD = re.compile(r"[^\W_]+")
ENDINGS = "аеиоуыэюяьй"


def _words(text: str) -> list[str]:
    return WORD.findall(text.lower().replace("ё", "е"))


def stems(text: str, size: int = 6) -> set[str]:
    """Основы значимых слов: «проект», «проекта», «проектом» — одна. size — сколько первых букв основы сравнивать."""
    found = set()
    for word in _words(text):
        if len(word) < 3 or word in STOP_WORDS:
            continue
        stem = word
        while len(stem) > max(3, len(word) - 2) and stem[-1] in ENDINGS:
            stem = stem[:-1]
        found.add(stem[:size])
    return found


# ---------- личные данные: нормализация для сверки того, что уходит наружу ----------

PERSONAL_STEM = 5  # «Мытищах» и «Мытищи», «Иванова» и «Иванов» — одна основа
# Номер: цифры с пробелами, дефисами, скобками, точками и «+» между ними — «+996 (555) 123-456» и «996555123456».
NUMBER = re.compile(r"\d(?:[\s\-().+/]*\d)*")
MIN_NUMBER, MIN_PART = 4, 7  # короче — не номер; кусок номера с этого размера — уже его часть
# Слова, которые ничего о человеке не говорят, а в запросах встречаются постоянно (из стиля ответов и т. п.).
COMMON = (
    "отвечай", "ответ", "кратко", "краткий", "подробно", "подробный", "русский", "английский", "язык", "стиль",
    "всегда", "никогда", "пиши", "говори", "формат", "список", "пример", "примеры", "код", "вопрос", "новости",
    "погода", "поиск", "найди", "сайт", "страница", "сегодня", "завтра", "интернет", "люблю", "нравится",
    "предпочитаю", "использую", "работаю", "живу", "история", "документация", "python", "telegram",
)
# Запрет в сообщении: названное в нём — не согласие отправлять («не отправляй мой номер …»).
FORBID = ("запрещ", "нельз", "никому", "никуда", "никогда", "приват", "секрет")
CYRILLIC = dict(zip("абвгдежзийклмнопрстуфхцчшщъыьэюя",
                    ["a", "b", "v", "g", "d", "e", "zh", "z", "i", "y", "k", "l", "m", "n", "o", "p", "r", "s", "t",
                     "u", "f", "kh", "ts", "ch", "sh", "shch", "", "y", "", "e", "yu", "ya"]))


def _stem(word: str) -> str:
    stem = word
    while len(stem) > max(3, len(word) - 2) and stem[-1] in ENDINGS:
        stem = stem[:-1]
    return stem


def _plain(text: str) -> str:
    """Как значение увидит получатель: %-коды (и вложенные) раскрыты, «полноширинные» знаки обычные, xn-- имена
    доменов прочитаны."""
    text = unicodedata.normalize("NFKC", str(text))
    for _ in range(3):
        decoded = unicodedata.normalize("NFKC", unquote_plus(text))
        if decoded == text:
            break
        text = decoded

    def idna(found: re.Match) -> str:
        try:
            return found.group().encode("ascii").decode("idna")
        except (UnicodeError, ValueError):
            return found.group()

    return re.sub(r"xn--[a-z0-9-]+", idna, text, flags=re.IGNORECASE)


COMMON_STEMS = {_stem(word)[:PERSONAL_STEM] for word in COMMON}


def personal_marks(text: str) -> set[str]:
    """Отметки личных данных: основы слов (и их латиница: «Мытищи» — «Mytishchi») и номера «#цифры»."""
    text = _plain(text)
    marks: set[str] = set()
    for word in _words(text):
        if word.isdigit() or len(word) < 3 or word in STOP_WORDS:
            continue
        stem = _stem(word)
        if stem[:PERSONAL_STEM] in COMMON_STEMS:
            continue
        marks.add(stem[:PERSONAL_STEM])
        if any(c in CYRILLIC for c in stem):
            marks.add("".join(CYRILLIC.get(c, c) for c in stem)[:PERSONAL_STEM])
    for run in NUMBER.findall(text):
        digits = re.sub(r"\D", "", run)
        if len(digits) >= MIN_NUMBER and not (len(digits) == 4 and 1900 <= int(digits) <= 2099):  # не год
            marks.add("#" + digits)
    return marks


def personal_leaks(sent: Iterable[str], personal: set[str], said: str) -> set[str]:
    """Личное из personal в отправляемом, кроме названного пользователем в said. Сообщение с запретом
    («не отправляй…», «никому…») согласием не считается."""
    out: set[str] = set()
    for value in sent:
        out |= personal_marks(value)
    words = set(_words(_plain(said)))
    forbids = bool(words & NEGATIONS) or any(word.startswith(FORBID) for word in words)
    named = set() if forbids else personal_marks(said)
    found = {mark for mark in out if not mark.startswith("#") and mark in personal and mark not in named}
    numbers = [mark[1:] for mark in personal if mark.startswith("#")]
    named_numbers = [mark[1:] for mark in named if mark.startswith("#")]
    for mark in out:
        if not mark.startswith("#"):
            continue
        number = mark[1:]
        if any(number in own for own in named_numbers):
            continue
        if any(known in number or (len(number) >= MIN_PART and number in known) for known in numbers):
            found.add(mark)
    return found


def _same(name: str, word: str) -> bool:
    """«телега» и «телегу», «блокнот» и «блокнотом»: окончания разные, основа одна."""
    if name == word:
        return True
    if len(name) < 4 or any(c.isdigit() for c in name):
        return False
    stem = name
    while len(stem) > max(3, len(name) - 2) and stem[-1] in ENDINGS:
        stem = stem[:-1]
    return word.startswith(stem) and len(word) - len(stem) <= 3


def _bare(url: str) -> str:
    return re.sub(r"^\w+://", "", url.strip("()<>«»\"'")).rstrip("/.,;:!?)»\"'")


def _mentioned(name: str, text: str) -> bool:
    if "://" in name:  # адрес — только целиком: иначе к нему можно приписать лишнее
        return any(_bare(token) == _bare(name) for token in text.split())
    said, words = _words(text), _words(name)
    if not any(w.isdigit() for w in said):  # «удали скриншоты»: номера в именах не важны
        words = [w for w in words if not w.isdigit()] or words
    words = [w for w in words if len(w) > 2 or w.isdigit()] or words
    return bool(words) and all(any(_same(w, s) for s in said) for w in words)


@dataclass(frozen=True)
class Command:
    """Действие берётся из последнего сообщения; цель — ещё и из двух предыдущих («открой его»)."""

    text: str = ""
    earlier: str = ""

    @classmethod
    def of(cls, contents: list[types.Content]) -> "Command":
        said = [part.text for content in contents if content.role == "user"
                for part in content.parts or () if part.text]
        return cls(said[-1] if said else "", "\n".join(said[-3:-1]))

    def orders(self, verbs: Iterable[str]) -> bool:
        """Есть ли в последнем сообщении такое действие, причём без «не»."""
        verbs, words = tuple(verbs), _words(self.text)
        return any(word.startswith(verbs) and not NEGATIONS.intersection(words[max(0, i - 2):i])
                   for i, word in enumerate(words)) if verbs else False

    def calls(self, verbs: Iterable[str], name: str) -> bool:
        """Названо ли это в самом последнем сообщении: с глаголом («включи режим игры») или одно имя («режим игры»)."""
        if not _mentioned(name, self.text):
            return False
        words, own = [w for w in _words(self.text) if w not in POLITE], _words(name)
        alone = bool(words) and all(any(_same(o, w) for o in own) for w in words)
        return alone or self.orders(verbs)

    def says(self, text: str) -> bool:
        """Прозвучало ли это (все значимые слова) в самом последнем сообщении."""
        return bool(text.strip()) and _mentioned(text, self.text)

    def covers(self, values: Iterable[str], share: float = 0.5) -> bool:
        """Взят ли запрос из слов пользователя: большая часть значимых слов каждого значения есть в последнем
        сообщении (или двух прежних), а числа из 4 и более цифр — все. Модель уточняет запрос, но не вписывает чужое."""
        said = stems(f"{self.text} {self.earlier}", 5)
        digits = set(re.findall(r"\d{4,}", f"{self.text} {self.earlier}"))
        for value in values:
            words = stems(value, 5)
            if any(number not in digits for number in re.findall(r"\d{4,}", value)):
                return False
            if words and len(words & said) < share * len(words):
                return False
        return True

    def names(self, targets: Iterable[Iterable[str]]) -> bool:
        """Названы ли все цели; для каждой достаточно одного из вариантов названия."""
        groups = [list(group) for group in targets]
        return bool(groups) and all(
            any(_mentioned(name, text) for name in group for text in (self.text, self.earlier) if text)
            for group in groups)

"""Что пользователь велел сам: сверка действия с его словами. Решает код, а не модель.

Нужно там, где в чате уже был чужой текст: без кнопки выполняется только действие, которое пользователь
сам назвал, над тем, что он сам назвал. Остальное — по кнопке."""

import re
from collections.abc import Iterable
from dataclasses import dataclass

from google.genai import types

# Начала слов (ё заменено на е).
OPEN = ("откро", "откры", "запус", "запущ", "включ", "вруби", "врубай", "стартуй", "покаж", "open", "launch", "start",
        "run")
CLOSE = ("закро", "закры", "выключ", "выруб", "заверш", "убей", "убить", "выйд", "выйти", "выход", "close", "quit",
         "exit", "kill")
FOCUS = (*OPEN, "переключ", "перейд", "активир", "вывед", "switch", "focus", "show")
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

    def names(self, targets: Iterable[Iterable[str]]) -> bool:
        """Названы ли все цели; для каждой достаточно одного из вариантов названия."""
        groups = [list(group) for group in targets]
        return bool(groups) and all(
            any(_mentioned(name, text) for name in group for text in (self.text, self.earlier) if text)
            for group in groups)

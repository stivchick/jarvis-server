"""Точка входа программы с окном (start.bat и автозапуск). Код — в assistant/desktop.py."""

import ctypes

if __name__ == "__main__":
    try:
        from assistant.desktop import main
    except Exception as exc:  # например, не установлены библиотеки: без консоли ошибку никто не увидит
        ctypes.windll.user32.MessageBoxW(None, f"Не удалось запустить: {exc}", "Ассистент", 0x10)
    else:
        main()
"""Системные папки и опасные программы. Списки зашиты в код: ни config.json, ни модель их не ослабят.

В системных папках ассистент ничего не создаёт, не меняет, не перемещает, не удаляет и не открывает.
Запускаются только программы из config.json. Командная строка, PowerShell, интерпретаторы и системные
утилиты не запускаются никогда, как и всё из папок, куда ассистент может писать.
"""

import os
import re
import shutil
from collections.abc import Iterable
from pathlib import Path

from assistant.errors import ToolError

# ---------- папки ----------

# В корне любого диска: на другом диске может стоять другая Windows.
SYSTEM_FOLDERS = frozenset({
    "windows", "windows.old", "winnt", "program files", "program files (x86)", "program files (arm)",
    "programdata", "documents and settings", "recovery", "boot", "efi", "perflogs", "msocache", "config.msi",
    "system volume information", "$recycle.bin", "$winreagent", "$windows.~bt", "$windows.~ws", "$sysreset",
    "$getcurrent", "windowsapps", "wpsystem", "wudownloadcache",
})
SYSTEM_FILES = frozenset({
    "pagefile.sys", "swapfile.sys", "hiberfil.sys", "bootmgr", "bootnxt", "bootsect.bak", "dumpstack.log",
})
SYSTEM_PROFILES = frozenset({"all users", "default", "default user", "defaultuser0"})  # в папке Users
# Те же папки, если Windows установлена не так, как обычно. Список выше переменные сузить не могут.
SYSTEM_VARIABLES = (
    "SystemRoot", "windir", "ProgramFiles", "ProgramFiles(x86)", "ProgramW6432", "ProgramData",
    "ALLUSERSPROFILE", "CommonProgramFiles", "CommonProgramFiles(x86)", "CommonProgramW6432",
)
LOCAL_PATH = re.compile(r"[A-Za-z]:\\")


def _parts(path: str) -> tuple[str, list[str]]:
    """Диск и имена так, как их понимает Windows: без учёта регистра, хвостовых точек и пробелов."""
    drive, tail = os.path.splitdrive(path)
    names = (name.rstrip(". ").casefold() for name in tail.replace("/", "\\").split("\\"))
    return drive.casefold(), [name for name in names if name]


SYSTEM_DRIVE = os.environ.get("SystemDrive", "C:").casefold()
_VARIABLE_ROOTS = tuple(_parts(os.path.normpath(os.environ[name])) for name in SYSTEM_VARIABLES
                        if LOCAL_PATH.match(os.environ.get(name, "")))


def _lexical(path: str | os.PathLike[str]) -> str:
    """Путь вида C:\\папка\\файл. Сетевые, служебные и неоднозначные пути отклоняются без обращения к диску."""
    if os.name != "nt":
        raise ToolError("Эта функция работает только в Windows.")
    text = os.fspath(path).replace("/", "\\")
    if not LOCAL_PATH.match(text):  # отсекает и \\сервер, \\?\, \\.\, C:файл, \файл
        raise ToolError("Запрещено: нужен полный путь на локальном диске, например C:\\папка\\файл.")
    if ":" in text[2:] or any(ord(c) < 32 or c in '<>"|?*' for c in text):  # «:» — скрытый поток файла
        raise ToolError("Запрещено: в пути недопустимые знаки.")
    return os.path.normpath(text)


def system_place(path: str) -> str:
    """Системная папка, в которой лежит путь; пустая строка, если он не системный."""
    drive, names = _parts(path)
    if not names:
        return f"{drive.upper()}\\"
    if names[0] in SYSTEM_FOLDERS or (len(names) == 1 and names[0] in SYSTEM_FILES):
        return f"{drive.upper()}\\{names[0]}"
    if names[0] == "users" and len(names) > 1 and names[1] in SYSTEM_PROFILES:
        return f"{drive.upper()}\\users\\{names[1]}"
    for root_drive, root in _VARIABLE_ROOTS:
        if drive == root_drive and root and names[:len(root)] == root:
            return "\\".join((drive.upper(), *root))
    # Автозапуск, пароли браузеров и настройки программ.
    if "appdata" in names or names[-1].startswith("ntuser."):
        return "AppData"
    return ""


def _refuse_system(shown: str, actual: str) -> None:
    if actual.startswith("\\\\"):
        raise ToolError("Запрещено: сетевые и служебные пути ассистент не трогает.")
    place = system_place(actual)
    if place:
        raise ToolError(f"Запрещено: {shown} относится к защищённой системной папке {place}. "
                        "Ассистент ничего там не создаёт, не меняет, не удаляет и не запускает.")


def check(path: str | os.PathLike[str]) -> Path:
    """Настоящее место пути или отказ, если оно системное.

    Проверяется и написанное, и то, куда путь ведёт на самом деле: через ссылки, точки соединения,
    короткие имена (PROGRA~1), subst. Дальше работать нужно именно с возвращённым путём."""
    shown = _lexical(path)
    _refuse_system(shown, shown)
    real = os.path.realpath(shown)
    _refuse_system(shown, real)
    return Path(real)


def check_change(path: str | os.PathLike[str]) -> Path:
    """То же для создания, изменения, перемещения и удаления: ещё закрыт корень системного диска."""
    real = check(path)
    drive, names = _parts(str(real))
    if drive == SYSTEM_DRIVE and len(names) == 1:
        raise ToolError(f"Запрещено: в корне диска {drive.upper()} ассистент ничего не меняет.")
    return real


# ---------- имена и типы файлов ----------

# Такие файлы ассистент не создаёт, не скачивает и не открывает ни при каких настройках: это команды и сценарии.
SCRIPT_TYPES = frozenset({
    ".bat", ".cmd", ".ps1", ".ps1xml", ".psm1", ".psd1", ".vbs", ".vbe", ".js", ".jse", ".mjs", ".ws", ".wsf",
    ".wsh", ".wsc", ".sct", ".hta", ".com", ".pif", ".scr", ".cpl", ".msc", ".lnk", ".url", ".scf", ".reg", ".inf",
    ".jar", ".py", ".pyw", ".pyz", ".sh", ".chm", ".hlp", ".gadget", ".application", ".appref-ms", ".library-ms",
    ".search-ms", ".settingcontent-ms", ".theme", ".themepack", ".diagcab", ".xll", ".dll", ".ocx", ".sys", ".drv",
})
RESERVED_NAMES = re.compile(r"(con|prn|aux|nul|conin\$|conout\$|com[0-9¹²³]|lpt[0-9¹²³])(\..*)?", re.I)
SHELL_FOLDER = re.compile(r"\.\{[0-9a-f-]{36}\}$", re.I)  # «папка», которая открывает часть системы
MAX_NAME = 150


def check_name(name: str) -> None:
    """Имя нового файла или папки."""
    if not name or len(name) > MAX_NAME or name[-1] in ". " or name[0] in ". " or RESERVED_NAMES.fullmatch(name) \
            or SHELL_FOLDER.search(name) or any(ord(c) < 32 or c in '<>:"/\\|?*' for c in name):
        raise ToolError(f"Недопустимое имя: «{name[:60]}».")


# ---------- программы ----------

# Не запускаются, не закрываются и не получают ввод, даже если вписаны в config.json.
BLOCKED_PROGRAMS = frozenset((
    # командная строка, PowerShell и терминалы
    "cmd powershell powershell_ise pwsh wt windowsterminal openconsole conhost bash sh zsh fish dash wsl wslg wslhost "
    "ubuntu debian kali git-bash git-cmd mintty msys2 mingw32 mingw64 ucrt64 clang64 cygwin conemu conemu64 conemuc "
    "conemuc64 cmder alacritty wezterm wezterm-gui tabby hyper far mobaxterm putty plink kitty ttermpro xshell "
    # интерпретаторы
    "py pyw wscript cscript mshta node deno bun autohotkey autohotkeyu32 autohotkeyu64 autohotkey64 autoit3 "
    "autoit3_x64 irb groovy tclsh wish rscript julia ghci "
    # запускают чужой код от своего имени
    "rundll32 regsvr32 regasm regsvcs msbuild installutil csc vbc jsc ieexec cmstp odbcconf msdt mavinject forfiles "
    "pcalua scriptrunner syncappvpublishingserver hh infdefaultinstall presentationhost cdb ntsd windbg kd "
    "xwizard wmic certutil certreq bitsadmin esentutl extrac32 expand desktopimgdownldr finger tftp ftp curl wget "
    "telnet ssh sftp scp winrm winrs psexec psexec64 nircmd nircmdc "
    # реестр, службы, доступ, диски, загрузка, питание
    "regedit regedt32 reg regini mmc msconfig taskmgr procexp procexp64 processhacker systeminformer schtasks at sc "
    "net net1 netsh icacls cacls takeown runas secedit auditpol gpupdate cipher fsutil diskpart format chkdsk vssadmin "
    "wbadmin bcdedit bcdboot bootrec bootsect reagentc dism dismhost sfc pnputil manage-bde powercfg shutdown logoff "
    "tsdiscon rwinsta msiexec wusa sdbinst wevtutil mountvol subst taskkill tskill robocopy xcopy "
    # сама Windows, защита и сам ассистент
    "explorer svchost csrss lsass lsaiso winlogon wininit services smss dwm sihost fontdrvhost ctfmon userinit logonui "
    "taskhostw runtimebroker dllhost searchhost startmenuexperiencehost shellexperiencehost textinputhost spoolsv "
    "registry system audiodg wudfhost securityhealthservice securityhealthsystray msmpeng nissrv mpcmdrun smartscreen "
    "trustedinstaller tiworker cloudflared"
).split())
BLOCKED_VARIANTS = re.compile(r"(powershell|pwsh).*"
                              r"|(python|pythonw|pypy|perl|wperl|ruby|rubyw|php|php-cgi|lua|luajit|node)[\d._-]*")
SHELLS = frozenset("cmd powershell pwsh bash wsl wt wscript cscript mshta rundll32 regsvr32 msiexec".split())
SCRIPT_SUFFIXES = tuple(SCRIPT_TYPES)
FORBIDDEN_PROGRAM = "Эта программа запрещена из соображений безопасности."


def program_name(path: str) -> str:
    return path.strip().rstrip(". ").replace("\\", "/").rsplit("/", 1)[-1].lower().removesuffix(".exe")


def is_blocked(program: str) -> bool:
    name = program_name(program)
    return name in BLOCKED_PROGRAMS or BLOCKED_VARIANTS.fullmatch(name) is not None or name.endswith(SCRIPT_SUFFIXES)


def check_process(name: str) -> None:
    """Имя процесса для taskkill: без масок, иначе закрылось бы лишнее."""
    if is_blocked(name) or any(c in name for c in '*?/\\:"<>|'):
        raise ToolError(FORBIDDEN_PROGRAM)


def _calls_shell(argument: str) -> bool:
    words = re.split(r"[\s\"'=,;|&]+", os.path.expandvars(argument))
    return any(program_name(w) in SHELLS or w.lower().endswith((".bat", ".cmd", ".ps1", ".vbs")) for w in words if w)


def check_program(command: str, args: Iterable[str] = (), writable: Iterable[Path] = ()) -> None:
    """Программа из config.json. Лежать она может где угодно, но это не оболочка и не подложенный файл."""
    value = os.path.expandvars(command)
    if is_blocked(command) or is_blocked(value) or any(_calls_shell(a) for a in args):
        raise ToolError(FORBIDDEN_PROGRAM)
    if os.name != "nt":
        return
    path = value.strip().replace("/", "\\")
    if os.path.splitext(path.rstrip(". "))[1].lower() not in ("", ".exe"):
        raise ToolError("Запускать можно только программы .exe.")
    located = _lexical(path) if "\\" in path or ":" in path else shutil.which(path) or ""
    real = os.path.realpath(located) if located else ""
    if real.startswith("\\\\"):
        raise ToolError("Запрещено: программы из сети не запускаются.")
    if real and is_blocked(real):  # ссылка на запрещённую программу
        raise ToolError(FORBIDDEN_PROGRAM)
    if real and any(Path(real).is_relative_to(folder) for folder in writable):
        raise ToolError("Запрещено: программа лежит в папке, где ассистент сам может менять файлы. "
                        "Перенесите её в другую папку или уберите эту папку из folders.")

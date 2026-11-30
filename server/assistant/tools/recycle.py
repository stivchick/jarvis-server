"""Удаление только в корзину Windows. Если файл в корзину не помещается, он не удаляется вовсе."""

import ctypes
import logging
import os
from ctypes import POINTER, byref, c_int, c_uint32, c_void_p, c_wchar_p
from pathlib import Path

from assistant.errors import ToolError

log = logging.getLogger(__name__)

_SILENT = 0x0004 | 0x0010 | 0x0400        # без окон: прогресс, вопросы, ошибки
_TO_BIN = 0x0040 | 0x00080000             # с отменой, только корзина
_STOP_ON_ERROR = 0x00100000
_WILL_BE_RECYCLED = 0x80                  # флаг, с которым Windows сообщает: файл попадёт в корзину
_ABORT = -2147467260                      # E_ABORT
_FILE_PATH = 0x80058000                   # SIGDN_FILESYSPATH


def to_bin(path: Path) -> Path | None:
    """Путь внутри корзины, если Windows его сообщила."""
    if os.name != "nt":
        raise ToolError("Удаление в корзину работает только в Windows.")
    import comtypes

    place, problem = None, ""
    comtypes.CoInitialize()
    try:
        place = _delete(path)
    except (comtypes.COMError, OSError) as exc:  # исключение держит объекты COM: отпустить до CoUninitialize
        problem = str(exc)
    finally:
        comtypes.CoUninitialize()
    if path.exists():
        log.warning("Не удалено в корзину: %s", problem or "Windows отклонила удаление")
        raise ToolError("Файл не удалён: он занят другой программой, защищён или не помещается в корзину.")
    return place


def _delete(path: Path) -> Path | None:
    from comtypes import GUID
    from comtypes.client import CreateObject

    com = _interfaces()
    operation = CreateObject(GUID("{3AD05575-8857-4850-9277-11B85BDB8E09}"), interface=com.IFileOperation)
    item = POINTER(com.IShellItem)()
    ctypes.OleDLL("shell32").SHCreateItemFromParsingName(c_wchar_p(str(path)), None,
                                                         byref(com.IShellItem._iid_), byref(item))
    sink = com.Sink()
    cookie = operation.Advise(sink)
    try:
        operation.SetOperationFlags(_SILENT | _TO_BIN | _STOP_ON_ERROR)
        operation.DeleteItem(item, None)
        operation.PerformOperations()
    finally:
        operation.Unadvise(cookie)
    return Path(sink.place) if sink.place else None


_cache = None


def _interfaces():
    """COM-интерфейсы описаны вручную и только один раз: comtypes нужен лишь здесь и лишь в Windows."""
    global _cache
    if _cache is not None:
        return _cache

    from comtypes import COMMETHOD, GUID, HRESULT, COMError, COMObject, IUnknown

    dword, text = c_uint32, c_wchar_p

    def method(name, *types, out=()):
        return COMMETHOD([], HRESULT, name, *((["in"], t) for t in types), *((["out"], t) for t in out))

    class IShellItem(IUnknown):
        _iid_ = GUID("{43826D1E-E718-42EE-BC55-A1E261C37BFE}")
        _methods_ = [method("BindToHandler", c_void_p), method("GetParent", c_void_p),
                     method("GetDisplayName", dword, out=(POINTER(c_void_p),))]

    item = POINTER(IShellItem)

    class IFileOperationProgressSink(IUnknown):
        _iid_ = GUID("{04B0F1A7-9490-44BC-96E1-4296A31252E2}")
        _methods_ = [
            method("StartOperations"), method("FinishOperations", c_int),
            method("PreRenameItem", dword, item, text), method("PostRenameItem", dword, item, text, c_int, item),
            method("PreMoveItem", dword, item, item, text),
            method("PostMoveItem", dword, item, item, text, c_int, item),
            method("PreCopyItem", dword, item, item, text),
            method("PostCopyItem", dword, item, item, text, c_int, item),
            method("PreDeleteItem", dword, item), method("PostDeleteItem", dword, item, c_int, item),
            method("PreNewItem", dword, item, text),
            method("PostNewItem", dword, item, text, text, dword, c_int, item),
            method("UpdateProgress", dword, dword), method("ResetTimer"), method("PauseTimer"),
            method("ResumeTimer"),
        ]

    class IFileOperation(IUnknown):
        _iid_ = GUID("{947AAB5F-0A5C-4C13-B4D6-4BF7836FC9F8}")
        _methods_ = [
            method("Advise", POINTER(IFileOperationProgressSink), out=(POINTER(dword),)), method("Unadvise", dword),
            method("SetOperationFlags", dword), method("SetProgressMessage", text),
            method("SetProgressDialog", c_void_p), method("SetProperties", c_void_p),
            method("SetOwnerWindow", c_void_p), method("ApplyPropertiesToItem", item),
            method("ApplyPropertiesToItems", c_void_p), method("RenameItem", item, text, c_void_p),
            method("RenameItems", c_void_p, text), method("MoveItem", item, item, text, c_void_p),
            method("MoveItems", c_void_p, item), method("CopyItem", item, item, text, c_void_p),
            method("CopyItems", c_void_p, item), method("DeleteItem", item, c_void_p),
            method("DeleteItems", c_void_p), method("NewItem", item, dword, text, text, c_void_p),
            method("PerformOperations"),
        ]

    class Sink(COMObject):
        """Windows спрашивает разрешение перед удалением. Параметр this обязателен: только с ним comtypes
        передаёт Windows наш код ответа, без него отказ был бы молча потерян."""

        _com_interfaces_ = [IFileOperationProgressSink]
        place = ""

        def _ok(self, this, *_):
            return 0

        StartOperations = FinishOperations = PreRenameItem = PostRenameItem = PreMoveItem = PostMoveItem = _ok
        PreCopyItem = PostCopyItem = PreNewItem = PostNewItem = _ok
        UpdateProgress = ResetTimer = PauseTimer = ResumeTimer = _ok

        def PreDeleteItem(self, this, flags, _item):
            return 0 if flags & _WILL_BE_RECYCLED else _ABORT

        def PostDeleteItem(self, this, _flags, _item, _result, recycled):
            if recycled:
                try:
                    raw = recycled.GetDisplayName(_FILE_PATH)
                    self.place = ctypes.wstring_at(raw)
                    ctypes.windll.ole32.CoTaskMemFree(c_void_p(raw))
                except COMError as exc:  # файл уже в корзине, неизвестно лишь его новое имя
                    log.debug("Место в корзине неизвестно: %s", exc)
            return 0

    class Interfaces:
        pass

    Interfaces.IShellItem, Interfaces.IFileOperation, Interfaces.Sink = IShellItem, IFileOperation, Sink
    _cache = Interfaces
    return _cache

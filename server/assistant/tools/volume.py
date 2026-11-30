"""Громкость Windows."""

import os

from assistant.errors import ToolError


def set_volume(level: int | None = None, mute: bool | None = None) -> str:
    if os.name != "nt":
        raise ToolError("Управление громкостью работает только в Windows.")
    import comtypes
    from pycaw.pycaw import AudioUtilities

    comtypes.CoInitialize()
    try:
        volume = AudioUtilities.GetSpeakers().EndpointVolume
        if level is not None:
            volume.SetMasterVolumeLevelScalar(max(0, min(100, int(level))) / 100, None)
        if mute is not None:
            volume.SetMute(bool(mute), None)
        result = (f"Громкость {round(volume.GetMasterVolumeLevelScalar() * 100)}%, "
                  f"звук {'выключен' if volume.GetMute() else 'включён'}.")
        del volume  # освободить COM-объект до CoUninitialize
        return result
    finally:
        comtypes.CoUninitialize()

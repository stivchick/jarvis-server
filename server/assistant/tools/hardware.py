"""Температуры и нагрузка. Права администратора ассистенту не нужны:
GPU NVIDIA читается напрямую, температуры CPU и дисков — из LibreHardwareMonitor."""

import logging
import os
import socket
from typing import Any

import httpx2
import psutil

log = logging.getLogger(__name__)

LHM_TIMEOUT = 4
LHM_HINT = ("Температуры процессора и дисков недоступны: запустите LibreHardwareMonitor от имени "
            "администратора и включите Options → Remote Web Server → Run.")
SKIPPED_SENSORS = ("Distance to TjMax", "Warning", "Critical", "Limit", "Resolution")
COMMON_LOADS = ("Total", "GPU Core", "Memory", "Used Space")


def _nvidia() -> list[dict[str, Any]]:
    try:
        import pynvml

        pynvml.nvmlInit()
    except Exception as exc:  # нет карты NVIDIA или драйвера
        log.debug("NVML недоступен: %r", exc)
        return []
    cards: list[dict[str, Any]] = []
    try:
        for index in range(pynvml.nvmlDeviceGetCount()):
            cards.append(_nvidia_card(pynvml, pynvml.nvmlDeviceGetHandleByIndex(index)))
    except Exception as exc:
        log.warning("Видеокарты прочитаны не полностью: %r", exc)
    finally:
        pynvml.nvmlShutdown()
    return cards


def _nvidia_card(nvml, gpu) -> dict[str, Any]:
    card: dict[str, Any] = {}
    for key, read in {
        "name": lambda: nvml.nvmlDeviceGetName(gpu),
        "temperature_c": lambda: nvml.nvmlDeviceGetTemperature(gpu, nvml.NVML_TEMPERATURE_GPU),
        "load_percent": lambda: nvml.nvmlDeviceGetUtilizationRates(gpu).gpu,
        "memory_used_gb": lambda: round(nvml.nvmlDeviceGetMemoryInfo(gpu).used / 2**30, 1),
        "memory_total_gb": lambda: round(nvml.nvmlDeviceGetMemoryInfo(gpu).total / 2**30, 1),
        "fan_percent": lambda: nvml.nvmlDeviceGetFanSpeed(gpu),
        "power_w": lambda: round(nvml.nvmlDeviceGetPowerUsage(gpu) / 1000),
    }.items():
        try:
            value = read()
        except Exception as exc:  # не все датчики есть на всех картах
            log.debug("Датчик %s недоступен: %r", key, exc)
            continue
        card[key] = value.decode() if isinstance(value, bytes) else value
    return card


def parse_lhm(tree: dict[str, Any]) -> list[dict[str, str]]:
    """Дерево data.json: ... железо → категория (Temperatures, Load) → датчик."""
    found: list[dict[str, str]] = []

    def walk(node: dict[str, Any], path: list[str]) -> None:
        children = node.get("Children") or []
        if not children and len(path) >= 2 and path[-1] in ("Temperatures", "Load"):
            name, value = node.get("Text", ""), node.get("Value", "")
            if value and value[0] in "-0123456789" and not any(s in name for s in SKIPPED_SENSORS):
                found.append({"device": path[-2], "kind": path[-1], "sensor": name, "value": value})
        for child in children:
            walk(child, path + [node.get("Text", "")])

    walk(tree, [])
    # Датчиков загрузки десятки (по ядрам): оставляем общие.
    return [s for s in found if s["kind"] == "Temperatures"
            or any(word in s["sensor"] for word in COMMON_LOADS)][:60]


def quick_status() -> dict[str, float | None]:
    """Лёгкая сводка для главного экрана телефона: без пауз и внешних запросов."""
    root = os.getenv("SystemDrive", "") + os.sep if os.name == "nt" else os.sep
    try:
        disk = psutil.disk_usage(root).percent
    except OSError:
        disk = None
    return {"cpu_percent": psutil.cpu_percent(interval=None),
            "ram_percent": psutil.virtual_memory().percent, "disk_percent": disk}


def wake_targets() -> list[dict[str, str]]:
    """MAC-адреса для Wake-on-LAN: телефон запоминает их, пока ПК включён."""
    targets = []
    stats = psutil.net_if_stats()
    for name, addresses in psutil.net_if_addrs().items():
        if name.startswith("vEthernet") or not (name in stats and stats[name].isup):
            continue  # виртуальные сети WSL/Hyper-V и отключённые адаптеры
        mac = next((a.address for a in addresses if a.family == psutil.AF_LINK and a.address), "")
        ip = next((a.address for a in addresses if a.family == socket.AF_INET
                   and not a.address.startswith(("127.", "169.254."))), "")
        if ip and len(mac) == 17 and mac.strip("0-:"):
            targets.append({"name": name, "mac": mac, "ip": ip})
    return targets


def _disks() -> list[dict[str, Any]]:
    disks = []
    for part in psutil.disk_partitions(all=False):
        try:
            usage = psutil.disk_usage(part.mountpoint)
        except OSError:
            continue  # пустой дисковод и т. п.
        disks.append({"drive": part.mountpoint, "used_percent": usage.percent,
                      "free_gb": round(usage.free / 2**30), "total_gb": round(usage.total / 2**30)})
    return disks


class HardwareTool:
    def __init__(self, lhm_url: str) -> None:
        self._lhm_url = lhm_url

    def get_pc_status(self) -> dict[str, Any]:
        memory = psutil.virtual_memory()
        result: dict[str, Any] = {
            "cpu_load_percent": psutil.cpu_percent(interval=1),
            "ram": {"used_gb": round((memory.total - memory.available) / 2**30, 1),
                    "total_gb": round(memory.total / 2**30, 1), "used_percent": memory.percent},
            "disks": _disks(),
            "gpu": _nvidia(),
        }
        try:
            response = httpx2.get(self._lhm_url, timeout=LHM_TIMEOUT, trust_env=False)
            response.raise_for_status()
            result["sensors"] = parse_lhm(response.json())
        except (httpx2.HTTPError, ValueError, AttributeError) as exc:
            log.debug("LibreHardwareMonitor недоступен: %r", exc)
            result["note"] = LHM_HINT
        return result


psutil.cpu_percent(interval=None)  # первый замер всегда 0: запускаем отсчёт заранее

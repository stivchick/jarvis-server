"""Проверка и нормализация изображения до того, как оно куда-либо попадёт.

Формат определяется по содержимому (сигнатура + Pillow), а не по имени файла и не по Content-Type клиента. Принимаются
только JPEG, PNG и WebP с одним кадром. SVG, HTML, GIF, HEIC, архивы, исполняемые и всё неизвестное — отказ.
Размеры проверяются по заголовку ДО декодирования (защита от «бомб» распаковки). Результат — новый файл без EXIF, XMP,
GPS, ICC и текстовых блоков: метаданные не копируются, ориентация из EXIF применяется к пикселям заранее."""

import io
import logging
import threading
import warnings
from dataclasses import dataclass

from PIL import Image, ImageOps, UnidentifiedImageError

from assistant.errors import ToolError

log = logging.getLogger(__name__)

MAX_BYTES = 15 * 1024 * 1024        # исходный файл
MAX_PIXELS = 32_000_000             # исходное изображение
MAX_SIDE = 20_000                   # одна сторона: узкая полоска в 32 Мп тоже не нужна
MAX_IMAGES = 4                      # в одном сообщении
MAX_TOTAL_BYTES = 30 * 1024 * 1024  # исходных в одном сообщении (проверяет API)
# Длинная сторона после нормализации. «Обычный» — фото и предметы; «детальный» — мелкий текст, скриншоты, таблицы.
LONG_SIDE = {"normal": 2048, "high": 3072}
JPEG_QUALITY = {"normal": 88, "high": 94}
DETAILS = tuple(LONG_SIDE)
PREPARED_MAX = 6 * 1024 * 1024      # подготовленное: запрос с 4 изображениями остаётся меньше 20 МБ встроенных данных

SIGNATURES = (
    (b"\xff\xd8\xff", "JPEG"),
    (b"\x89PNG\r\n\x1a\n", "PNG"),
)
_slots = threading.BoundedSemaphore(2)  # декодирование тяжёлое: не больше двух одновременно


@dataclass(frozen=True)
class Prepared:
    data: bytes
    mime: str
    width: int
    height: int
    source_width: int
    source_height: int
    detail: str


def sniff(data: bytes) -> str:
    """JPEG, PNG, WEBP — или понятный отказ. Только по первым байтам."""
    head = data[:32]
    for magic, kind in SIGNATURES:
        if head.startswith(magic):
            return kind
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "WEBP"
    if head[:6] in (b"GIF87a", b"GIF89a"):
        raise ToolError("GIF и анимация пока не поддерживаются: пришлите JPEG, PNG или WebP.")
    if head[4:12] in (b"ftypheic", b"ftypheix", b"ftypmif1", b"ftypmsf1", b"ftypheif", b"ftyphevc", b"ftypavif"):
        raise ToolError("HEIC/HEIF/AVIF на сервере не открываются: на телефоне Джарвис переводит снимок в JPEG сам, "
                        "а с ПК пришлите JPEG или PNG.")
    if head.lstrip()[:1] == b"<":
        raise ToolError("SVG и HTML не принимаются как изображение.")
    raise ToolError("Это не изображение JPEG, PNG или WebP (или файл повреждён).")


def _open(data: bytes, kind: str) -> Image.Image:
    with warnings.catch_warnings():
        warnings.simplefilter("error", Image.DecompressionBombWarning)
        try:
            image = Image.open(io.BytesIO(data), formats=[kind])
        except (UnidentifiedImageError, Image.DecompressionBombError, Image.DecompressionBombWarning, OSError,
                SyntaxError, ValueError) as exc:
            raise ToolError("Изображение повреждено или его формат не совпадает с содержимым.") from exc
    width, height = image.size
    if width < 1 or height < 1 or width * height > MAX_PIXELS or max(width, height) > MAX_SIDE:
        raise ToolError(f"Слишком большое изображение: {width}×{height}. Не больше {MAX_PIXELS // 1_000_000} Мп.")
    if getattr(image, "n_frames", 1) > 1 or getattr(image, "is_animated", False):
        raise ToolError("Анимированные изображения пока не поддерживаются: пришлите один кадр.")
    return image


def prepare(data: bytes, detail: str = "normal") -> Prepared:
    """Блокирующее: звать через asyncio.to_thread. ToolError — понятная причина отказа."""
    if detail not in LONG_SIDE:
        detail = "normal"
    if not data:
        raise ToolError("Файл пустой.")
    if len(data) > MAX_BYTES:
        raise ToolError(f"Изображение больше {MAX_BYTES // 1024 // 1024} МБ.")
    kind = sniff(data)
    with _slots:
        image = _open(data, kind)
        try:
            if kind == "JPEG":  # большой JPEG декодируется сразу уменьшенным: меньше памяти и времени
                image.draft("RGB", (LONG_SIDE[detail], LONG_SIDE[detail]))
            with warnings.catch_warnings():
                warnings.simplefilter("error", Image.DecompressionBombWarning)
                image.load()
            image = ImageOps.exif_transpose(image)  # ориентация до удаления EXIF
            return _normalize(image, detail, _open(data, kind).size)
        except ToolError:
            raise
        except (OSError, ValueError, SyntaxError, Image.DecompressionBombError,
                Image.DecompressionBombWarning, MemoryError) as exc:
            log.info("Изображение не декодировано: %s", type(exc).__name__)
            raise ToolError("Изображение повреждено: его не удалось прочитать.") from exc
        finally:
            image.close()


def from_screen(image: Image.Image, detail: str = "high") -> Prepared:
    """Снимок монитора (уже пиксели, без метаданных) — те же размеры и формат, что у загруженных."""
    width, height = image.size
    if width * height > MAX_PIXELS * 2:
        raise ToolError("Монитор слишком большой для анализа целиком: выберите область.")
    with _slots:
        return _normalize(image, detail if detail in LONG_SIDE else "high", (width, height))


def _normalize(image: Image.Image, detail: str, source: tuple[int, int]) -> Prepared:
    limit = LONG_SIDE[detail]
    if image.mode not in ("RGB", "L"):
        rgba = image.convert("RGBA")
        flat = Image.new("RGB", rgba.size, (255, 255, 255))  # прозрачное — на белом, как в просмотрщике
        flat.paste(rgba, mask=rgba.getchannel("A"))
        image = flat
    elif image.mode == "L":
        image = image.convert("RGB")
    if max(image.size) > limit:
        image = image.copy()
        image.thumbnail((limit, limit), Image.Resampling.LANCZOS)
    out = io.BytesIO()
    # Новый файл без exif, icc_profile, xmp и комментариев. Для детального — без цветового прореживания: мелкий
    # цветной текст остаётся читаемым.
    image.save(out, "JPEG", quality=JPEG_QUALITY[detail], optimize=True, subsampling=0 if detail == "high" else 2)
    result = out.getvalue()
    if len(result) > PREPARED_MAX:
        raise ToolError("После подготовки изображение всё ещё слишком большое. Обрежьте его или уменьшите.")
    return Prepared(result, "image/jpeg", image.width, image.height, source[0], source[1], detail)


def crop(data: bytes, box: tuple[float, float, float, float], detail: str = "high") -> Prepared:
    """Область уже подготовленного изображения; box — доли ширины и высоты (left, top, right, bottom) от 0 до 1."""
    left, top, right, bottom = (max(0.0, min(1.0, float(v))) for v in box)
    if right - left < 0.02 or bottom - top < 0.02:
        raise ToolError("Выделенная область слишком маленькая.")
    with _slots, Image.open(io.BytesIO(data)) as image:
        w, h = image.size
        part = image.crop((round(left * w), round(top * h), round(right * w), round(bottom * h)))
        out = io.BytesIO()
        part.convert("RGB").save(out, "JPEG", quality=JPEG_QUALITY["high"], subsampling=0)
    return prepare(out.getvalue(), detail)

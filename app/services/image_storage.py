import io
import threading
import uuid
from contextlib import contextmanager
from pathlib import Path

from loguru import logger
from PIL import Image, ImageFile, ImageOps, UnidentifiedImageError

# Папка app/static считается от файла модуля
STATIC_DIR = Path(__file__).resolve().parent.parent / "static"
PRODUCTS_DIR = STATIC_DIR / "img" / "products"

ALLOWED_FORMATS = {"JPEG", "PNG", "WEBP"}
MAX_IMAGE_BYTES = 5 * 1024 * 1024
MAX_IMAGE_SIDE = 1200 # Длинная сторона после обработки в px


# Lock нужен, чтобы параллельные загрузки не перепутали «прежнее» значение флага при его восстановлении.
_strict_lock = threading.Lock()

# WeasyPrint при импорте включает ImageFile.LOAD_TRUNCATED_IMAGES = True для всего процесса
# Из-за этого Pillow молча принимает обрезанные файлы
@contextmanager
def _strict_decoding():
    with _strict_lock:
        previous = ImageFile.LOAD_TRUNCATED_IMAGES
        ImageFile.LOAD_TRUNCATED_IMAGES = False
        try:
            yield
        finally:
            ImageFile.LOAD_TRUNCATED_IMAGES = previous


class InvalidImageError(Exception):
    """Файл не является допустимым изображением.
    Code - код ошибки для словаря: err.image_corrupt и err.image_format."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def save_product_image(data: bytes) -> str:
    """Проверяет изображение, приводит к единому виду и сохраняет на диск.
    Возвращает путь относительно /static, который будет в Product.image_path."""
    try:
        with _strict_decoding():
            img = Image.open(io.BytesIO(data))
            # Формат на основе содержимого
            fmt = img.format
            # Само декодирование файла: обрезанный файл здесь должен падать с OSError
            img.load()
    except (UnidentifiedImageError, Image.DecompressionBombError, OSError) as e:
        raise InvalidImageError("image_corrupt") from e

    if fmt not in ALLOWED_FORMATS:
        raise InvalidImageError("image_format")

    # Учитываем поворот из EXIF (фото с телефона)
    img = ImageOps.exif_transpose(img)
    # Уменьшаем, если больше лимита с сохранением пропорций
    img.thumbnail((MAX_IMAGE_SIDE, MAX_IMAGE_SIDE))
    if img.mode not in ("RGB", "RGBA"):
        img = img.convert("RGB")

    PRODUCTS_DIR.mkdir(parents=True, exist_ok=True)
    # Генерируем имя для файла
    filename = f"{uuid.uuid4().hex}.webp"
    # Перекодирование + убираем EXIF и другие метаданные
    img.save(PRODUCTS_DIR / filename, "WEBP", quality=85)

    return f"img/products/{filename}"


def delete_product_image(rel_path: str | None) -> None:
    """Удаляет файл картинки, если он лежит внутри папки картинок товаров."""
    if not rel_path:
        return
    path = (STATIC_DIR / rel_path).resolve()
    # Проверка на то, что путь остается внутри нашей папки
    if PRODUCTS_DIR.resolve() not in path.parents:
        logger.warning("Удаление файла вне папки изображений отклонено | путь={}", rel_path)
        return
    try:
        path.unlink(missing_ok=True)
    except OSError as e:
        # Файл-сирота не должен вызывать 500, т.к. путь в БД к файлу уже будет обновлён
        logger.warning("Не удалось удалить файл изображения | путь={} ошибка={}", rel_path, e)
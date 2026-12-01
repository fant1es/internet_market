import io
import os
import re

import pytest
from PIL import Image
from sqlalchemy import select

from app.models import Product
from app.services import image_storage, product_image_service
from app.services.image_storage import MAX_IMAGE_BYTES, MAX_IMAGE_SIDE


# Загрузка и удаление изображения товара: POST/DELETE /admin/products/{id}/image.
# Файлы пишутся во временную папку (см. static_dir), настоящая app/static не затрагивается.

PATH_RE = re.compile(r"^img/products/[0-9a-f]{32}\.webp$")


# region --- Помощники --------------------------------------------------------------
@pytest.fixture(autouse=True)
def static_dir(tmp_path, monkeypatch):
    """Подменяет папку статики на временную для всех тестов файла: ни один тест не пишет в app/static."""
    static = tmp_path / "static"
    static.mkdir()
    monkeypatch.setattr(image_storage, "STATIC_DIR", static)
    monkeypatch.setattr(image_storage, "PRODUCTS_DIR", static / "img" / "products")
    return static


def stored_files(static) -> list[str]:
    """Все сохранённые картинки товаров (пути относительно static)."""
    folder = static / "img" / "products"
    if not folder.exists():
        return []
    return sorted(p.relative_to(static).as_posix() for p in folder.iterdir())


def make_image(fmt: str = "PNG", size: tuple[int, int] = (64, 48), mode: str = "RGB", **save_kwargs) -> bytes:
    buffer = io.BytesIO()
    Image.new(mode, size).save(buffer, format=fmt, **save_kwargs)
    return buffer.getvalue()


def noisy_png(size: tuple[int, int] = (200, 200)) -> bytes:
    """PNG из случайных пикселей: не сжимается, поэтому обрезка точно ломает данные."""
    buffer = io.BytesIO()
    Image.frombytes("RGB", size, os.urandom(size[0] * size[1] * 3)).save(buffer, format="PNG")
    return buffer.getvalue()


async def upload(client, product_id: int, data: bytes, filename: str = "photo.png",
                 content_type: str = "image/png"):
    return await client.post(
        f"/admin/products/{product_id}/image", files={"file": (filename, data, content_type)}
    )


async def db_image_path(db_session, product_id: int) -> str | None:
    return await db_session.scalar(select(Product.image_path).where(Product.id == product_id))
# endregion


# region --- Успешная загрузка ------------------------------------------------------
async def test_upload_success(admin_client, db_session, static_dir, make_product):
    product = await make_product()

    response = await upload(admin_client, product.id, make_image("PNG"))

    assert response.status_code == 200
    path = response.json()["image_path"]
    assert PATH_RE.match(path)
    assert (static_dir / path).is_file()                          # файл реально лежит на диске
    assert await db_image_path(db_session, product.id) == path    # и путь записан в БД
    assert stored_files(static_dir) == [path]


@pytest.mark.parametrize("fmt", ["PNG", "JPEG", "WEBP"])
async def test_upload_allowed_formats_are_saved_as_webp(admin_client, static_dir, make_product, fmt):
    product = await make_product()

    response = await upload(admin_client, product.id, make_image(fmt))

    assert response.status_code == 200
    with Image.open(static_dir / response.json()["image_path"]) as saved:
        assert saved.format == "WEBP"


@pytest.mark.parametrize("fmt, mode", [("PNG", "L"), ("PNG", "P"), ("PNG", "RGBA"), ("JPEG", "CMYK")])
async def test_upload_various_color_modes(admin_client, static_dir, make_product, fmt, mode):
    product = await make_product()

    response = await upload(admin_client, product.id, make_image(fmt, mode=mode))

    assert response.status_code == 200
    assert (static_dir / response.json()["image_path"]).is_file()


async def test_format_is_detected_by_content_not_by_name(admin_client, make_product):
    """JPEG под именем .png принимается: проверяется содержимое, а не расширение и content-type."""
    product = await make_product()

    response = await upload(admin_client, product.id, make_image("JPEG"), "photo.png", "image/png")

    assert response.status_code == 200


async def test_user_filename_does_not_affect_stored_name(admin_client, make_product):
    """Имя файла придумывает сервер (uuid), а присланное имя игнорируется."""
    product = await make_product()

    response = await upload(admin_client, product.id, make_image("PNG"), "../../evil.php", "image/png")

    assert response.status_code == 200
    path = response.json()["image_path"]
    assert PATH_RE.match(path)
    assert "evil" not in path and ".." not in path
# endregion


# region --- Обработка изображения --------------------------------------------------
@pytest.mark.parametrize("size, expected", [
    ((3000, 2000), (MAX_IMAGE_SIDE, 800)),     # альбомное: длинная сторона до лимита
    ((2000, 3000), (800, MAX_IMAGE_SIDE)),     # портретное
    ((100, 80), (100, 80)),                    # маленькое не увеличивается
])
async def test_image_is_resized_keeping_proportions(admin_client, static_dir, make_product, size, expected):
    product = await make_product()

    response = await upload(admin_client, product.id, make_image("PNG", size))

    with Image.open(static_dir / response.json()["image_path"]) as saved:
        assert saved.size == expected


async def test_exif_orientation_is_applied(admin_client, static_dir, make_product):
    """Фото с телефона: ориентация из EXIF применяется к пикселям (200x100 с поворотом 90° становится 100x200)."""
    exif = Image.Exif()
    exif[0x0112] = 6
    product = await make_product()

    response = await upload(admin_client, product.id, make_image("JPEG", (200, 100), exif=exif), "p.jpg", "image/jpeg")

    with Image.open(static_dir / response.json()["image_path"]) as saved:
        assert saved.size == (100, 200)


async def test_exif_metadata_is_stripped(admin_client, static_dir, make_product):
    """Метаданные камеры (а в них бывают GPS-координаты) не попадают в сохранённый файл."""
    exif = Image.Exif()
    exif[0x010F] = "SecretCamera"      # производитель камеры
    product = await make_product()

    response = await upload(admin_client, product.id, make_image("JPEG", exif=exif), "p.jpg", "image/jpeg")

    saved_bytes = (static_dir / response.json()["image_path"]).read_bytes()
    assert b"SecretCamera" not in saved_bytes
# endregion


# region --- Отклонённые файлы ------------------------------------------------------
@pytest.mark.parametrize("fmt", ["GIF", "BMP", "TIFF"])
async def test_valid_image_of_disallowed_format(admin_client, static_dir, make_product, fmt):
    """Настоящая картинка, но формат не из разрешённых (JPEG/PNG/WEBP)."""
    product = await make_product()

    response = await upload(admin_client, product.id, make_image(fmt))

    assert response.status_code == 415
    assert stored_files(static_dir) == []


@pytest.mark.parametrize("data", [
    b"",
    b"just some text",
    b"<svg xmlns='http://www.w3.org/2000/svg'><script>alert(1)</script></svg>",
    b"<?php system($_GET['c']); ?>",
    b"\x89PNG\r\n\x1a\n" + b"garbage",        # правильная сигнатура, но внутри мусор
], ids=["empty", "text", "svg-with-script", "php", "png-signature-only"])
async def test_not_an_image(admin_client, static_dir, make_product, data):
    """Что бы ни заявлял content-type, не-картинка отклоняется, и на диск ничего не попадает."""
    product = await make_product()

    response = await upload(admin_client, product.id, data, "photo.png", "image/png")

    assert response.status_code == 415
    assert stored_files(static_dir) == []


async def test_truncated_image(admin_client, static_dir, make_product):
    product = await make_product()
    png = noisy_png()

    response = await upload(admin_client, product.id, png[: len(png) // 2])

    assert response.status_code == 415
    assert stored_files(static_dir) == []


async def test_too_large_file(admin_client, static_dir, make_product):
    product = await make_product()

    response = await upload(admin_client, product.id, b"\0" * (MAX_IMAGE_BYTES + 1000))

    assert response.status_code == 413
    assert stored_files(static_dir) == []


async def test_size_limit_boundary(admin_client, make_product):
    """Ровно MAX байт проходит проверку размера (дальше уже не картинка: 415, а не 413)."""
    product = await make_product()

    response = await upload(admin_client, product.id, b"\0" * MAX_IMAGE_BYTES)

    assert response.status_code == 415


async def test_missing_file_field(admin_client, make_product):
    product = await make_product()

    response = await admin_client.post(f"/admin/products/{product.id}/image")

    assert response.status_code == 422


async def test_rejected_upload_keeps_existing_image(admin_client, db_session, static_dir, make_product):
    """Неудачная замена не ломает текущую картинку: ни файл, ни путь в БД не меняются."""
    product = await make_product()
    good = (await upload(admin_client, product.id, make_image("PNG"))).json()["image_path"]

    response = await upload(admin_client, product.id, b"not an image")

    assert response.status_code == 415
    assert await db_image_path(db_session, product.id) == good
    assert stored_files(static_dir) == [good]
# endregion


# region --- Замена и удаление ------------------------------------------------------
async def test_replace_image_removes_old_file(admin_client, db_session, static_dir, make_product):
    product = await make_product()
    first = (await upload(admin_client, product.id, make_image("PNG"))).json()["image_path"]

    second = (await upload(admin_client, product.id, make_image("JPEG"))).json()["image_path"]

    assert second != first
    assert await db_image_path(db_session, product.id) == second
    assert stored_files(static_dir) == [second]        # старый файл удалён, сирот нет


async def test_replace_when_old_file_is_missing(admin_client, static_dir, make_product):
    """В БД путь есть, а файла на диске уже нет (например, удалили руками): замена всё равно проходит."""
    product = await make_product(image_path="img/products/ghost.webp")

    response = await upload(admin_client, product.id, make_image("PNG"))

    assert response.status_code == 200
    assert stored_files(static_dir) == [response.json()["image_path"]]


async def test_delete_image(admin_client, db_session, static_dir, make_product):
    product = await make_product()
    await upload(admin_client, product.id, make_image("PNG"))

    response = await admin_client.delete(f"/admin/products/{product.id}/image")

    assert response.status_code == 200
    assert response.json()["image_path"] is None
    assert await db_image_path(db_session, product.id) is None
    assert stored_files(static_dir) == []


async def test_delete_image_when_there_is_none(admin_client, make_product):
    """Повторное удаление безопасно: идемпотентно, без ошибки."""
    product = await make_product()

    response = await admin_client.delete(f"/admin/products/{product.id}/image")

    assert response.status_code == 200
    assert response.json()["image_path"] is None


async def test_image_endpoints_unknown_product(admin_client, static_dir):
    uploaded = await upload(admin_client, 999999, make_image("PNG"))
    deleted = await admin_client.delete("/admin/products/999999/image")

    assert uploaded.status_code == 404
    assert deleted.status_code == 404
    assert stored_files(static_dir) == []      # для несуществующего товара файл не сохраняется


@pytest.mark.parametrize("bad_path", ["secret.txt", "img/products/../../secret.txt"],
                         ids=["outside-products", "traversal"])
async def test_delete_never_touches_files_outside_products_dir(admin_client, db_session, static_dir,
                                                               make_product, bad_path):
    """Даже если в БД попал «плохой» путь, удаление не выходит за папку изображений товаров."""
    secret = static_dir / "secret.txt"
    secret.write_text("do not delete")
    product = await make_product(image_path=bad_path)

    response = await admin_client.delete(f"/admin/products/{product.id}/image")

    assert response.status_code == 200
    assert secret.exists()
    assert await db_image_path(db_session, product.id) is None
# endregion


# region --- Сбой БД ----------------------------------------------------------------
async def _boom(*args, **kwargs):
    raise RuntimeError("db is down")


async def _call_expecting_failure(coro):
    """Необработанная ошибка либо пробрасывается в тест, либо превращается в 500: оба варианта допустимы."""
    try:
        response = await coro
    except RuntimeError:
        return
    assert response.status_code >= 500


async def test_failed_commit_leaves_no_orphan_file(admin_client, static_dir, make_product, monkeypatch):
    """БД не приняла новый путь: свежесохранённый файл удаляется, а старая картинка остаётся."""
    product = await make_product()
    old = (await upload(admin_client, product.id, make_image("PNG"))).json()["image_path"]
    monkeypatch.setattr(product_image_service, "_commit_path", _boom)

    await _call_expecting_failure(upload(admin_client, product.id, make_image("JPEG")))

    assert stored_files(static_dir) == [old]


async def test_failed_commit_on_delete_keeps_file(admin_client, static_dir, make_product, monkeypatch):
    """Путь в БД не очистился: файл не удаляется, чтобы картинка не пропала с карточки."""
    product = await make_product()
    old = (await upload(admin_client, product.id, make_image("PNG"))).json()["image_path"]
    monkeypatch.setattr(product_image_service, "_commit_path", _boom)

    await _call_expecting_failure(admin_client.delete(f"/admin/products/{product.id}/image"))

    assert stored_files(static_dir) == [old]
# endregion


# region --- Доступ -----------------------------------------------------------------
async def test_image_upload_requires_admin(client, user_client, static_dir, make_product):
    product = await make_product()

    anonymous = await upload(client, product.id, make_image("PNG"))
    regular_user = await upload(user_client, product.id, make_image("PNG"))

    assert anonymous.status_code == 401
    assert regular_user.status_code == 403
    assert stored_files(static_dir) == []


async def test_image_delete_requires_admin(user_client, db_session, static_dir, make_product):
    product = await make_product(image_path="img/products/keep.webp")
    kept = static_dir / "img" / "products" / "keep.webp"
    kept.parent.mkdir(parents=True)
    kept.write_bytes(b"x")

    response = await user_client.delete(f"/admin/products/{product.id}/image")

    assert response.status_code == 403
    assert kept.exists()
    assert await db_image_path(db_session, product.id) == "img/products/keep.webp"
# endregion
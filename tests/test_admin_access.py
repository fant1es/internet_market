import re
from decimal import Decimal

import pytest
from fastapi.routing import APIRoute
from sqlalchemy import func, select, update

from app.main import app
from app.models import Product, User
from app.models.user import UserRole


# Контроль доступа к админке. Роуты /admin/* собираются из самого приложения,
# поэтому новый админский эндпоинт автоматически попадает под все проверки ниже.
#   аноним         -> 401 (не авторизован)
#   обычный user   -> 403 (авторизован, но не админ)
#   админ          -> проходит проверку доступа

def _is_page(route: APIRoute) -> bool:
    """HTML-страницы (app/routers/pages.py) отвечают редиректом, а не 401/403: у них свои тесты ниже."""
    return route.endpoint.__module__.rsplit(".", 1)[-1] == "pages"


def _admin_routes(pages: bool) -> list[tuple[str, str]]:
    found = []
    for route in app.routes:
        if isinstance(route, APIRoute) and route.path.startswith("/admin") and _is_page(route) == pages:
            for method in route.methods - {"HEAD", "OPTIONS"}:
                found.append((method, route.path))
    return sorted(found)


ENDPOINTS = _admin_routes(pages=False)              # JSON API
IDS = [f"{method} {path}" for method, path in ENDPOINTS]
PAGES = [path for _, path in _admin_routes(pages=True)]  # HTML-страницы


def concrete(path: str) -> str:
    """/admin/products/{product_id} -> /admin/products/1"""
    return re.sub(r"\{[^}]+\}", "1", path)


async def call(client, method: str, path: str):
    """Запрос без осмысленного тела: проверка доступа срабатывает раньше валидации."""
    kwargs = {} if method == "GET" else {"json": {}}
    return await client.request(method, concrete(path), **kwargs)


def product_payload(category_id: int, **overrides) -> dict:
    return {
        "category_id": category_id, "brand_id": None, "sku": "ACC-001", "name": "Новый товар",
        "description": "Описание", "price": "99.90", "old_price": None,
        "stock_quantity": 10, "is_active": True, **overrides,
    }


# region --- Все админские роуты ----------------------------------------------------
def test_admin_routes_are_discovered():
    """Защита от тихого провала: если роуты не нашлись, параметризованные тесты просто не запустятся."""
    assert ("GET", "/admin/products") in ENDPOINTS
    assert ("POST", "/admin/products") in ENDPOINTS
    assert len(ENDPOINTS) >= 5  # список, создание, карточка, обновление, скрытие/показ
    assert "/admin" in PAGES    # главная страница админки найдена как HTML-страница


@pytest.mark.parametrize("method, path", ENDPOINTS, ids=IDS)
async def test_anonymous_gets_401(client, method, path):
    response = await call(client, method, path)

    assert response.status_code == 401


@pytest.mark.parametrize("method, path", ENDPOINTS, ids=IDS)
async def test_regular_user_gets_403(user_client, method, path):
    response = await call(user_client, method, path)

    assert response.status_code == 403


@pytest.mark.parametrize("method, path", ENDPOINTS, ids=IDS)
async def test_admin_is_not_blocked(admin_client, method, path):
    """Админа проверка доступа пропускает: дальше может быть 404/422/200, но не 401/403."""
    response = await call(admin_client, method, path)

    assert response.status_code not in (401, 403)
# endregion


# region --- Отказ не оставляет следов ----------------------------------------------
async def test_user_cannot_create_product(user_client, db_session, make_category):
    category = await make_category()

    response = await user_client.post("/admin/products", json=product_payload(category.id))

    assert response.status_code == 403
    assert await db_session.scalar(select(func.count(Product.id))) == 0


async def test_user_cannot_update_product(user_client, db_session, make_product, make_category):
    product = await make_product(name="Исходное имя", price=Decimal("10.00"))
    category = await make_category()

    response = await user_client.put(
        f"/admin/products/{product.id}",
        json=product_payload(category.id, sku=product.sku, name="Взломано", price="1.00"),
    )

    assert response.status_code == 403
    name, price = (await db_session.execute(
        select(Product.name, Product.price).where(Product.id == product.id)
    )).one()
    assert name == "Исходное имя"
    assert price == Decimal("10.00")


async def test_user_cannot_hide_product(user_client, db_session, make_product):
    product = await make_product()

    response = await user_client.patch(f"/admin/products/{product.id}/active", json={"is_active": False})

    assert response.status_code == 403
    assert await db_session.scalar(select(Product.is_active).where(Product.id == product.id)) is True


async def test_user_cannot_read_hidden_product_via_admin(user_client, make_product):
    """Скрытый товар не должен «протекать» обычному пользователю через админский GET."""
    product = await make_product(name="Секретный", is_active=False)

    response = await user_client.get(f"/admin/products/{product.id}")

    assert response.status_code == 403
    assert "Секретный" not in response.text
# endregion


# region --- Сессия и смена роли ----------------------------------------------------
async def test_garbage_token_gets_401(client):
    client.cookies.set("access_token", "not-a-real-jwt")

    response = await client.get("/admin/products")

    assert response.status_code == 401


async def test_demoted_admin_loses_access(admin_client, db_session):
    """Роль проверяется по БД при каждом запросе: разжалованный админ теряет доступ сразу,
    а не когда истечёт его токен."""
    assert (await admin_client.get("/admin/products")).status_code == 200

    await db_session.execute(update(User).where(User.email == "admin@example.com").values(role=UserRole.USER))
    await db_session.commit()

    assert (await admin_client.get("/admin/products")).status_code == 403


async def test_deactivated_admin_loses_access(admin_client, db_session):
    assert (await admin_client.get("/admin/products")).status_code == 200

    await db_session.execute(update(User).where(User.email == "admin@example.com").values(is_active=False))
    await db_session.commit()

    assert (await admin_client.get("/admin/products")).status_code == 401  # account_blocked


async def test_stale_token_loses_access(admin_client, db_session):
    """Смена пароля или почты увеличивает token_version: старые сессии админа сразу перестают работать."""
    assert (await admin_client.get("/admin/products")).status_code == 200

    await db_session.execute(
        update(User).where(User.email == "admin@example.com").values(token_version=User.token_version + 1)
    )
    await db_session.commit()

    assert (await admin_client.get("/admin/products")).status_code == 401  # session_expired
# endregion


# region --- HTML-страницы админки --------------------------------------------------
# Страницы не отдают 401/403, а перенаправляют: гостя на /login, обычного пользователя на главную.

@pytest.mark.parametrize("path", PAGES)
async def test_page_anonymous_redirects_to_login(client, path):
    response = await client.get(concrete(path))

    assert response.is_redirect
    assert response.headers["location"] == "/login"


@pytest.mark.parametrize("path", PAGES)
async def test_page_regular_user_redirects_home(user_client, path):
    response = await user_client.get(concrete(path))

    assert response.is_redirect
    assert response.headers["location"] == "/"


@pytest.mark.parametrize("path", PAGES)
async def test_page_admin_gets_it(admin_client, path):
    response = await admin_client.get(concrete(path))

    assert response.status_code == 200


async def test_page_blocked_admin_redirects_to_login(admin_client, db_session):
    """Заблокированный аккаунт для страниц выглядит как гость."""
    await db_session.execute(update(User).where(User.email == "admin@example.com").values(is_active=False))
    await db_session.commit()

    response = await admin_client.get("/admin")

    assert response.is_redirect
    assert response.headers["location"] == "/login"
# endregion
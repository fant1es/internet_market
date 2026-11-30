from decimal import Decimal

import pytest


# Публичный каталог: доступен без входа, поэтому почти везде используем анонимный `client`.
# Формат списка тот же, что в админке: {items, total, page, page_size, pages}.

def ids_of(response) -> list[int]:
    return [p["id"] for p in response.json()["items"]]


# region --- Доступ -----------------------------------------------------------------
async def test_catalog_is_public(client, make_product):
    """Каталог и карточка товара доступны анониму."""
    product = await make_product()

    assert (await client.get("/products")).status_code == 200
    assert (await client.get(f"/products/{product.id}")).status_code == 200
# endregion


# region --- Карточка товара --------------------------------------------------------
async def test_get_product(client, make_product):
    product = await make_product(name="Конкретный товар", price=Decimal("99.90"), stock_quantity=7)

    response = await client.get(f"/products/{product.id}")

    assert response.status_code == 200
    data = response.json()
    assert data["id"] == product.id
    assert data["name"] == "Конкретный товар"
    assert Decimal(data["price"]) == Decimal("99.90")
    assert data["stock_quantity"] == 7


async def test_get_product_not_found(client):
    assert (await client.get("/products/999999")).status_code == 404


async def test_get_hidden_product(client, make_product):
    """Скрытый товар для покупателя выглядит как несуществующий (404, а не 403)."""
    product = await make_product(is_active=False)

    assert (await client.get(f"/products/{product.id}")).status_code == 404


async def test_get_product_with_hidden_brand(client, make_product, make_brand):
    brand = await make_brand(is_active=False)
    product = await make_product(brand=brand)

    assert (await client.get(f"/products/{product.id}")).status_code == 404


async def test_get_product_invalid_id(client):
    assert (await client.get("/products/abc")).status_code == 422


async def test_product_does_not_leak_internal_fields(client, make_product):
    """Публичный ответ не должен содержать служебных полей."""
    product = await make_product()

    data = (await client.get(f"/products/{product.id}")).json()

    assert "is_active" not in data or data["is_active"] is True
    assert "password_hash" not in data
# endregion


# region --- Список: видимость ------------------------------------------------------
async def test_list_empty(client):
    response = await client.get("/products")

    assert response.status_code == 200
    assert response.json() == {"items": [], "total": 0, "page": 1, "page_size": 12, "pages": 0}


async def test_list_hides_inactive_products(client, make_product):
    visible = await make_product()
    await make_product(is_active=False)

    data = (await client.get("/products")).json()

    assert data["total"] == 1
    assert [p["id"] for p in data["items"]] == [visible.id]


async def test_list_hides_products_of_inactive_brand(client, make_product, make_brand):
    active_brand = await make_brand()
    hidden_brand = await make_brand(is_active=False)
    visible = await make_product(brand=active_brand)
    await make_product(brand=hidden_brand)
    no_brand = await make_product()  # товар без бренда показывается

    data = (await client.get("/products")).json()

    assert data["total"] == 2
    assert set(ids_of(await client.get("/products"))) == {visible.id, no_brand.id}


async def test_list_ignores_is_active_param(client, make_product):
    """Покупатель не может «выпросить» скрытые товары параметром запроса."""
    await make_product()
    await make_product(is_active=False)

    response = await client.get("/products", params={"is_active": "false"})

    assert response.status_code in (200, 422)
    if response.status_code == 200:
        assert response.json()["total"] == 1


async def test_list_out_of_stock_still_visible(client, make_product):
    """Товар с нулевым остатком остаётся в каталоге (его просто нельзя заказать)."""
    product = await make_product(stock_quantity=0)

    data = (await client.get("/products")).json()

    assert [p["id"] for p in data["items"]] == [product.id]
# endregion


# region --- Список: пагинация ------------------------------------------------------
async def test_list_pagination(client, make_product):
    for _ in range(5):
        await make_product()

    page1 = (await client.get("/products", params={"page": 1, "page_size": 2})).json()
    page3 = (await client.get("/products", params={"page": 3, "page_size": 2})).json()

    assert page1["total"] == 5
    assert page1["pages"] == 3
    assert len(page1["items"]) == 2
    assert len(page3["items"]) == 1  # 5 = 2 + 2 + 1


async def test_list_pagination_has_no_overlaps(client, make_product):
    """Страницы не пересекаются и вместе дают все товары ровно один раз."""
    created = [(await make_product()).id for _ in range(5)]

    seen = []
    for page in (1, 2, 3):
        seen += ids_of(await client.get("/products", params={"page": page, "page_size": 2}))

    assert sorted(seen) == sorted(created)
    assert len(seen) == len(set(seen))


async def test_list_pagination_counts_only_visible(client, make_product):
    for _ in range(3):
        await make_product()
    for _ in range(4):
        await make_product(is_active=False)

    data = (await client.get("/products", params={"page_size": 2})).json()

    assert data["total"] == 3
    assert data["pages"] == 2


async def test_list_page_out_of_range(client, make_product):
    await make_product()

    data = (await client.get("/products", params={"page": 10})).json()

    assert data["items"] == []
    assert data["total"] == 1
# endregion


# region --- Список: поиск и фильтры ------------------------------------------------
async def test_search_by_name_is_case_insensitive(client, make_product):
    match = await make_product(name="Phone Alpha")
    await make_product(name="Laptop Beta")

    response = await client.get("/products", params={"search": "ALPHA"})

    assert ids_of(response) == [match.id]


async def test_search_no_matches(client, make_product):
    await make_product(name="Phone Alpha")

    data = (await client.get("/products", params={"search": "zzz"})).json()

    assert data["items"] == []
    assert data["total"] == 0


async def test_search_ignores_blank(client, make_product):
    await make_product()
    await make_product()

    data = (await client.get("/products", params={"search": "   "})).json()

    assert data["total"] == 2


async def test_search_does_not_find_hidden(client, make_product):
    """Поиск не должен раскрывать скрытые товары."""
    await make_product(name="Secret Phone", is_active=False)

    data = (await client.get("/products", params={"search": "secret"})).json()

    assert data["items"] == []


@pytest.mark.parametrize("term", ["%", "_"])
async def test_search_wildcard_alone_matches_nothing(client, make_product, term):
    """Одиночные % и _ ищутся как обычные символы, а не как маска «любой текст»."""
    await make_product(name="Обычный товар")

    data = (await client.get("/products", params={"search": term})).json()

    assert data["items"] == []


async def test_search_percent_is_literal(client, make_product):
    match = await make_product(name="Скидка 100% хлопок")
    await make_product(name="Скидка 1000 хлопок")  # совпал бы, если % работает как маска

    response = await client.get("/products", params={"search": "100%"})

    assert ids_of(response) == [match.id]


async def test_search_underscore_is_literal(client, make_product):
    match = await make_product(name="Модель A_B")
    await make_product(name="Модель AxB")  # совпал бы, если _ работает как «любой символ»

    response = await client.get("/products", params={"search": "A_B"})

    assert ids_of(response) == [match.id]


async def test_filter_by_category_slug(client, make_category, make_product):
    phones = await make_category(slug="phones")
    laptops = await make_category(slug="laptops")
    phone = await make_product(category=phones)
    await make_product(category=laptops)

    data = await client.get("/products", params={"category": "phones"})
    unknown = await client.get("/products", params={"category": "no-such"})

    assert ids_of(data) == [phone.id]
    assert unknown.status_code == 200
    assert unknown.json()["items"] == []


async def test_filter_by_category_hides_inactive(client, make_category, make_product):
    phones = await make_category(slug="phones")
    visible = await make_product(category=phones)
    await make_product(category=phones, is_active=False)

    response = await client.get("/products", params={"category": "phones"})

    assert ids_of(response) == [visible.id]


async def test_combined_search_and_category(client, make_category, make_product):
    phones = await make_category(slug="phones")
    match = await make_product(category=phones, name="Phone One")
    await make_product(category=phones, name="Case Two")  # та же категория, другое имя
    await make_product(name="Phone Three")                # то же имя, другая категория

    response = await client.get("/products", params={"category": "phones", "search": "phone"})

    assert ids_of(response) == [match.id]


@pytest.mark.parametrize("params", [
    {"page": 0},
    {"page": "abc"},
    {"page_size": 0},
    {"page_size": 101},
    {"search": "x" * 101},
], ids=["page-0", "page-not-int", "page_size-0", "page_size-101", "search-too-long"])
async def test_list_invalid_query(client, params):
    response = await client.get("/products", params=params)

    assert response.status_code == 422
# endregion
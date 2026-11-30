import itertools
from decimal import Decimal

import pytest
import pytest_asyncio

from app.models import Attribute, AttributeOption, ProductOption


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


# region --- Видимость: категория ---------------------------------------------------
async def test_hidden_category_hides_its_products(client, make_category, make_product):
    hidden = await make_category(is_active=False)
    await make_product(category=hidden)
    visible = await make_product()

    data = await client.get("/products")

    assert ids_of(data) == [visible.id]


async def test_get_product_of_hidden_category(client, make_category, make_product):
    product = await make_product(category=await make_category(is_active=False))

    assert (await client.get(f"/products/{product.id}")).status_code == 404


async def test_filter_by_hidden_category_slug(client, make_category, make_product):
    hidden = await make_category(slug="hidden", is_active=False)
    await make_product(category=hidden)

    data = (await client.get("/products", params={"category": "hidden"})).json()

    assert data["items"] == []
# endregion


# region --- Фильтр по цене ---------------------------------------------------------
@pytest_asyncio.fixture(scope="function")
async def priced(make_product):
    """Три товара с ценами 10 / 20 / 30. Возвращает словарь цена -> id."""
    return {price: (await make_product(price=Decimal(price))).id for price in ("10.00", "20.00", "30.00")}


async def test_filter_min_price_is_inclusive(client, priced):
    response = await client.get("/products", params={"min_price": "20"})

    assert set(ids_of(response)) == {priced["20.00"], priced["30.00"]}


async def test_filter_max_price_is_inclusive(client, priced):
    response = await client.get("/products", params={"max_price": "20"})

    assert set(ids_of(response)) == {priced["10.00"], priced["20.00"]}


async def test_filter_price_range(client, priced):
    response = await client.get("/products", params={"min_price": "15", "max_price": "25"})

    assert ids_of(response) == [priced["20.00"]]


async def test_filter_price_range_equal_bounds(client, priced):
    response = await client.get("/products", params={"min_price": "20", "max_price": "20"})

    assert ids_of(response) == [priced["20.00"]]


async def test_filter_price_range_nothing_found(client, priced):
    data = (await client.get("/products", params={"min_price": "100"})).json()

    assert data["items"] == []
    assert data["total"] == 0


async def test_filter_min_greater_than_max(client, priced):
    response = await client.get("/products", params={"min_price": "30", "max_price": "10"})

    assert response.status_code == 422


@pytest.mark.parametrize("params", [
    {"min_price": "-1"},
    {"max_price": "-0.01"},
    {"min_price": "abc"},
], ids=["min-negative", "max-negative", "min-not-number"])
async def test_filter_invalid_price(client, params):
    assert (await client.get("/products", params=params)).status_code == 422
# endregion


# region --- Фильтр по бренду -------------------------------------------------------
async def test_filter_by_brand(client, make_brand, make_product):
    apple = await make_brand(slug="apple")
    asus = await make_brand(slug="asus")
    match = await make_product(brand=apple)
    await make_product(brand=asus)
    await make_product()  # без бренда

    response = await client.get("/products", params={"brand": "apple"})

    assert ids_of(response) == [match.id]


async def test_filter_by_several_brands(client, make_brand, make_product):
    """Несколько брендов объединяются по «или»: ?brand=apple&brand=asus."""
    apple = await make_brand(slug="apple")
    asus = await make_brand(slug="asus")
    dell = await make_brand(slug="dell")
    a = await make_product(brand=apple)
    b = await make_product(brand=asus)
    await make_product(brand=dell)

    response = await client.get("/products", params={"brand": ["apple", "asus"]})

    assert set(ids_of(response)) == {a.id, b.id}


async def test_filter_by_unknown_brand(client, make_product, make_brand):
    await make_product(brand=await make_brand(slug="apple"))

    response = await client.get("/products", params={"brand": "no-such"})

    assert response.status_code == 200
    assert response.json()["items"] == []


async def test_filter_by_hidden_brand_returns_nothing(client, make_brand, make_product):
    """Даже если явно запросить slug скрытого бренда, его товары не показываются."""
    hidden = await make_brand(slug="hidden", is_active=False)
    await make_product(brand=hidden)

    data = (await client.get("/products", params={"brand": "hidden"})).json()

    assert data["items"] == []


async def test_brand_filter_does_not_duplicate_products(client, make_brand, make_product):
    """JOIN по бренду не размножает строки: total и items совпадают."""
    apple = await make_brand(slug="apple")
    await make_product(brand=apple)
    await make_product(brand=apple)

    data = (await client.get("/products", params={"brand": ["apple", "apple"]})).json()

    assert data["total"] == 2
    assert len(data["items"]) == 2
# endregion


# region --- Фильтр «со скидкой» ----------------------------------------------------
async def test_has_discount_filter(client, make_product):
    discounted = await make_product(price=Decimal("80.00"), old_price=Decimal("100.00"))
    await make_product(price=Decimal("80.00"), old_price=None)

    response = await client.get("/products", params={"has_discount": "true"})

    assert ids_of(response) == [discounted.id]


@pytest.mark.parametrize("old_price", ["80.00", "50.00"], ids=["equal", "lower"])
async def test_has_discount_ignores_invalid_old_price(client, make_product, old_price):
    """old_price не выше текущей цены - это не скидка (защита от некорректных данных)."""
    await make_product(price=Decimal("80.00"), old_price=Decimal(old_price))

    data = (await client.get("/products", params={"has_discount": "true"})).json()

    assert data["items"] == []


async def test_has_discount_false_shows_all(client, make_product):
    await make_product(price=Decimal("80.00"), old_price=Decimal("100.00"))
    await make_product()

    data = (await client.get("/products", params={"has_discount": "false"})).json()

    assert data["total"] == 2


async def test_has_discount_invalid_value(client):
    assert (await client.get("/products", params={"has_discount": "maybe"})).status_code == 422
# endregion


# region --- Сортировка -------------------------------------------------------------
async def test_sort_price_asc(client, make_product):
    expensive = await make_product(price=Decimal("30.00"))
    cheap = await make_product(price=Decimal("10.00"))
    middle = await make_product(price=Decimal("20.00"))

    response = await client.get("/products", params={"sort": "price_asc"})

    assert ids_of(response) == [cheap.id, middle.id, expensive.id]


async def test_sort_price_desc(client, make_product):
    expensive = await make_product(price=Decimal("30.00"))
    cheap = await make_product(price=Decimal("10.00"))
    middle = await make_product(price=Decimal("20.00"))

    response = await client.get("/products", params={"sort": "price_desc"})

    assert ids_of(response) == [expensive.id, middle.id, cheap.id]


async def test_sort_newest_is_default(client, make_product):
    first = await make_product()
    second = await make_product()
    third = await make_product()

    default = await client.get("/products")
    explicit = await client.get("/products", params={"sort": "newest"})

    assert ids_of(default) == [third.id, second.id, first.id]
    assert ids_of(explicit) == ids_of(default)


@pytest.mark.parametrize("sort, reverse", [("price_asc", False), ("price_desc", True), ("newest", True)])
async def test_sort_is_stable_for_equal_prices(client, make_product, sort, reverse):
    """При одинаковой цене порядок задаёт id, поэтому страницы не теряют и не дублируют товары."""
    created = [(await make_product(price=Decimal("50.00"))).id for _ in range(5)]

    seen = []
    for page in (1, 2, 3):
        seen += ids_of(await client.get("/products", params={"sort": sort, "page": page, "page_size": 2}))

    assert seen == sorted(created, reverse=reverse)


async def test_sort_invalid_value(client):
    assert (await client.get("/products", params={"sort": "random"})).status_code == 422


async def test_sort_with_filters(client, make_category, make_product):
    phones = await make_category(slug="phones")
    expensive = await make_product(category=phones, price=Decimal("30.00"))
    cheap = await make_product(category=phones, price=Decimal("10.00"))
    await make_product(price=Decimal("20.00"))  # другая категория

    response = await client.get("/products", params={"category": "phones", "sort": "price_asc"})

    assert ids_of(response) == [cheap.id, expensive.id]
# endregion


# region --- Фильтр по характеристикам (option) --------------------------------------
# Локальные фабрики. Если в моделях есть обязательные поля (slug и т.п.) - добавь их сюда.

@pytest_asyncio.fixture(scope="function")
async def make_attribute(db_session, make_category):
    counter = itertools.count(1)

    async def _make(category=None, **fields) -> Attribute:
        n = next(counter)
        if category is None:
            category = await make_category()
        attribute = Attribute(**{
            "name": f"Характеристика {n}", "slug": f"attribute-{n}", "category_id": category.id, **fields,
        })
        db_session.add(attribute)
        await db_session.commit()
        await db_session.refresh(attribute)
        return attribute

    return _make


@pytest_asyncio.fixture(scope="function")
async def make_option(db_session):
    counter = itertools.count(1)

    async def _make(attribute: Attribute, **fields) -> AttributeOption:
        n = next(counter)
        option = AttributeOption(**{"value": f"Вариант {n}", "attribute_id": attribute.id, **fields})
        db_session.add(option)
        await db_session.commit()
        await db_session.refresh(option)
        return option

    return _make


@pytest_asyncio.fixture(scope="function")
async def link_options(db_session):
    """link_options(product, *options) - привязывает варианты характеристик к товару.
    По одному варианту на атрибут: так требует первичный ключ product_options."""

    async def _link(product, *options):
        db_session.add_all(
            ProductOption(product_id=product.id, attribute_id=o.attribute_id, option_id=o.id)
            for o in options
        )
        await db_session.commit()

    return _link


@pytest_asyncio.fixture(scope="function")
async def laptops(make_category, make_attribute, make_option, make_product, link_options):
    """
    Категория laptops, два атрибута (цвет и размер) и три товара:
      p_red_m  : красный, M
      p_blue_l : синий, L
      p_red_l  : красный, L
    """
    category = await make_category(slug="laptops")
    color = await make_attribute(category)
    size = await make_attribute(category)
    red, blue = await make_option(color), await make_option(color)
    m, l = await make_option(size), await make_option(size)

    p_red_m = await make_product(category=category)
    p_blue_l = await make_product(category=category)
    p_red_l = await make_product(category=category)
    await link_options(p_red_m, red, m)
    await link_options(p_blue_l, blue, l)
    await link_options(p_red_l, red, l)

    return {
        "category": category, "red": red, "blue": blue, "m": m, "l": l,
        "p_red_m": p_red_m, "p_blue_l": p_blue_l, "p_red_l": p_red_l,
    }


async def test_filter_by_single_option(client, laptops):
    response = await client.get("/products", params={"option": laptops["red"].id})

    assert set(ids_of(response)) == {laptops["p_red_m"].id, laptops["p_red_l"].id}


async def test_filter_options_same_attribute_is_or(client, laptops):
    """Красный ИЛИ синий (оба варианта одной характеристики): подходят все три товара."""
    response = await client.get("/products", params={"option": [laptops["red"].id, laptops["blue"].id]})

    assert set(ids_of(response)) == {laptops["p_red_m"].id, laptops["p_blue_l"].id, laptops["p_red_l"].id}


async def test_filter_options_different_attributes_is_and(client, laptops):
    """Красный И размер L: подходит только p_red_l."""
    response = await client.get("/products", params={"option": [laptops["red"].id, laptops["l"].id]})

    assert ids_of(response) == [laptops["p_red_l"].id]


async def test_filter_options_or_and_combined(client, laptops):
    """(красный ИЛИ синий) И L: p_blue_l и p_red_l."""
    response = await client.get("/products", params={
        "option": [laptops["red"].id, laptops["blue"].id, laptops["l"].id],
    })

    assert set(ids_of(response)) == {laptops["p_blue_l"].id, laptops["p_red_l"].id}


async def test_filter_options_does_not_duplicate_products(client, laptops):
    data = (await client.get("/products", params={"option": [laptops["red"].id, laptops["blue"].id]})).json()

    assert data["total"] == len(data["items"]) == 3


async def test_filter_options_repeated_id(client, laptops):
    response = await client.get("/products", params={"option": [laptops["red"].id, laptops["red"].id]})

    assert response.status_code == 200
    assert set(ids_of(response)) == {laptops["p_red_m"].id, laptops["p_red_l"].id}


async def test_filter_options_with_category(client, laptops):
    response = await client.get("/products", params={"category": "laptops", "option": laptops["m"].id})

    assert ids_of(response) == [laptops["p_red_m"].id]


async def test_filter_unknown_option(client, laptops):
    response = await client.get("/products", params={"option": 999999})

    assert response.status_code == 422


async def test_filter_option_of_another_category(client, laptops, make_category, make_attribute, make_option):
    """С выбранной категорией чужой вариант - ошибка, а не молчаливое игнорирование."""
    foreign = await make_option(await make_attribute(await make_category(slug="phones")))

    response = await client.get("/products", params={"category": "laptops", "option": foreign.id})

    assert response.status_code == 422


async def test_filter_option_hides_inactive_products(client, laptops, db_session):
    laptops["p_red_m"].is_active = False
    db_session.add(laptops["p_red_m"])
    await db_session.commit()

    response = await client.get("/products", params={"option": laptops["red"].id})

    assert ids_of(response) == [laptops["p_red_l"].id]


async def test_filter_option_invalid_value(client):
    assert (await client.get("/products", params={"option": "abc"})).status_code == 422
# endregion


# region --- /products/price-range --------------------------------------------------
async def test_price_range(client, make_product):
    await make_product(price=Decimal("10.50"))
    await make_product(price=Decimal("99.90"))
    await make_product(price=Decimal("40.00"))

    response = await client.get("/products/price-range")

    assert response.status_code == 200
    data = response.json()
    assert Decimal(data["price_min"]) == Decimal("10.50")
    assert Decimal(data["price_max"]) == Decimal("99.90")


async def test_price_range_empty_catalog(client):
    response = await client.get("/products/price-range")

    assert response.status_code == 200
    assert response.json() == {"price_min": None, "price_max": None}


async def test_price_range_by_category(client, make_category, make_product):
    phones = await make_category(slug="phones")
    await make_product(category=phones, price=Decimal("10.00"))
    await make_product(category=phones, price=Decimal("20.00"))
    await make_product(price=Decimal("999.00"))  # другая категория

    data = (await client.get("/products/price-range", params={"category": "phones"})).json()

    assert Decimal(data["price_min"]) == Decimal("10.00")
    assert Decimal(data["price_max"]) == Decimal("20.00")


async def test_price_range_ignores_hidden(client, make_category, make_brand, make_product):
    """Скрытые товары, категории и бренды не влияют на границы слайдера."""
    await make_product(price=Decimal("50.00"))
    await make_product(price=Decimal("1.00"), is_active=False)
    await make_product(price=Decimal("2.00"), category=await make_category(is_active=False))
    await make_product(price=Decimal("3.00"), brand=await make_brand(is_active=False))
    await make_product(price=Decimal("9999.00"), is_active=False)

    data = (await client.get("/products/price-range")).json()

    assert Decimal(data["price_min"]) == Decimal("50.00")
    assert Decimal(data["price_max"]) == Decimal("50.00")


async def test_price_range_is_not_treated_as_product_id(client):
    """Маршрут /price-range не должен перехватываться /{product_id} (тогда был бы 422)."""
    assert (await client.get("/products/price-range")).status_code == 200
# endregion


# region --- /products/{id}/attributes ----------------------------------------------
async def test_product_attributes_ok(client, make_product):
    product = await make_product()

    response = await client.get(f"/products/{product.id}/attributes")

    assert response.status_code == 200
    assert isinstance(response.json(), list)


async def test_product_attributes_not_found(client):
    assert (await client.get("/products/999999/attributes")).status_code == 404


async def test_product_attributes_hidden_product(client, make_product):
    product = await make_product(is_active=False)

    assert (await client.get(f"/products/{product.id}/attributes")).status_code == 404


async def test_product_attributes_hidden_category(client, make_category, make_product):
    product = await make_product(category=await make_category(is_active=False))

    assert (await client.get(f"/products/{product.id}/attributes")).status_code == 404


async def test_product_attributes_hidden_brand(client, make_brand, make_product):
    product = await make_product(brand=await make_brand(is_active=False))

    assert (await client.get(f"/products/{product.id}/attributes")).status_code == 404
# endregion
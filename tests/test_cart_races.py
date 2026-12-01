import asyncio

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.models import Cart, CartItem

def item_payload(product, quantity: int = 1) -> dict:
    return {"product_id": product.id, "quantity": quantity}


async def add(client, product, quantity: int = 1):
    return await client.post("/cart/items", json=item_payload(product, quantity))


async def get_cart(client) -> dict:
    return (await client.get("/cart")).json()


async def add_and_get_item_id(client, product, quantity: int = 1) -> int:
    response = await add(client, product, quantity)
    assert response.status_code == 200, response.text
    return response.json()["items"][0]["id"]


def codes(responses) -> list[int]:
    return sorted(r.status_code for r in responses)


# region --- Добавление -------------------------------------------------------------
async def test_double_click_add_does_not_duplicate_item(user_client, make_product, isolated_sessions):
    """Двойной клик «В корзину»: одна позиция, а не две; количество суммируется без потерь."""
    product = await make_product(stock_quantity=10)

    first, second = await asyncio.gather(add(user_client, product), add(user_client, product))

    assert codes([first, second]) == [200, 200]
    cart = await get_cart(user_client)
    assert len(cart["items"]) == 1
    assert cart["items"][0]["quantity"] == 2     # ни один из запросов не потерялся
    assert cart["total_quantity"] == 2


async def test_parallel_adds_respect_stock(user_client, make_product, isolated_sessions):
    """Остатка хватает только на один из двух запросов: проходит ровно один, корзина не превышает остаток."""
    product = await make_product(stock_quantity=5)

    first, second = await asyncio.gather(add(user_client, product, 3), add(user_client, product, 3))

    assert codes([first, second]) == [200, 409]
    cart = await get_cart(user_client)
    assert cart["items"][0]["quantity"] == 3


async def test_many_parallel_adds_never_exceed_stock(user_client, make_product, isolated_sessions):
    """Пять одновременных запросов по 1 шт. при остатке 3: проходят ровно три."""
    product = await make_product(stock_quantity=3)

    responses = await asyncio.gather(*(add(user_client, product) for _ in range(5)))

    assert [r.status_code for r in responses].count(200) == 3
    assert [r.status_code for r in responses].count(409) == 2
    cart = await get_cart(user_client)
    assert len(cart["items"]) == 1
    assert cart["items"][0]["quantity"] == 3


async def test_parallel_adds_of_different_products(user_client, make_product, isolated_sessions):
    """Разные товары одновременно: обе позиции на месте, ничего не затёрто."""
    mouse = await make_product(stock_quantity=5)
    keyboard = await make_product(stock_quantity=5)

    first, second = await asyncio.gather(add(user_client, mouse, 2), add(user_client, keyboard, 3))

    assert codes([first, second]) == [200, 200]
    cart = await get_cart(user_client)
    quantities = {i["product"]["id"]: i["quantity"] for i in cart["items"]}
    assert quantities == {mouse.id: 2, keyboard.id: 3}


async def test_parallel_adds_from_different_users_do_not_interfere(
        user_client, other_user_client, make_product, isolated_sessions):
    """Корзины раздельные: остаток не резервируется, у каждого своя позиция."""
    product = await make_product(stock_quantity=5)

    first, second = await asyncio.gather(add(user_client, product, 3), add(other_user_client, product, 3))

    assert codes([first, second]) == [200, 200]
    assert (await get_cart(user_client))["items"][0]["quantity"] == 3
    assert (await get_cart(other_user_client))["items"][0]["quantity"] == 3
# endregion


# region --- Изменение и удаление ---------------------------------------------------
async def test_parallel_updates_respect_stock(user_client, make_product, isolated_sessions):
    """Одно изменение укладывается в остаток, другое нет: проходит только первое."""
    product = await make_product(stock_quantity=5)
    item_id = await add_and_get_item_id(user_client, product)

    first, second = await asyncio.gather(
        user_client.patch(f"/cart/items/{item_id}", json={"quantity": 4}),
        user_client.patch(f"/cart/items/{item_id}", json={"quantity": 9}),
    )

    assert codes([first, second]) == [200, 409]
    assert (await get_cart(user_client))["items"][0]["quantity"] == 4


async def test_parallel_updates_end_in_one_of_the_values(user_client, make_product, isolated_sessions):
    """Два допустимых изменения подряд: итог равен одному из значений, а не их смеси."""
    product = await make_product(stock_quantity=10)
    item_id = await add_and_get_item_id(user_client, product)

    first, second = await asyncio.gather(
        user_client.patch(f"/cart/items/{item_id}", json={"quantity": 3}),
        user_client.patch(f"/cart/items/{item_id}", json={"quantity": 7}),
    )

    assert codes([first, second]) == [200, 200]
    assert (await get_cart(user_client))["items"][0]["quantity"] in (3, 7)


async def test_double_delete(user_client, make_product, isolated_sessions):
    """Двойной клик по «Удалить»: один запрос удаляет, второй получает 404, а не 500."""
    product = await make_product()
    item_id = await add_and_get_item_id(user_client, product)

    first, second = await asyncio.gather(
        user_client.delete(f"/cart/items/{item_id}"),
        user_client.delete(f"/cart/items/{item_id}"),
    )

    assert codes([first, second]) == [200, 404]
    assert (await get_cart(user_client))["items"] == []


async def test_update_and_delete_race(user_client, make_product, isolated_sessions):
    """Изменение и удаление одной позиции: при любом порядке корзина в итоге пуста, 5xx нет."""
    product = await make_product(stock_quantity=10)
    item_id = await add_and_get_item_id(user_client, product)

    patch, delete = await asyncio.gather(
        user_client.patch(f"/cart/items/{item_id}", json={"quantity": 3}),
        user_client.delete(f"/cart/items/{item_id}"),
    )

    assert patch.status_code in (200, 404)
    assert delete.status_code == 200
    assert (await get_cart(user_client))["items"] == []
# endregion


# region --- Защита на уровне БД ----------------------------------------------------
async def test_db_forbids_duplicate_cart_item(user_client, db_session, make_product):
    """Страховка под приложением: даже при ошибке в коде БД не пустит вторую строку (cart_id, product_id)."""
    product = await make_product()
    cart_id = await db_session.scalar(select(Cart.id))
    db_session.add(CartItem(cart_id=cart_id, product_id=product.id, quantity=1))
    await db_session.commit()

    db_session.add(CartItem(cart_id=cart_id, product_id=product.id, quantity=1))
    with pytest.raises(IntegrityError):
        await db_session.commit()
    await db_session.rollback()
# endregion
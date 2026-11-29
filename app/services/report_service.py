from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.i18n import DEFAULT, translate
from app.models import Brand, Category, Order, Product, User
from app.models.balance_transaction import BalanceTransaction, TransactionType
from app.models.order import OrderStatus
from app.services.excel_service import DATETIME, MONEY, Column, Sheet, build_xlsx, to_local

# Ключ перевода для каждого типа транзакции: report.tx.<ключ>
TX_KEYS = {
    TransactionType.TOPUP: "topup",
    TransactionType.PAYMENT: "payment",
    TransactionType.REFUND: "refund",
}


def _translator(lang: str):
    """t("col_sku") даёт текст report.col_sku на языке отчёта."""
    return lambda key, **params: translate(f"report.{key}", lang, **params)


def _status_text(status, lang: str) -> str:
    # Статусы заказов те же, что в интерфейсе
    value = getattr(status, "value", str(status))
    key = f"status.{value}"
    text = translate(key, lang)
    return value if text == key else text   # неизвестный статус показываем как есть


def _tx_text(tx_type, lang: str) -> str:
    key = TX_KEYS.get(tx_type)
    if key is None:
        return getattr(tx_type, "value", str(tx_type))
    return translate(f"report.tx.{key}", lang)


async def stock_report(db: AsyncSession, lang: str = DEFAULT) -> bytes:
    """Создание таблицы с данными о товарах на складе."""
    t = _translator(lang)
    result = await db.execute(
        select(Product.sku, Product.name, Brand.name, Category.name,
               Product.price, Product.stock_quantity, Product.is_active)
        .outerjoin(Brand, Product.brand_id == Brand.id)
        .outerjoin(Category, Product.category_id == Category.id)
        .order_by(Product.name)
    )
    rows = [(sku, name, brand, cat, price, qty, price * qty, t("yes") if active else t("no"))
            for sku, name, brand, cat, price, qty, active in result.all()]
    return await build_xlsx([Sheet(t("sheet_stock"), [
        Column(t("col_sku")), Column(t("col_name")), Column(t("col_brand")), Column(t("col_category")),
        Column(t("col_price"), MONEY), Column(t("col_stock"), "0", highlight_lt=5),
        Column(t("col_stock_value"), MONEY, total=True), Column(t("col_active")),
    ], rows)])


async def users_report(db: AsyncSession, lang: str = DEFAULT) -> bytes:
    """Создание таблицы с информацией о пользователях и их суммах покупок."""
    t = _translator(lang)
    agg = (select(Order.user_id.label("uid"),
                  func.count().label("cnt"), func.sum(Order.total_amount).label("total"))
           .where(Order.status.in_([OrderStatus.PAID, OrderStatus.COMPLETED]))
           .group_by(Order.user_id).subquery())
    result = await db.execute(
        select(User.id, User.email, User.name, User.created_at, User.balance,
               func.coalesce(agg.c.cnt, 0), func.coalesce(agg.c.total, 0))
        .outerjoin(agg, agg.c.uid == User.id).order_by(User.id)
    )
    rows = [(i, email, name, to_local(created), balance, cnt, total)
            for i, email, name, created, balance, cnt, total in result.all()]
    return await build_xlsx([Sheet(t("sheet_users"), [
        Column(t("col_id")), Column(t("col_email")), Column(t("col_user_name")),
        Column(t("col_registered"), DATETIME),
        Column(t("col_balance"), MONEY, total=True), Column(t("col_paid_orders"), "0", total=True),
        Column(t("col_total_spent"), MONEY, total=True),
    ], rows)])


async def user_report(db: AsyncSession, user_id: int, lang: str = DEFAULT) -> tuple[bytes, str] | None:
    """Создание таблицы с данным конкретного пользователя о его заказах и транзакциях"""
    t = _translator(lang)
    user = await db.get(User, user_id)
    if user is None:
        return None
    orders = (await db.execute(
        select(Order.id, Order.created_at, Order.status, Order.total_amount,
               Order.shipping_address, Order.contact_phone)
        .where(Order.user_id == user_id).order_by(Order.id.desc()))).all()
    txs = (await db.execute(
        select(BalanceTransaction.created_at, BalanceTransaction.type,
               BalanceTransaction.amount, BalanceTransaction.order_id)
        .where(BalanceTransaction.user_id == user_id)
        .order_by(BalanceTransaction.created_at.desc()))).all()

    order_rows = [(i, to_local(c), _status_text(s, lang), t, a, p)
                  for i, c, s, t, a, p in orders]
    tx_rows = [(to_local(c), _tx_text(tx_type, lang), amt, oid) for c, tx_type, amt, oid in txs]

    data = await build_xlsx([
        Sheet(t("sheet_orders"), [Column(t("col_order_no")), Column(t("col_date"), DATETIME),
                         Column(t("col_status")), Column(t("col_amount"), MONEY),
                         Column(t("col_address")), Column(t("col_phone"))], order_rows,
              heading=t("orders_heading", name=user.name)),
        Sheet(t("sheet_transactions"), [Column(t("col_date"), DATETIME), Column(t("col_type")),
                         Column(t("col_amount"), MONEY), Column(t("col_order_ref"))], tx_rows,
              heading=t("tx_heading", name=user.name)),

    ])
    return data, f"user_{user_id}.xlsx"
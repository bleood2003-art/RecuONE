import json
from aiogram import Bot, F, Router
from aiogram.filters import Command
from aiogram.types import (
    LabeledPrice,
    Message,
    PreCheckoutQuery,
    RefundedPayment,
)
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from bot.models import LedgerEntry, LedgerType, User

stars_router = Router(name="stars_payments")


async def create_stars_deposit_invoice(
    bot: Bot,
    chat_id: int,
    stars_amount: int,
) -> str:
    if stars_amount < 1 or stars_amount > 10000:
        raise ValueError("Сумма пополнения Stars должна быть от 1 до 10000")

    payload = json.dumps({
        "kind": "game_balance_topup",
        "tg_id": chat_id,
        "stars": stars_amount,
    })

    link = await bot.create_invoice_link(
        title="Пополнение игрового баланса",
        description=f"Зачисление {stars_amount} кредитов на баланс в мини-приложении.",
        payload=payload,
        currency="XTR",
        prices=[LabeledPrice(label=f"Баланс +{stars_amount}", amount=stars_amount)],
        provider_token="",
    )
    return link


@stars_router.message(Command("topup"))
async def cmd_topup_stars(message: Message, bot: Bot) -> None:
    if not message.from_user:
        return
    parts = (message.text or "").split()
    amount = int(parts[1]) if len(parts) > 1 and parts[1].isdigit() else 50
    if amount <= 0:
        await message.answer("Укажите положительное число Stars, например: `/topup 100`", parse_mode="Markdown")
        return

    payload = json.dumps({
        "kind": "game_balance_topup",
        "tg_id": message.from_user.id,
        "stars": amount,
    })

    await bot.send_invoice(
        chat_id=message.chat.id,
        title="Пополнение игрового баланса",
        description=f"Пополнение баланса на {amount} единиц для игр и заданий.",
        payload=payload,
        currency="XTR",
        prices=[LabeledPrice(label=f"+{amount} на баланс", amount=amount)],
        provider_token="",
    )


@stars_router.pre_checkout_query()
async def on_pre_checkout(pre_checkout_query: PreCheckoutQuery, db: AsyncSession) -> None:
    try:
        data = json.loads(pre_checkout_query.invoice_payload)
        stars = int(data.get("stars", 0))
        if data.get("kind") != "game_balance_topup" or stars <= 0:
            await pre_checkout_query.answer(ok=False, error_message="Некорректные параметры пополнения.")
            return

        result = await db.execute(select(User).where(User.tg_id == pre_checkout_query.from_user.id))
        user = result.scalar_one_or_none()
        if user is None:
            user = User(tg_id=pre_checkout_query.from_user.id, username=pre_checkout_query.from_user.username)
            db.add(user)
            await db.commit()

        await pre_checkout_query.answer(ok=True)
    except Exception:
        await pre_checkout_query.answer(ok=False, error_message="Ошибка проверки платежа. Попробуйте снова.")


@stars_router.message(F.successful_payment)
async def on_successful_payment(message: Message, db: AsyncSession) -> None:
    payment = message.successful_payment
    if not payment or not message.from_user:
        return

    charge_id = payment.telegram_payment_charge_id
    stars_paid = float(payment.total_amount)

    existing = await db.execute(
        select(LedgerEntry).where(LedgerEntry.external_id == f"stars_in:{charge_id}")
    )
    if existing.scalar_one_or_none() is not None:
        return

    result = await db.execute(select(User).where(User.tg_id == message.from_user.id))
    user = result.scalar_one_or_none()
    if user is None:
        user = User(tg_id=message.from_user.id, username=message.from_user.username, balance=0.0)
        db.add(user)
        await db.flush()

    user.balance = round(user.balance + stars_paid, 4)
    entry = LedgerEntry(
        user_id=user.id,
        entry_type=LedgerType.STARS_DEPOSIT.value,
        amount=stars_paid,
        external_id=f"stars_in:{charge_id}",
        tg_payment_charge_id=charge_id,
        meta_json=payment.invoice_payload,
    )
    db.add(entry)

    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        return

    await message.answer(
        f"Баланс пополнен на <b>{stars_paid:g}</b> кредитов (XTR).\n"
        f"Текущий игровой баланс: <b>{user.balance:g}</b>.",
        parse_mode="HTML",
    )


async def refund_stars_deposit(
    bot: Bot,
    db: AsyncSession,
    tg_id: int,
    tg_payment_charge_id: str,
) -> bool:
    refund_ext_id = f"stars_refund:{tg_payment_charge_id}"
    already_refunded = await db.execute(
        select(LedgerEntry).where(LedgerEntry.external_id == refund_ext_id)
    )
    if already_refunded.scalar_one_or_none() is not None:
        return False

    deposit_res = await db.execute(
        select(LedgerEntry).where(LedgerEntry.tg_payment_charge_id == tg_payment_charge_id)
    )
    deposit_entry = deposit_res.scalar_one_or_none()
    if deposit_entry is None or deposit_entry.refunded:
        return False

    user_res = await db.execute(select(User).where(User.tg_id == tg_id))
    user = user_res.scalar_one_or_none()
    if user is None or user.balance < deposit_entry.amount:
        return False

    ok = await bot.refund_star_payment(
        user_id=tg_id,
        telegram_payment_charge_id=tg_payment_charge_id,
    )
    if not ok:
        return False

    user.balance = round(user.balance - deposit_entry.amount, 4)
    deposit_entry.refunded = True
    db.add(
        LedgerEntry(
            user_id=user.id,
            entry_type=LedgerType.STARS_REFUND.value,
            amount=-deposit_entry.amount,
            external_id=refund_ext_id,
            tg_payment_charge_id=tg_payment_charge_id,
            meta_json=json.dumps({"reason": "game_or_order_cancelled"}),
        )
    )
    await db.commit()
    return True


@stars_router.message(F.refunded_payment)
async def on_refunded_payment_service_msg(message: Message, db: AsyncSession) -> None:
    refunded: RefundedPayment | None = message.refunded_payment
    if not refunded:
        return
    res = await db.execute(
        select(LedgerEntry).where(LedgerEntry.tg_payment_charge_id == refunded.telegram_payment_charge_id)
    )
    entry = res.scalar_one_or_none()
    if entry and not entry.refunded:
        entry.refunded = True
        await db.commit()
  

import json
from aiogram import Bot
from aiogram.exceptions import TelegramAPIError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from bot.models import GiftInventoryItem, LedgerEntry, LedgerType, User


async def list_available_telegram_gifts(bot: Bot) -> list[dict]:
    gifts_obj = await bot.get_available_gifts()
    result = []
    for g in gifts_obj.gifts:
        result.append({
            "id": g.id,
            "star_count": g.star_count,
            "remaining_count": g.remaining_count,
            "total_count": g.total_count,
            "sticker_file_id": g.sticker.file_id if g.sticker else None,
        })
    return result


async def send_won_gift_to_user(
    bot: Bot,
    db: AsyncSession,
    tg_id: int,
    inventory_item_id: int,
    message_text: str = "Ваш выигрыш из мини-приложения!",
) -> dict:
    async with db.begin():
        user_res = await db.execute(select(User).where(User.tg_id == tg_id).with_for_update())
        user = user_res.scalar_one_or_none()
        if user is None:
            raise ValueError("Пользователь не найден")

        item_res = await db.execute(
            select(GiftInventoryItem)
            .where(GiftInventoryItem.id == inventory_item_id, GiftInventoryItem.user_id == user.id)
            .with_for_update()
        )
        item = item_res.scalar_one_or_none()
        if item is None or item.status != "available":
            raise ValueError("Подарок недоступен для вывода")

        try:
            sent = await bot.send_gift(
                gift_id=item.tg_gift_id,
                user_id=tg_id,
                text=message_text[:128],
            )
        except TelegramAPIError as exc:
            item.tg_send_error = str(exc)
            raise RuntimeError(f"Не удалось отправить подарок через Telegram Bot API: {exc}") from exc

        item.status = "withdrawn"
        item.tg_send_error = None

        db.add(
            LedgerEntry(
                user_id=user.id,
                entry_type=LedgerType.GIFT_WITHDRAW.value,
                amount=0.0,
                external_id=f"gift_withdraw:{item.id}",
                meta_json=json.dumps({
                    "inventory_item_id": item.id,
                    "tg_gift_id": item.tg_gift_id,
                    "sent": bool(sent),
                }),
            )
        )

    return {
        "inventory_item_id": item.id,
        "tg_gift_id": item.tg_gift_id,
        "status": "withdrawn",
                      }
  

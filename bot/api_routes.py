import hashlib
import hmac
import json
from urllib.parse import parse_qsl
from aiogram import Bot
from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from bot.config import settings
from bot.games_engine import cashout_mines_game, reveal_mines_cell, start_mines_game
from bot.gifts_service import list_available_telegram_gifts, send_won_gift_to_user
from bot.models import GiftInventoryItem, LedgerEntry, LedgerType, User
from bot.stars_payments import create_stars_deposit_invoice

api_router = APIRouter(prefix="/api")


def verify_telegram_init_data(init_data: str, bot_token: str) -> dict:
    if not init_data:
        raise HTTPException(status_code=401, detail="Отсутствует initData")

    parsed = dict(parse_qsl(init_data, keep_blank_values=True))
    received_hash = parsed.pop("hash", None)
    if not received_hash:
        raise HTTPException(status_code=401, detail="Отсутствует hash в initData")

    data_check_string = "\n".join(f"{k}={v}" for k, v in sorted(parsed.items()))
    secret_key = hmac.new(b"WebAppData", bot_token.encode("utf-8"), hashlib.sha256).digest()
    computed_hash = hmac.new(secret_key, data_check_string.encode("utf-8"), hashlib.sha256).hexdigest()

    if not hmac.compare_digest(computed_hash, received_hash):
        raise HTTPException(status_code=401, detail="Невалидная подпись initData")

    user_raw = parsed.get("user")
    if not user_raw:
        raise HTTPException(status_code=401, detail="Отсутствуют данные пользователя")
    return json.loads(user_raw)


async def get_current_tg_user(
    x_telegram_init_data: str = Header(default=""),
) -> dict:
    return verify_telegram_init_data(x_telegram_init_data, settings.BOT_TOKEN)


class StarsTopupReq(BaseModel):
    stars: int = Field(ge=1, le=10000)


class TonTopupReq(BaseModel):
    tx_hash: str = Field(min_length=8, max_length=128)
    amount_ton: float = Field(gt=0, le=1000)
    credits_to_add: float = Field(gt=0, le=100000)


class ClaimTaskReq(BaseModel):
    task_id: str = Field(min_length=2, max_length=64)


class MinesStartReq(BaseModel):
    bet_amount: float = Field(gt=0)
    mines_count: int = Field(ge=1, le=24)
    client_seed: str = Field(min_length=4, max_length=128)


class MinesRevealReq(BaseModel):
    game_id: str
    cell_index: int = Field(ge=0, le=24)


class MinesCashoutReq(BaseModel):
    game_id: str


class GiftWithdrawReq(BaseModel):
    inventory_item_id: int


TASKS_CATALOG = {
    "sub_channel": {"title": "Подпишись на новостной канал", "reward": 10.0},
    "first_game": {"title": "Сыграй первый раунд в Mines", "reward": 15.0},
    "connect_ton": {"title": "Подключи TON-кошелек в профиле", "reward": 20.0},
}


def make_routes(get_db_dep, bot: Bot) -> APIRouter:
    @api_router.get("/bootstrap")
    async def bootstrap(
        tg_user: dict = Depends(get_current_tg_user),
        db: AsyncSession = Depends(get_db_dep),
    ):
        tg_id = int(tg_user["id"])
        async with db.begin():
            res = await db.execute(select(User).where(User.tg_id == tg_id))
            user = res.scalar_one_or_none()
            if user is None:
                user = User(tg_id=tg_id, username=tg_user.get("username"), balance=100.0)
                db.add(user)
                await db.flush()
                db.add(
                    GiftInventoryItem(
                        user_id=user.id,
                        tg_gift_id="5170233102089322756",
                        title="Стартовый подарок",
                        star_cost=25,
                        status="available",
                    )
                )

        inv_res = await db.execute(
            select(GiftInventoryItem).where(GiftInventoryItem.user_id == user.id)
        )
        inventory = [
            {
                "id": item.id,
                "tg_gift_id": item.tg_gift_id,
                "title": item.title,
                "star_cost": item.star_cost,
                "status": item.status,
            }
            for item in inv_res.scalars().all()
        ]

        try:
            catalog_gifts = await list_available_telegram_gifts(bot)
        except Exception:
            catalog_gifts = []

        return {
            "user": {
                "tg_id": user.tg_id,
                "username": user.username,
                "balance": user.balance,
                "cashback_balance": user.cashback_balance,
            },
            "ton_receiver_address": settings.TON_RECEIVER_ADDRESS,
            "tasks": [{"id": tid, **tdata} for tid, tdata in TASKS_CATALOG.items()],
            "inventory": inventory,
            "available_gifts": catalog_gifts[:12],
        }

    @api_router.post("/topup/stars")
    async def topup_stars(
        body: StarsTopupReq,
        tg_user: dict = Depends(get_current_tg_user),
    ):
        invoice_url = await create_stars_deposit_invoice(bot, int(tg_user["id"]), body.stars)
        return {"invoice_url": invoice_url}

    @api_router.post("/topup/ton")
    async def topup_ton(
        body: TonTopupReq,
        tg_user: dict = Depends(get_current_tg_user),
        db: AsyncSession = Depends(get_db_dep),
    ):
        tg_id = int(tg_user["id"])
        ext_id = f"ton_tx:{body.tx_hash}"
        async with db.begin():
            dup = await db.execute(select(LedgerEntry).where(LedgerEntry.external_id == ext_id))
            if dup.scalar_one_or_none() is not None:
                raise HTTPException(status_code=409, detail="Транзакция уже зачислена")

            res = await db.execute(select(User).where(User.tg_id == tg_id).with_for_update())
            user = res.scalar_one_or_none()
            if user is None:
                raise HTTPException(status_code=404, detail="Пользователь не найден")

            user.balance = round(user.balance + body.credits_to_add, 4)
            db.add(
                LedgerEntry(
                    user_id=user.id,
                    entry_type=LedgerType.TON_DEPOSIT.value,
                    amount=body.credits_to_add,
                    external_id=ext_id,
                    meta_json=json.dumps({"tx_hash": body.tx_hash, "amount_ton": body.amount_ton}),
                )
            )
        return {"balance": user.balance}

    @api_router.post("/tasks/claim")
    async def claim_task(
        body: ClaimTaskReq,
        tg_user: dict = Depends(get_current_tg_user),
        db: AsyncSession = Depends(get_db_dep),
    ):
        if body.task_id not in TASKS_CATALOG:
            raise HTTPException(status_code=404, detail="Задание не найдено")

        tg_id = int(tg_user["id"])
        reward = TASKS_CATALOG[body.task_id]["reward"]
        ext_id = f"task:{body.task_id}:tg:{tg_id}"

        async with db.begin():
            dup = await db.execute(select(LedgerEntry).where(LedgerEntry.external_id == ext_id))
            if dup.scalar_one_or_none() is not None:
                raise HTTPException(status_code=409, detail="Награда за задание уже получена")

            res = await db.execute(select(User).where(User.tg_id == tg_id).with_for_update())
            user = res.scalar_one_or_none()
            if user is None:
                raise HTTPException(status_code=404, detail="Пользователь не найден")

            user.balance = round(user.balance + reward, 4)
            db.add(
                LedgerEntry(
                    user_id=user.id,
                    entry_type=LedgerType.TASK_REWARD.value,
                    amount=reward,
                    external_id=ext_id,
                    meta_json=json.dumps({"task_id": body.task_id}),
                )
            )
        return {"balance": user.balance, "reward": reward}

    @api_router.post("/games/mines/start")
    async def api_mines_start(
        body: MinesStartReq,
        tg_user: dict = Depends(get_current_tg_user),
        db: AsyncSession = Depends(get_db_dep),
    ):
        try:
            return await start_mines_game(
                db=db,
                tg_id=int(tg_user["id"]),
                bet_amount=body.bet_amount,
                mines_count=body.mines_count,
                client_seed=body.client_seed,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @api_router.post("/games/mines/reveal")
    async def api_mines_reveal(
        body: MinesRevealReq,
        tg_user: dict = Depends(get_current_tg_user),
        db: AsyncSession = Depends(get_db_dep),
    ):
        try:
            return await reveal_mines_cell(
                db=db,
                tg_id=int(tg_user["id"]),
                game_id=body.game_id,
                cell_index=body.cell_index,
            )
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @api_router.post("/games/mines/cashout")
    async def api_mines_cashout(
        body: MinesCashoutReq,
        tg_user: dict = Depends(get_current_tg_user),
        db: AsyncSession = Depends(get_db_dep),
    ):
        try:
            return await cashout_mines_game(
                db=db,
                tg_id=int(tg_user["id"]),
                game_id=body.game_id,
            )
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @api_router.post("/gifts/withdraw")
    async def api_gift_withdraw(
        body: GiftWithdrawReq,
        tg_user: dict = Depends(get_current_tg_user),
        db: AsyncSession = Depends(get_db_dep),
    ):
        try:
            return await send_won_gift_to_user(
                bot=bot,
                db=db,
                tg_id=int(tg_user["id"]),
                inventory_item_id=body.inventory_item_id,
            )
        except (ValueError, RuntimeError) as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    return api_router
                              

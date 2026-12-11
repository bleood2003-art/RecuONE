import hashlib
import hmac
import json
import secrets
import uuid
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from bot.config import settings
from bot.models import GameSession, LedgerEntry, LedgerType, User

GRID_SIZE = 25


def hash_server_seed(server_seed: str) -> str:
    return hashlib.sha256(f"{server_seed}:{settings.SERVER_PEPPER}".encode("utf-8")).hexdigest()


def generate_mine_positions(
    server_seed: str,
    client_seed: str,
    nonce: int,
    mines_count: int,
) -> list[int]:
    if not (1 <= mines_count < GRID_SIZE):
        raise ValueError("Количество мин должно быть от 1 до 24")

    cells = list(range(GRID_SIZE))
    counter = 0

    for i in range(GRID_SIZE - 1, 0, -1):
        msg = f"{client_seed}:{nonce}:{counter}".encode("utf-8")
        digest = hmac.new(server_seed.encode("utf-8"), msg, hashlib.sha256).digest()
        rand_int = int.from_bytes(digest[:8], "big")
        j = rand_int % (i + 1)
        cells[i], cells[j] = cells[j], cells[i]
        counter += 1

    return sorted(cells[:mines_count])


def calculate_mines_multiplier(mines_count: int, safe_revealed: int, house_edge: float = 0.03) -> float:
    if safe_revealed <= 0:
        return 1.0

    prob = 1.0
    for k in range(safe_revealed):
        remaining_total = GRID_SIZE - k
        remaining_safe = (GRID_SIZE - mines_count) - k
        if remaining_safe <= 0:
            return 0.0
        prob *= remaining_safe / remaining_total

    raw_mult = (1.0 / prob) * (1.0 - house_edge)
    return round(max(1.01, raw_mult), 4)


async def start_mines_game(
    db: AsyncSession,
    tg_id: int,
    bet_amount: float,
    mines_count: int,
    client_seed: str,
) -> dict:
    if bet_amount <= 0:
        raise ValueError("Ставка должна быть больше 0")

    async with db.begin():
        res = await db.execute(select(User).where(User.tg_id == tg_id).with_for_update())
        user = res.scalar_one_or_none()
        if user is None or user.balance < bet_amount:
            raise ValueError("Недостаточно средств на игровом балансе")

        game_id = str(uuid.uuid4())
        nonce = secrets.randbelow(1_000_000_000)
        server_seed = secrets.token_hex(32)
        server_seed_hash = hash_server_seed(server_seed)
        mine_positions = generate_mine_positions(server_seed, client_seed, nonce, mines_count)

        user.balance = round(user.balance - bet_amount, 4)
        db.add(
            LedgerEntry(
                user_id=user.id,
                entry_type=LedgerType.GAME_BET.value,
                amount=-bet_amount,
                external_id=f"game_bet:{game_id}",
                meta_json=json.dumps({"game_id": game_id, "mines": mines_count}),
            )
        )

        session = GameSession(
            id=game_id,
            user_id=user.id,
            game_name="mines",
            bet_amount=bet_amount,
            mines_count=mines_count,
            server_seed=server_seed,
            server_seed_hash=server_seed_hash,
            client_seed=client_seed,
            nonce=nonce,
            mine_positions_json=json.dumps(mine_positions),
            revealed_json="[]",
            current_multiplier=1.0,
            status="active",
        )
        db.add(session)

    return {
        "game_id": game_id,
        "bet_amount": bet_amount,
        "mines_count": mines_count,
        "server_seed_hash": server_seed_hash,
        "client_seed": client_seed,
        "nonce": nonce,
        "multiplier": 1.0,
        "status": "active",
    }


async def reveal_mines_cell(db: AsyncSession, tg_id: int, game_id: str, cell_index: int) -> dict:
    if not (0 <= cell_index < GRID_SIZE):
        raise ValueError("Неверный индекс клетки")

    async with db.begin():
        res = await db.execute(select(GameSession).where(GameSession.id == game_id).with_for_update())
        game = res.scalar_one_or_none()
        if game is None or game.status != "active":
            raise ValueError("Игра не найдена или уже завершена")

        user_res = await db.execute(select(User).where(User.id == game.user_id).with_for_update())
        user = user_res.scalar_one_or_none()
        if user is None or user.tg_id != tg_id:
            raise PermissionError("Доступ запрещен")

        mines = json.loads(game.mine_positions_json)
        revealed = json.loads(game.revealed_json)
        if cell_index in revealed:
            raise ValueError("Клетка уже открыта")

        if cell_index in mines:
            cashback = round(game.bet_amount * settings.CASHBACK_RATE, 4)
            user.cashback_balance = round(user.cashback_balance + cashback, 4)
            game.status = "lost"
            game.payout = 0.0
            revealed.append(cell_index)
            game.revealed_json = json.dumps(revealed)

            db.add(
                LedgerEntry(
                    user_id=user.id,
                    entry_type=LedgerType.CASHBACK.value,
                    amount=cashback,
                    external_id=f"cashback:{game.id}",
                    meta_json=json.dumps({"game_id": game.id}),
                )
            )
            return {
                "game_id": game.id,
                "status": "lost",
                "hit_mine": True,
                "cell_index": cell_index,
                "mine_positions": mines,
                "server_seed": game.server_seed,
                "cashback_added": cashback,
                "balance": user.balance,
                "cashback_balance": user.cashback_balance,
            }

        revealed.append(cell_index)
        safe_count = len(revealed)
        new_mult = calculate_mines_multiplier(game.mines_count, safe_count)
        game.revealed_json = json.dumps(revealed)
        game.current_multiplier = new_mult

        return {
            "game_id": game.id,
            "status": "active",
            "hit_mine": False,
            "cell_index": cell_index,
            "revealed": revealed,
            "multiplier": new_mult,
            "potential_payout": round(game.bet_amount * new_mult, 4),
            "balance": user.balance,
        }


async def cashout_mines_game(db: AsyncSession, tg_id: int, game_id: str) -> dict:
    async with db.begin():
        res = await db.execute(select(GameSession).where(GameSession.id == game_id).with_for_update())
        game = res.scalar_one_or_none()
        if game is None or game.status != "active":
            raise ValueError("Нельзя забрать выигрыш в этой игре")

        user_res = await db.execute(select(User).where(User.id == game.user_id).with_for_update())
        user = user_res.scalar_one_or_none()
        if user is None or user.tg_id != tg_id:
            raise PermissionError("Доступ запрещен")

        revealed = json.loads(game.revealed_json)
        if len(revealed) == 0:
            raise ValueError("Откройте хотя бы одну клетку перед выводом")

        payout = round(game.bet_amount * game.current_multiplier, 4)
        user.balance = round(user.balance + payout, 4)
        game.status = "won"
        game.payout = payout

        db.add(
            LedgerEntry(
                user_id=user.id,
                entry_type=LedgerType.GAME_WIN.value,
                amount=payout,
                external_id=f"game_win:{game.id}",
                meta_json=json.dumps({"game_id": game.id, "multiplier": game.current_multiplier}),
            )
        )

        return {
            "game_id": game.id,
            "status": "won",
            "payout": payout,
            "multiplier": game.current_multiplier,
            "mine_positions": json.loads(game.mine_positions_json),
            "server_seed": game.server_seed,
            "balance": user.balance,
      }
  

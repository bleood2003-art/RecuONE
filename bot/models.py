from datetime import datetime
from enum import Enum
from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    func,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class Base(DeclarativeBase):
    pass


class LedgerType(str, Enum):
    STARS_DEPOSIT = "stars_deposit"
    STARS_REFUND = "stars_refund"
    TON_DEPOSIT = "ton_deposit"
    TASK_REWARD = "task_reward"
    GAME_BET = "game_bet"
    GAME_WIN = "game_win"
    CASHBACK = "cashback"
    GIFT_WITHDRAW = "gift_withdraw"


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    tg_id: Mapped[int] = mapped_column(BigInteger, unique=True, index=True, nullable=False)
    username: Mapped[str | None] = mapped_column(String(64), nullable=True)
    balance: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    cashback_balance: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())

    ledger_entries: Mapped[list["LedgerEntry"]] = relationship(back_populates="user")
    games: Mapped[list["GameSession"]] = relationship(back_populates="user")


class LedgerEntry(Base):
    __tablename__ = "ledger_entries"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False, index=True)
    entry_type: Mapped[str] = mapped_column(String(32), nullable=False)
    amount: Mapped[float] = mapped_column(Float, nullable=False)
    external_id: Mapped[str] = mapped_column(String(128), unique=True, index=True, nullable=False)
    tg_payment_charge_id: Mapped[str | None] = mapped_column(String(128), nullable=True, index=True)
    refunded: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    meta_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())

    user: Mapped["User"] = relationship(back_populates="ledger_entries")


class GameSession(Base):
    __tablename__ = "game_sessions"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False, index=True)
    game_name: Mapped[str] = mapped_column(String(32), default="mines", nullable=False)
    bet_amount: Mapped[float] = mapped_column(Float, nullable=False)
    mines_count: Mapped[int] = mapped_column(Integer, nullable=False)
    server_seed: Mapped[str] = mapped_column(String(128), nullable=False)
    server_seed_hash: Mapped[str] = mapped_column(String(128), nullable=False)
    client_seed: Mapped[str] = mapped_column(String(128), nullable=False)
    nonce: Mapped[int] = mapped_column(Integer, nullable=False)
    mine_positions_json: Mapped[str] = mapped_column(Text, nullable=False)
    revealed_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    current_multiplier: Mapped[float] = mapped_column(Float, default=1.0, nullable=False)
    status: Mapped[str] = mapped_column(String(24), default="active", nullable=False)
    payout: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())

    user: Mapped["User"] = relationship(back_populates="games")


class GiftInventoryItem(Base):
    __tablename__ = "gift_inventory"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False, index=True)
    tg_gift_id: Mapped[str] = mapped_column(String(128), nullable=False)
    title: Mapped[str] = mapped_column(String(128), nullable=False)
    star_cost: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(24), default="available", nullable=False)
    tg_send_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())

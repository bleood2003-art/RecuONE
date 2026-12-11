import asyncio
from contextlib import asynccontextmanager
from aiogram import Bot, Dispatcher
from aiogram.filters import CommandStart
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, Message, WebAppInfo
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
import uvicorn

from bot.api_routes import make_routes
from bot.config import settings
from bot.models import Base
from bot.stars_payments import stars_router

engine = create_async_engine(settings.DATABASE_URL, echo=False)
SessionLocal = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

bot = Bot(token=settings.BOT_TOKEN)
dp = Dispatcher()
dp.include_router(stars_router)


async def get_db():
    async with SessionLocal() as session:
        yield session


@dp.message(CommandStart())
async def cmd_start(message: Message) -> None:
    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="Открыть мини-приложение",
                    web_app=WebAppInfo(url=settings.WEBAPP_URL),
                )
            ],
            [
                InlineKeyboardButton(
                    text="Пополнить через Stars (/topup 50)",
                    callback_data="noop",
                )
            ],
        ]
    )
    await message.answer(
        "Добро пожаловать! Запускайте мини-приложение для заданий, мини-игр и коллекции подарков.",
        reply_markup=kb,
    )


@asynccontextmanager
async def lifespan(app: FastAPI):
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    @dp.update.outer_middleware()
    async def db_middleware(handler, event, data):
        async with SessionLocal() as session:
            data["db"] = session
            return await handler(event, data)

    polling_task = asyncio.create_task(dp.start_polling(bot))
    try:
        yield
    finally:
        polling_task.cancel()
        await bot.session.close()


app = FastAPI(title="RUBUP MiniApp Backend", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
app.include_router(make_routes(get_db, bot))


if __name__ == "__main__":
    uvicorn.run("bot.main:app", host="0.0.0.0", port=8000, reload=False)


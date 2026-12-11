from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    BOT_TOKEN: str
    WEBAPP_URL: str = "https://example.com"
    DATABASE_URL: str = "sqlite+aiosqlite:///./rubup.db"
    TON_RECEIVER_ADDRESS: str = "UQAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAANKj"
    SERVER_PEPPER: str = "change-this-secret-pepper-in-production"
    CASHBACK_RATE: float = 0.05


settings = Settings()

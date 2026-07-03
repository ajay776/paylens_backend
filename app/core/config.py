from pydantic import field_validator
from pydantic_settings import BaseSettings
from functools import lru_cache


class Settings(BaseSettings):
    # App
    app_name: str = "PayLens API"
    debug: bool = False
    app_timezone: str = "Asia/Kolkata"
    enable_docs: bool = True  # set false in production to hide /docs and /redoc
    secret_key: str
    algorithm: str = "HS256"  # retained for env compatibility; JWT code hardcodes HS256
    access_token_expire_minutes: int = 30
    refresh_token_expire_days: int = 30

    # Database
    database_url: str  # asyncpg URL: postgresql+asyncpg://...

    # Google OAuth
    google_client_id: str
    google_client_secret: str

    # Groq AI
    groq_api_key: str
    groq_model: str = "llama-3.3-70b-versatile"

    # CORS
    cors_origins: list[str] = ["*"]

    @field_validator("secret_key")
    @classmethod
    def _secret_key_must_be_real(cls, v: str) -> str:
        if v == "your-secret-key-here" or len(v) < 32:
            raise ValueError(
                "SECRET_KEY is the placeholder or too short (<32 chars). "
                'Generate one: python -c "import secrets; print(secrets.token_hex(32))"'
            )
        return v

    class Config:
        env_file = ".env"
        env_file_encoding = "utf-8"


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()

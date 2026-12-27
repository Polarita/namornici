"""Application configuration."""
from pydantic_settings import BaseSettings, SettingsConfigDict
from pydantic import model_validator
from pathlib import Path
from typing import List, Optional


class Settings(BaseSettings):
    REQUIRE_FILE_SECRETS: bool = False
    SECRET_KEY_FILE: Optional[str] = None
    GOOGLE_API_KEY_FILE: Optional[str] = None
    AGY_BRIDGE_SOCKET: Optional[str] = None
    AGY_BRIDGE_URL: Optional[str] = None
    AGY_MODEL_DEFAULT: str = "gemini-helium-high"
    AGY_MODEL_COMPLEX: str = "gemini-4-neon-high"
    AGY_TIMEOUT_SECONDS: float = 90.0
    ALLOW_PUBLIC_REGISTRATION: bool = True
    ALLOW_FIRST_USER_BOOTSTRAP: bool = True
    REGISTRATION_INVITE_CODE_FILE: Optional[str] = None
    REGISTRATION_INVITE_CODE: Optional[str] = None
    AI_RATE_LIMIT_PER_HOUR: int = 30
    AI_VOICE_RATE_LIMIT_PER_HOUR: int = 20
    SEAROUTER_URL: Optional[str] = None
    SEAROUTER_API_KEY_FILE: Optional[str] = None
    SEAROUTER_API_KEY: Optional[str] = None
    SEAROUTER_TIMEOUT_SECONDS: float = 30.0
    WEATHER_ROUTER_URL: Optional[str] = None
    WEATHER_ROUTER_API_KEY_FILE: Optional[str] = None
    WEATHER_ROUTER_API_KEY: Optional[str] = None
    IOT_GATEWAY_KEY_FILE: Optional[str] = None
    IOT_GATEWAY_KEY: Optional[str] = None
    AIS_PROVIDER: str = "openwaters"
    AIS_API_KEY_FILE: Optional[str] = None
    AIS_API_KEY: Optional[str] = None
    AIS_CACHE_TTL_SECONDS: int = 60
    AIS_DEFAULT_RADIUS_NM: float = 25.0
    AIS_MAX_TARGETS: int = 120
    ENABLE_SPARROW: bool = False
    ENABLE_TELEGRAM: bool = False
    ENABLE_GARMIN_POLLER: bool = True
    APP_NAME: str = "Logbook"
    APP_VERSION: str = "1.0.0"
    APP_PUBLIC_URL: str = "https://denik.namornici.online"
    DEBUG: bool = False
    DATABASE_URL: str = "sqlite:///./data/logbook.sqlite"
    REDIS_URL: str = "redis://localhost:6379/0"
    SECRET_KEY: str = "change-me-in-production-secret-key-32chars"
    ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 43200
    REFRESH_TOKEN_EXPIRE_DAYS: int = 90
    CORS_ORIGINS: List[str] = [
        "http://localhost:3000",
        "http://localhost:3001",
        "http://localhost:3031",
        "https://denik.namornici.online",
        "https://namornici.online",
    ]
    STORAGE_PATH: str = "./storage"
    AI_ENABLED: bool = True
    GEMINI_MODEL: str = "gemini-2.5-flash"
    OPENROUTER_MODEL: str = "google/gemini-2.5-flash"
    OLLAMA_URL: str = "http://localhost:11434"
    GOOGLE_API_KEY: Optional[str] = None
    OPENROUTER_API_KEY: Optional[str] = None
    WINDY_API_KEY: Optional[str] = None
    TELEGRAM_BOT_TOKEN: Optional[str] = None
    TELEGRAM_CHAT_ID: Optional[int] = None

    @model_validator(mode="after")
    def load_runtime_secrets(self):
        for field in ("SECRET_KEY", "GOOGLE_API_KEY", "REGISTRATION_INVITE_CODE", "SEAROUTER_API_KEY", "WEATHER_ROUTER_API_KEY", "IOT_GATEWAY_KEY", "AIS_API_KEY"):
            path = getattr(self, field + "_FILE")
            if path:
                value = Path(path).read_text(encoding="utf-8").strip()
                if not value:
                    raise ValueError("Runtime secret file is empty")
                setattr(self, field, value)
        if self.REQUIRE_FILE_SECRETS:
            if not self.SECRET_KEY_FILE or len(self.SECRET_KEY) < 32:
                raise ValueError("A JWT secret file of at least 32 characters is required")
            if self.GOOGLE_API_KEY and not self.GOOGLE_API_KEY_FILE:
                raise ValueError("AI key must come from a runtime file")
        return self

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")


settings = Settings()

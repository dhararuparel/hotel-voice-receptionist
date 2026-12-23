from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Environment-based application configuration."""

    app_name: str = "Hotel AI Voice Receptionist"
    gemini_api_key: str = ""
    llm_model: str = "gemini-2.5-flash"
    database_url: str = "sqlite:///./hotel.db"
    frontend_url: str = "http://localhost:3000"
    chat_history_limit: int = 20
    max_chat_sessions: int = 500
    gemini_timeout_seconds: float = 20.0
    gemini_max_retries: int = 2
    gemini_retry_base_delay_seconds: float = 0.75

    # Real-time phone receptionist configuration (Gemini Live + Exotel AgentStream)
    voice_provider: str = "gemini_live"
    voice_model: str = "gemini-3.8-live"
    voice_name: str = "Aoede"
    voice_greeting: str = (
        "Good day! Thank you for calling Grand Horizon Resort. "
        "My name is Alex, your AI receptionist. How may I assist you today?"
    )

    exotel_account_sid: str = ""
    exotel_api_key: str = ""
    exotel_api_token: str = ""
    exotel_subdomain: str = "api.exotel.com"
    exotel_caller_id: str = ""
    exotel_app_id: str = ""
    exotel_sample_rate: int = 8000

    telephony_webhook_secret: str = ""
    human_transfer_number: str = ""
    telephony_max_active_calls: int = 20

    # Privacy default: full call recordings and transcripts are not persisted.
    store_call_recordings: bool = False

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    @property
    def cors_origins(self) -> list[str]:
        origins = [
            origin.strip().rstrip("/")
            for origin in self.frontend_url.split(",")
            if origin.strip()
        ]
        return list(dict.fromkeys(origins))

    @property
    def exotel_configured(self) -> bool:
        return bool(
            self.exotel_account_sid.strip()
            and self.exotel_api_key.strip()
            and self.exotel_api_token.strip()
            and self.telephony_webhook_secret.strip()
        )

    @property
    def voice_live_configured(self) -> bool:
        return bool(self.gemini_api_key.strip() and self.voice_model.strip())


@lru_cache
def get_settings() -> Settings:
    return Settings()

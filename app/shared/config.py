from functools import cache
from typing import Literal, get_args

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

SecretName = Literal[
    "twilio_account_sid",
    "twilio_auth_token",
    "twilio_whatsapp_from",
    "llm_api_key",
    "charity_commission_key",
    "admin_token",
    "database_url",
    "sender_hash_salt",
]
SECRET_NAMES: tuple[SecretName, ...] = get_args(SecretName)


CLIP_MODEL_REPO = "Xenova/clip-vit-base-patch32"
CLIP_MODEL_REVISION = "6b7c523703ae26e39be4b03774966f8571c7f523"


class MissingSecretError(RuntimeError):
    pass


class Settings(BaseSettings):
    """Reads Replit Secrets or .env. Secrets are optional, so the app starts without them."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore", frozen=True)

    twilio_account_sid: SecretStr = SecretStr("")
    twilio_auth_token: SecretStr = SecretStr("")
    twilio_whatsapp_from: SecretStr = SecretStr("")
    llm_api_key: SecretStr = SecretStr("")
    charity_commission_key: SecretStr = SecretStr("")
    admin_token: SecretStr = SecretStr("")
    database_url: SecretStr = SecretStr("")
    sender_hash_salt: SecretStr = SecretStr("")
    llm_model: str = "claude-opus-5-5"
    public_base_url: str = ""

    def require(self, name: SecretName) -> str:
        """Return a secret, or fail with the variable to set. Call it where the feature starts."""
        secret: SecretStr = getattr(self, name)
        value = secret.get_secret_value()
        if not value:
            raise MissingSecretError(
                f"{name.upper()} is not set. Add it to Replit Secrets or .env."
            )
        return value


@cache
def get_settings() -> Settings:
    return Settings()

import re
from functools import cache
from pathlib import Path
from typing import Any, Literal, get_args

from pydantic import SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

SecretName = Literal[
    "twilio_account_sid",
    "twilio_auth_token",
    "twilio_whatsapp_from",
    "llm_api_key",
    "admin_token",
    "database_url",
    "sender_hash_salt",
]
SECRET_NAMES: tuple[SecretName, ...] = get_args(SecretName)


TWILIO_API = "https://api.twilio.com/2010-04-01"
_SID = "[0-9a-fA-F]{32}"

CLIP_MODEL_REPO = "Xenova/clip-vit-base-patch32"
CLIP_MODEL_REVISION = "6b7c523703ae26e39be4b03774966f8571c7f523"
CLIP_MODEL_FILE = "onnx/vision_model_quantized.onnx"
CLIP_MODEL_SHA256 = "583fd1110a514667812fee7d684952aaf82a99b959760c8d7dca7e0ab9839299"
# Downloaded by scripts/fetch_clip_model.py at build time; git ignores models/.
CLIP_MODEL_PATH = (
    Path(__file__).resolve().parents[2] / "models" / "clip" / "vision_model_quantized.onnx"
)


class MissingSecretError(RuntimeError):
    pass


class Settings(BaseSettings):
    """Reads Replit Secrets or .env. Secrets are optional, so the app starts without them."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore", frozen=True)

    twilio_account_sid: SecretStr = SecretStr("")
    twilio_auth_token: SecretStr = SecretStr("")
    twilio_whatsapp_from: SecretStr = SecretStr("")
    llm_api_key: SecretStr = SecretStr("")
    admin_token: SecretStr = SecretStr("")
    database_url: SecretStr = SecretStr("")
    sender_hash_salt: SecretStr = SecretStr("")
    llm_model: str = "claude-opus-5-5"
    amanah_dev_docs: bool = False
    public_base_url: str = ""
    # How many proxies write X-Forwarded-For in front of the app; the deploy check proves it.
    trusted_proxy_hops: int = 1
    clip_model_path: Path = CLIP_MODEL_PATH
    # Set by Replit: every domain of the app, with commas between them.
    replit_domains: str = ""

    @model_validator(mode="before")
    @classmethod
    def _address_from_replit(cls, values: dict[str, Any]) -> dict[str, Any]:
        """On Replit the public address needs no setting; PUBLIC_BASE_URL still wins."""
        domain = str(values.get("replit_domains", "")).split(",")[0].strip()
        if domain and not values.get("public_base_url"):
            return {**values, "public_base_url": f"https://{domain}"}
        return values

    def is_twilio_media(self, url: str) -> bool:
        """Only Twilio's own media URLs for our account may be sent our Twilio credentials."""
        sid = self.twilio_account_sid.get_secret_value()
        media = (
            rf"{re.escape(TWILIO_API)}/Accounts/{re.escape(sid)}/Messages/MM{_SID}/Media/ME{_SID}"
        )
        return bool(sid) and re.fullmatch(media, url) is not None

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

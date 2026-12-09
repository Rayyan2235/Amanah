from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field


class PayeeKind(StrEnum):
    PAYPAL = "paypal"
    CASHAPP = "cashapp"
    VENMO = "venmo"
    CRYPTO_WALLET = "crypto_wallet"
    BANK_ACCOUNT = "bank_account"
    CAMPAIGN_URL = "campaign_url"
    OTHER = "other"


class Payee(BaseModel):
    """Where the appeal asks money to go, exactly as written in the appeal."""

    model_config = ConfigDict(frozen=True)

    kind: PayeeKind
    raw: str


class Extracted(BaseModel):
    """Facts pulled out of an appeal. Filled by the LLM or the regex fallback, never decided."""

    model_config = ConfigDict(frozen=True)

    text: str
    links: tuple[str, ...] = ()
    payees: tuple[Payee, ...] = ()
    names: tuple[str, ...] = ()
    amounts: tuple[str, ...] = ()
    cause: str | None = None
    claimed_charity: str | None = None
    image_paths: tuple[str, ...] = Field(
        default=(), description="Local files, deleted after hashing"
    )

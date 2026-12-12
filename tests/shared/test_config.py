import pytest
from pydantic_settings import SettingsConfigDict

from app.shared.config import SECRET_NAMES, MissingSecretError, Settings


class EnvOnlySettings(Settings):
    model_config = SettingsConfigDict(env_file=None)


@pytest.fixture
def no_secrets(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in SECRET_NAMES:
        monkeypatch.delenv(name.upper(), raising=False)


@pytest.mark.usefixtures("no_secrets")
def test_settings_load_with_no_secrets_set() -> None:
    settings = EnvOnlySettings()

    assert settings.llm_model == "claude-opus-5-5"
    assert all(not getattr(settings, name).get_secret_value() for name in SECRET_NAMES)


@pytest.mark.usefixtures("no_secrets")
def test_require_names_the_missing_variable() -> None:
    settings = EnvOnlySettings()

    with pytest.raises(MissingSecretError, match="LLM_API_KEY is not set"):
        settings.require("llm_api_key")


@pytest.mark.usefixtures("no_secrets")
def test_require_returns_the_value_from_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ADMIN_TOKEN", "token-123")

    assert EnvOnlySettings().require("admin_token") == "token-123"


@pytest.mark.parametrize(
    ("own", "replit", "address"),
    [
        ("", "", ""),
        ("", "one.amanah.example,two.amanah.example", "https://one.amanah.example"),
        ("https://amanah.example", "one.amanah.example", "https://amanah.example"),
    ],
)
def test_the_public_address_comes_from_replit_unless_it_is_set(
    monkeypatch: pytest.MonkeyPatch, own: str, replit: str, address: str
) -> None:
    monkeypatch.setenv("PUBLIC_BASE_URL", own)
    monkeypatch.setenv("REPLIT_DOMAINS", replit)

    assert EnvOnlySettings().public_base_url == address


@pytest.mark.usefixtures("no_secrets")
def test_secrets_stay_out_of_repr(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TWILIO_AUTH_TOKEN", "very-secret")

    assert "very-secret" not in repr(EnvOnlySettings())

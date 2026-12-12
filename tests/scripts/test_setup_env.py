from pathlib import Path

import pytest

from app.shared.config import SECRET_NAMES, Settings
from scripts.setup_env import EXAMPLE, empty_names, main

KEYS_TO_PASTE = [
    "LLM_API_KEY",
    "DATABASE_URL",
    "TWILIO_ACCOUNT_SID",
    "TWILIO_AUTH_TOKEN",
    "PUBLIC_BASE_URL",
]


def test_the_example_names_every_secret_and_holds_no_key() -> None:
    text = EXAMPLE.read_text(encoding="utf-8")
    named = {line.split("=")[0] for line in text.splitlines() if "=" in line and line[0] != "#"}

    assert named == {name.upper() for name in SECRET_NAMES} | {"PUBLIC_BASE_URL"}
    assert set(empty_names(text)) == named - {"TWILIO_WHATSAPP_FROM"}


def test_a_new_env_file_leaves_only_the_keys_to_paste(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    env = tmp_path / ".env"

    assert main(env) == 0

    assert empty_names(env.read_text(encoding="utf-8")) == KEYS_TO_PASTE
    monkeypatch.setitem(Settings.model_config, "env_file", env)
    settings = Settings()
    token = settings.require("admin_token")
    salt = settings.require("sender_hash_salt")
    assert min(len(token), len(salt)) >= 32
    assert token != salt
    shown = capsys.readouterr().out
    assert token not in shown and salt not in shown


def test_a_second_run_keeps_every_value(tmp_path: Path) -> None:
    env = tmp_path / ".env"
    env.write_text("LLM_API_KEY=pasted\nADMIN_TOKEN=mine\nSENDER_HASH_SALT=\n", encoding="utf-8")

    main(env)
    first = env.read_text(encoding="utf-8")
    main(env)

    assert env.read_text(encoding="utf-8") == first
    assert "LLM_API_KEY=pasted\nADMIN_TOKEN=mine\n" in first
    assert empty_names(first) == []

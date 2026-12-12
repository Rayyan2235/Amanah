import pytest
from pydantic import SecretStr

from app.shared.config import Settings
from scripts.check_setup import PARTS, NotReady, Part, report, run, whatsapp

pytestmark = pytest.mark.anyio

KEY = "sk-very-secret"
SETTINGS = Settings(llm_api_key=SecretStr(KEY), public_base_url="https://amanah.example/")


def part(error: Exception | None) -> Part:
    async def check(settings: Settings) -> None:
        if error is not None:
            raise error

    return Part("Claude", "screenshots are read", ("llm_api_key",), check)


async def test_a_part_with_empty_settings_names_them_and_is_not_tried() -> None:
    works, line = await report(part(AssertionError("tried")), Settings(llm_api_key=SecretStr("")))

    assert not works
    assert line == "OFF    Claude: add LLM_API_KEY"


async def test_a_part_that_answers_works() -> None:
    assert await report(part(None), SETTINGS) == (True, "WORKS  Claude: screenshots are read")


async def test_a_failure_shows_the_error_type_and_never_its_message() -> None:
    works, line = await report(part(ValueError(f"bad key {KEY}")), SETTINGS)

    assert not works
    assert line == "FAILS  Claude: ValueError"


async def test_the_run_fails_until_every_part_works(capsys: pytest.CaptureFixture[str]) -> None:
    assert await run(SETTINGS, (part(None),)) == 0
    assert await run(SETTINGS, (part(None), part(NotReady("Do this.")))) == 1

    shown = capsys.readouterr().out
    assert "FAILS  Claude: Do this." in shown
    assert "set the webhook to https://amanah.example/whatsapp" in shown


@pytest.mark.parametrize(
    ("number", "address", "wrong"),
    [
        ("+14155238886", "https://amanah.example", "TWILIO_WHATSAPP_FROM"),
        ("whatsapp:+14155238886", "http://amanah.example", "PUBLIC_BASE_URL"),
    ],
)
async def test_whatsapp_names_the_setting_to_fix_before_it_calls_twilio(
    number: str, address: str, wrong: str
) -> None:
    settings = Settings(twilio_whatsapp_from=SecretStr(number), public_base_url=address)

    with pytest.raises(NotReady, match=wrong):
        await whatsapp(settings)


async def test_with_no_settings_every_part_that_needs_one_is_off() -> None:
    empty = Settings(
        admin_token=SecretStr(""), database_url=SecretStr(""), llm_api_key=SecretStr("")
    )

    for each in PARTS:
        if each.settings:
            assert (await report(each, empty))[1].startswith("OFF")

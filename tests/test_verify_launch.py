"""The verify launcher refuses a database not on this machine (E51) and starts the app the way
the deploy does, with no access log (E55, E57)."""

import importlib.util
from pathlib import Path
from types import ModuleType

import pytest
from pydantic import SecretStr

from app.shared.config import Settings

SKILL_DIR = Path(__file__).parents[1] / ".claude" / "skills" / "verify-amanah"
VERIFY_PY = SKILL_DIR / "verify.py"
WHATSAPP_APP_PY = SKILL_DIR / "whatsapp_app.py"
REPLIT = Path(__file__).parents[1] / ".replit"
REMOTE = "postgresql://app:secret@ep-quiet-sky-123456.eu-central-1.aws.neon.example/neondb"
LOCAL = "postgresql://postgres@localhost:5432/postgres"


def load_verify() -> ModuleType:
    return load(VERIFY_PY, "verify_amanah")


def load(path: Path, name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class Started(Exception):
    """Raised in place of starting a server, to show the launcher got that far."""

    def __init__(self, command: list[str]) -> None:
        super().__init__(command)
        self.command = command


@pytest.fixture
def verify(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    module = load_verify()
    monkeypatch.setattr(module, "VERIFY_DIR", tmp_path)

    def start(command: list[str], *args: object, **kwargs: object) -> None:
        raise Started(command)

    monkeypatch.setattr(module.subprocess, "Popen", start)
    return module


def use_database(module: ModuleType, monkeypatch: pytest.MonkeyPatch, url: str) -> None:
    settings = Settings(database_url=SecretStr(url))
    monkeypatch.setattr(module, "launch_settings", lambda: settings)


@pytest.mark.parametrize("command", ["launch", "launch_whatsapp"])
def test_a_remote_database_url_refuses_to_start(
    verify: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
    command: str,
) -> None:
    use_database(verify, monkeypatch, REMOTE)

    assert getattr(verify, command)() == 2
    assert "Unset DATABASE_URL, or point it at a local Postgres" in capsys.readouterr().err
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("url", ["", LOCAL, "postgresql://127.0.0.1/postgres"])
@pytest.mark.parametrize("command", ["launch", "launch_whatsapp"])
def test_no_database_or_a_local_one_starts(
    verify: ModuleType, monkeypatch: pytest.MonkeyPatch, url: str, command: str
) -> None:
    use_database(verify, monkeypatch, url)

    with pytest.raises(Started):
        getattr(verify, command)()


def test_the_launcher_uses_the_same_local_rule_as_the_tests() -> None:
    module = load_verify()

    assert module.database_refusal(Settings(database_url=SecretStr(REMOTE))) is not None
    assert module.database_refusal(Settings(database_url=SecretStr("postgresql:///x"))) is not None
    assert module.database_refusal(Settings(database_url=SecretStr(LOCAL))) is None


def test_the_app_starts_with_no_access_log_like_the_deploy(
    verify: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    use_database(verify, monkeypatch, "")

    with pytest.raises(Started) as started:
        verify.launch()

    assert "--no-access-log" in started.value.command
    assert '"--no-access-log"' in REPLIT.read_text(encoding="utf-8")


def test_the_whatsapp_app_serves_with_no_access_log(monkeypatch: pytest.MonkeyPatch) -> None:
    module = load(WHATSAPP_APP_PY, "verify_whatsapp_app")
    calls: list[dict[str, object]] = []
    monkeypatch.setattr(module, "create_app", lambda run_dir, port: "app")
    monkeypatch.setattr(module.uvicorn, "run", lambda app, **kwargs: calls.append(kwargs))

    module.serve(Path("run"), 8123)

    assert calls == [{"host": "127.0.0.1", "port": 8123, "access_log": False}]

"""The Replit start commands keep --no-access-log (plan section 8.6), so they cannot drift."""

import tomllib
from pathlib import Path
from typing import Any

import pytest

CONFIG: dict[str, Any] = tomllib.loads((Path(__file__).parents[1] / ".replit").read_text("utf-8"))
COMMANDS = {"run": CONFIG["run"], "deployment.run": CONFIG["deployment"]["run"]}


@pytest.mark.parametrize("name", COMMANDS)
def test_each_run_command_turns_off_the_access_log(name: str) -> None:
    assert "--no-access-log" in COMMANDS[name]


@pytest.mark.parametrize("name", COMMANDS)
def test_each_run_command_serves_the_mapped_port_on_every_interface(name: str) -> None:
    command: list[str] = COMMANDS[name]
    port = command[command.index("--port") + 1]

    assert command[command.index("--host") + 1] == "0.0.0.0"
    assert [mapping["localPort"] for mapping in CONFIG["ports"]] == [int(port)]
    assert [mapping["externalPort"] for mapping in CONFIG["ports"]] == [80]


def test_the_app_runs_and_deploys_the_same_way() -> None:
    assert COMMANDS["run"] == COMMANDS["deployment.run"]


def test_the_deployment_never_sleeps() -> None:
    """The job worker runs in the background and the web limit lives in one process."""
    assert CONFIG["deployment"]["deploymentTarget"] == "vm"


def test_no_environment_is_set_here() -> None:
    """Secrets and settings live in Replit Secrets, not in a file kept in git."""
    assert "env" not in CONFIG
    assert "env" not in CONFIG["deployment"]

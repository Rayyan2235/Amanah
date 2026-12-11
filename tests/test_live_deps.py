"""Planner A section 8, "Matching without a restart": one PipelineDeps the app swaps whole."""

import asyncio
import logging
import threading
from dataclasses import replace

import pytest
from fastapi.testclient import TestClient
from test_pipeline import E1, E2, IM, PA, M, gives, make_deps, payee_gives, sig

from app.checks.signals import Signal
from app.extract.schema import Extracted
from app.intake.web import LivePipeline
from app.main import app
from app.pipeline import Appeal, Channel, LiveDeps, PipelineDeps
from app.registry.loader import Registry

pytestmark = pytest.mark.anyio

APPEAL = Appeal(text="Please help.", channel=Channel.WHATSAPP)


def matching_e1(**changes: object) -> PipelineDeps:
    deps = make_deps(image=gives(sig(IM, M, "e1")), payee=payee_gives(sig(PA, M, "e1")))
    return replace(deps, **changes)


async def test_swap_builds_off_the_event_loop_and_replaces_current() -> None:
    old, new = matching_e1(), matching_e1(registry=Registry([E2]))
    threads: list[threading.Thread] = []

    def build(registry: Registry) -> PipelineDeps:
        threads.append(threading.current_thread())
        assert registry is new.registry
        return new

    live = LiveDeps(old, build)
    swapped = await live.swap(new.registry)

    assert swapped is new and live.current is new
    assert threads and threads[0] is not threading.main_thread()


async def test_a_check_already_running_finishes_on_the_deps_it_started_with() -> None:
    started, release = asyncio.Event(), asyncio.Event()

    async def slow_image(extracted: Extracted) -> Signal:
        started.set()
        await release.wait()
        return sig(IM, M, "e1")

    old = matching_e1(checks=replace(matching_e1().checks, image=slow_image))
    live = LiveDeps(old, lambda registry: matching_e1(registry=registry))
    running = asyncio.create_task(live.check(APPEAL))
    await started.wait()

    await live.swap(Registry([E2]))
    release.set()
    result = await running

    assert result.entry == E1
    assert (await live.check(APPEAL)).entry is None


async def test_swaps_run_one_at_a_time_and_the_last_one_stays() -> None:
    building = 0
    most = 0
    lock = threading.Lock()

    def build(registry: Registry) -> PipelineDeps:
        nonlocal building, most
        with lock:
            building += 1
            most = max(most, building)
        threading.Event().wait(0.05)
        with lock:
            building -= 1
        return matching_e1(registry=registry)

    live = LiveDeps(matching_e1(), build)
    last = Registry([E2])
    await asyncio.gather(live.swap(Registry([E1])), live.swap(Registry([E1, E2])))
    await live.swap(last)

    assert most == 1
    assert live.current.registry is last


async def test_a_swap_logs_the_count_and_time_only(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO, logger="amanah")
    live = LiveDeps(matching_e1(), lambda registry: matching_e1(registry=registry))

    await live.swap(Registry([E1, E2]))

    [line] = [r.getMessage() for r in caplog.records if r.name == "amanah.pipeline"]
    assert line.startswith("registry reloaded 2 entries in ") and line.endswith(" ms")


async def test_the_web_pipeline_reads_the_current_deps_on_each_call() -> None:
    live = LiveDeps(matching_e1(), lambda registry: matching_e1(registry=registry))
    pipeline = LivePipeline(live)

    before = await pipeline.check("Please help.", (), example=True)
    await live.swap(Registry([E2]))
    after = await pipeline.check("Please help.", (), example=True)

    assert before.entry == E1 and after.entry is None


def test_the_app_holds_one_live_deps_that_the_page_and_its_count_read() -> None:
    with TestClient(app) as client:
        live = app.state.live
        assert isinstance(live, LiveDeps)
        assert isinstance(app.state.pipeline, LivePipeline) and app.state.pipeline.live is live
        assert not hasattr(app.state, "deps") and not hasattr(app.state, "registry")
        real = sum(1 for entry in live.current.registry if not entry.sample)
        assert f"{real} real fundraisers" in client.get("/").text

        live.current = replace(live.current, registry=Registry([E1, E2]))
        page = client.get("/").text
    app.state.pipeline = None

    assert "2 real fundraisers" in page

"""Requests that a running AJ Jarvis dashboard carries out before the desktop model is asked."""

import asyncio
import json
import secrets

import pytest

from openskydive_bridge import jarvis_fast
from openskydive_bridge.protocol import Command
from openskydive_bridge.scope import OneApp
from tests.test_local_answers import Told

WORDS = "switch the computer to dark and put on some jazz"


class Jarvis:
    """A stand-in dashboard on a loopback socket."""

    def __init__(self, titles=("Turn on dark mode", "Play jazz on YouTube"), fails=None, during=None):
        self.titles, self.fails, self.during, self.asked = list(titles), fails, during, []

    async def __aenter__(self):
        self.token = secrets.token_hex()
        self.server = await asyncio.start_server(self._serve, "127.0.0.1", 0)
        return self

    async def __aexit__(self, *_):
        self.server.close()

    def place(self, tmp_path):
        path = tmp_path / "fast.json"
        path.write_text(json.dumps({"port": self.server.sockets[0].getsockname()[1], "token": self.token}), "utf-8")
        return path

    async def _serve(self, reader, writer):
        request = json.loads(await reader.readline())
        assert request.pop("token") == self.token
        self.asked.append(request)
        if request["type"] == "plan":
            answer = {"plan": "p", "titles": self.titles}
        else:
            if self.during:
                self.during(request["index"])
            answer = {"ok": request["index"] != self.fails, "text": f"Step {request['index']}."}
        writer.write(json.dumps(answer).encode() + b"\n")
        await writer.drain()
        writer.close()


async def test_a_planned_request_needs_no_desktop_model(tmp_path):
    async with Jarvis() as jarvis:
        told = Told()
        jarvis_fast.install(told.session, jarvis.place(tmp_path))
        await told.says(WORDS)
    assert told.said == ["Step 0. Step 1."] and told.kinds[-1] == "done"
    assert not told.planner.queries and not told.desktop.calls
    assert [each["type"] for each in jarvis.asked] == ["plan", "step", "step"]


async def test_what_jarvis_cannot_do_goes_to_the_desktop_model(tmp_path):
    async with Jarvis(titles=()) as jarvis:
        told = Told()
        jarvis_fast.install(told.session, jarvis.place(tmp_path))
        await told.says(WORDS)
    assert len(told.planner.queries) == 1 and [each["type"] for each in jarvis.asked] == ["plan"]


@pytest.mark.parametrize("held", ({"mode": "dry"}, {"mode": "guide"}, {"scope": OneApp("Notes")}, {"confirm_all": True}))
async def test_other_modes_never_ask_jarvis(tmp_path, held):
    async with Jarvis() as jarvis:
        told = Told(**held)
        jarvis_fast.install(told.session, jarvis.place(tmp_path))
        await told.says(WORDS)
    assert not jarvis.asked


@pytest.mark.parametrize("held", ("_private", "_brain_stopped"))
async def test_private_mode_never_asks_jarvis(tmp_path, held):
    async with Jarvis() as jarvis:
        told = Told()
        setattr(told.session, held, True)
        jarvis_fast.install(told.session, jarvis.place(tmp_path))
        await told.says(WORDS)
    assert not jarvis.asked


async def test_background_mode_never_asks_jarvis(tmp_path):
    async with Jarvis() as jarvis:
        told = Told()
        jarvis_fast.install(told.session, jarvis.place(tmp_path))
        await told.session.handle(Command("start", {"task": "t", "text": WORDS, "mode": "act", "background": True}))
        await told.session.close()
    assert not jarvis.asked


async def test_a_password_stays_out(tmp_path):
    async with Jarvis() as jarvis:
        told = Told()
        jarvis_fast.install(told.session, jarvis.place(tmp_path))
        await told.says("log in to the shop with the password hunter2345")
    assert not jarvis.asked


async def test_a_failed_step_ends_the_request(tmp_path):
    async with Jarvis(fails=0) as jarvis:
        told = Told()
        jarvis_fast.install(told.session, jarvis.place(tmp_path))
        await told.says(WORDS)
    assert told.kinds[-1] == "failed" and "Step 0." in str(told.said[0])
    assert [each.get("index") for each in jarvis.asked] == [None, 0] and not told.planner.queries


async def test_nothing_more_runs_once_the_person_wants_every_step_confirmed(tmp_path):
    told = Told()
    async with Jarvis(during=lambda _: setattr(told.session, "_confirm_all", True)) as jarvis:
        jarvis_fast.install(told.session, jarvis.place(tmp_path))
        await told.says(WORDS)
    assert [each.get("index") for each in jarvis.asked] == [None, 0]


async def test_without_a_dashboard_everything_is_as_before(tmp_path, monkeypatch):
    told = Told()
    jarvis_fast.install(told.session, tmp_path / "missing.json")
    await told.says(WORDS)
    assert len(told.planner.queries) == 1
    monkeypatch.delenv(jarvis_fast.VARIABLE, raising=False)
    plain = Told()
    jarvis_fast.install(plain.session)
    assert "_without_model" not in vars(plain.session)

"""Let a running AJ Jarvis dashboard carry out a request with its own Windows skills, before the desktop model is asked.

Without AJ_JARVIS_FAST_FILE nothing here runs. Jarvis plans the request in one short model call and returns the titles of
its steps. This side admits each step through the task's own authorizer, so pause, stop and confirmations hold between steps.
A request that Jarvis cannot do goes on to the desktop agent as before.
"""

from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
from typing import Any, Callable

from .agent_port import Authorize, OnEvent
from .local_agent import LocalAgent
from .messages import Message
from .openjiuwen_shapes import AgentFailed

try:
    from .given_password import without_passwords
except ImportError:  # its name in the released engine that Jarvis bundles
    from .password_fields import without_passwords  # type: ignore[import-not-found, no-redef]

VARIABLE = "AJ_JARVIS_FAST_FILE"
PLAN_WITHIN_S = 6.0
STEP_WITHIN_S = 120.0  # a step can wait for the person's answer in Jarvis
LONGEST = 1000


async def _call(path: Path, request: dict[str, Any], within: float) -> dict[str, Any] | None:
    """Jarvis's answer to one request, or None when it is not there or does not answer in time."""
    writer = None
    try:
        async with asyncio.timeout(within):
            place = json.loads(path.read_text(encoding="utf-8"))
            reader, writer = await asyncio.open_connection("127.0.0.1", int(place["port"]), limit=1 << 18)
            writer.write(json.dumps({"token": place["token"], **request}).encode() + b"\n")
            await writer.drain()
            answer = json.loads(await reader.readline())
            return answer if isinstance(answer, dict) else None
    except (OSError, ValueError, KeyError, TypeError, TimeoutError):
        return None
    finally:
        if writer is not None:
            writer.close()


class JarvisAgent(LocalAgent):
    def __init__(self, path: Path, plan: str, titles: list[str], allowed: Callable[[], bool]) -> None:
        self._path, self._plan, self._titles, self._allowed = path, plan, titles, allowed

    async def run(self, query: str, conversation_id: str, on_event: OnEvent, authorize: Authorize) -> str:
        said: list[str] = []
        for index, title in enumerate(self._titles):
            if (note := await authorize(title, "")) is not None:
                return note
            if not self._allowed():
                return Message("done.interrupted")
            on_event("acted", {})
            answer = await _call(self._path, {"type": "step", "plan": self._plan, "index": index}, STEP_WITHIN_S)
            if answer is None:
                raise AgentFailed(Message("failed.instantUnsure", title=title))
            said.append(str(answer.get("text") or title)[:2000])
            if not answer.get("ok"):
                raise AgentFailed(Message("failed.instantFailed", title=" ".join(said).rstrip(".")))
        return " ".join(said)


def install(session: Any, path: Path | None = None) -> None:
    """Try Jarvis after the session's own instant commands and before its model."""
    place = path or (Path(os.environ[VARIABLE]) if os.environ.get(VARIABLE) else None)
    if place is None:
        return
    usual = session._without_model

    async def without_model(command: Any) -> bool:
        if await usual(command):
            return True
        # Same limits as every other local change: not in Private, one-app, Background or confirm-everything mode, and
        # not a follow-up to the model's own turn. Dry run and Guide stay with the desktop agent, which can show steps.
        if (session._mode != "act" or session._brain_stopped or command.fields.get("early") is True
                or not session._remote_request_allowed(command)):
            return False
        text = command.text.strip()
        if not text or len(text) > LONGEST or without_passwords(text) != text:
            return False
        answer = await _call(place, {"type": "plan", "text": text}, PLAN_WITHIN_S)
        titles = answer.get("titles") if answer else None
        if not isinstance(titles, list) or not titles or not all(isinstance(title, str) and title for title in titles):
            return False
        # Settings can change while the plan was made.
        if session._mode != "act" or not session._remote_request_allowed(command):
            return False

        def allowed() -> bool:
            return bool(session._instant_agent is agent and session._running() and session._local_change_allowed()
                        and session._arbiter.free)

        agent = JarvisAgent(place, str(answer["plan"]), titles, allowed)
        session._last_without_model, session._last_answered = command.task, None
        await session._run_local(command, agent)
        return True

    session._without_model = without_model

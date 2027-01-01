"""Hand a typed task to the running desktop engine over its own local MCP socket."""

import asyncio
import os
import sys
from pathlib import Path

from bridge.openskydive_bridge.app_link import (
    AppLink, AppRefused, AppUnavailable, is_reply, mcp_file, read_endpoint,
)

ANSWER_SECONDS = 10


def endpoint_file():
    return mcp_file(os.environ, sys.platform, Path.home())


async def _run(path, text, mode):
    link = await AppLink.open(read_endpoint(path))
    try:
        # No wait: the engine owns the task, so it goes on after this connection closes.
        await link.send({"type": "run_task", "text": text, "mode": mode})
        async with asyncio.timeout(ANSWER_SECONDS):
            async for message in link.messages():
                if is_reply(message):
                    return "started" if message["type"] == "accepted" else (
                        "busy" if message.get("reason") == "busy" else "rejected")
    finally:
        await link.close()
    return "unavailable"


def run(text, mode):
    """started, busy, rejected, unanswered, or unavailable when the engine's MCP switch is off."""
    try:
        return asyncio.run(_run(endpoint_file(), text, mode))
    except (AppUnavailable, AppRefused):
        return "unavailable"
    except TimeoutError:
        return "unanswered"

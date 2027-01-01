"""Select a provider without sending a classification request to a model."""

import base64
import io
import re
import time

from PIL import ImageGrab

from jarvis.windows_control import normalize


def screen_request(text):
    command = normalize(text)
    return bool(
        re.search(
            r"^/screen(?:\s|$)|\b(?:on|read|see|explain|describe|analyze|analyse|check|look at|view|inspect|scan)"
            r" (?:my |the |this |your )?(?:current )?(?:screen|desktop|display|window)\b"
            r"|\b(?:what|which|where).*\b(?:my screen|this window|screen right now)\b"
            r"|\b(?:what do you see|what can you see|what am i looking at|describe what you see)$"
            r"|\bscreen (?:la|paaru|parthu|paathu)\b|திரையில்",
            command,
        )
    )


def fast_reasoning(text, attachment):
    return (
        not attachment
        and len(text) < 500
        and not re.search(
            r"\b(?:debug|analy[sz]e|prove|compare|complex|reason carefully|step by step|in detail|architecture)\b",
            text,
            re.I,
        )
    )


def capture_primary(window):
    window.hide()
    try:
        time.sleep(0.35)
        image = ImageGrab.grab(all_screens=False).convert("RGB")
    finally:
        window.show()
    for size, quality in [(1600, 88), (1280, 78), (1024, 65)]:
        image.thumbnail((size, size))
        data = io.BytesIO()
        image.save(data, "JPEG", quality=quality)
        if data.tell() < 700_000:
            return "data:image/jpeg;base64," + base64.b64encode(data.getvalue()).decode(
                "ascii"
            )
    raise ValueError("Screen image is too large. Try a smaller display resolution.")

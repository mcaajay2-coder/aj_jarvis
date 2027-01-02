"""Local conversation archive and Windows hotkeys for the shared Jarvis window."""

import ctypes
import json
import os
import re
from ctypes import wintypes

import win32crypt
from pywintypes import error as VaultError
from bridge.openskydive_bridge.redact import Redactor


def protect(question, answer, route):
    scrub = Redactor.from_env(os.environ).scrub
    def clean(value):
        return scrub(re.sub(r"(?i)\b(?:gsk_|sk-or-|nvapi-|sk_)[\w.-]+", "[redacted]", value))
    data = json.dumps([clean(question), clean(answer), route], ensure_ascii=False)
    return win32crypt.CryptProtectData(data.encode("utf-8"), "Jarvis chat", None, None, None, 1)


def last_exchanges(db, since, most):
    """The newest (question, answer) pairs saved after ``since`` in milliseconds, the oldest first."""
    found = []
    for (payload,) in db.execute("SELECT payload FROM chats WHERE stamp > ? ORDER BY id DESC LIMIT ?", (since, most)):
        try:
            question, answer, _ = json.loads(win32crypt.CryptUnprotectData(payload, None, None, None, 1)[1])
        except (VaultError, ValueError, TypeError):
            continue
        found.append((question, answer))
    return found[::-1]


def archive_rows(db, data):
    rows = []
    for stamp, payload in db.execute("SELECT stamp,payload FROM chats ORDER BY id DESC LIMIT 100"):
        try:
            raw = win32crypt.CryptUnprotectData(payload, None, None, None, 1)[1]
            question, answer, route = json.loads(raw)
        except (VaultError, ValueError, TypeError):
            continue
        rows.append(dict(at=stamp, question=question, answer=answer, route=route))
    # Read existing task records in place. Private sessions excluded by the
    # desktop engine stay excluded. Never import records into model context.
    for path in (data / "Overlay").glob("*/history.jsonl"):
        try:
            if not path.resolve().is_relative_to((data / "Overlay").resolve()):
                continue
            with path.open("rb") as stream:
                stream.seek(max(0, path.stat().st_size - 512000))
                lines = stream.read(512000).splitlines()[-100:]
        except OSError:
            continue
        for line in lines:
            try:
                task = json.loads(line)
                if task.get("private") or task.get("privateMode"):
                    continue
                rows.append(dict(at=int(task["atMs"]), question=str(task["request"])[:24000],
                                 answer=str(task["summary"])[:24000], route="Desktop · " + str(task["outcome"])))
            except (AttributeError, KeyError, ValueError, TypeError, OverflowError):
                continue
    return sorted(rows, key=lambda row: row["at"], reverse=True)[:100]


def shortcuts(window, stop):
    user = ctypes.windll.user32
    # Register only when available. Never intercept an existing owner.
    combos = [(1, 1, "Alt + Space"), (2, 6, "Ctrl + Shift + Space")]
    held = {}
    msg = wintypes.MSG()
    try:
        while not stop.is_set():
            for ident, flags, label in combos:
                if ident not in held and user.RegisterHotKey(None, ident, flags | 0x4000, 32):
                    held[ident] = label
                    window.evaluate_js("window.jarvisShortcut=" + json.dumps(next(iter(held.values()))))
            for _ in range(50):
                if stop.wait(.04):
                    return
                if user.PeekMessageW(ctypes.byref(msg), None, 0x312, 0x312, 1):
                    if msg.wParam in held:
                        window.evaluate_js("window.toggleJarvis && window.toggleJarvis()")
    finally:
        for ident in held:
            user.UnregisterHotKey(None, ident)

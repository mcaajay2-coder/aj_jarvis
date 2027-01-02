"""The floating assistant's bar: open it and give it words, as the person would, without the keyboard or the mouse."""

import os
import subprocess
import threading
import time
from pathlib import Path

import win32gui
import win32process

from jarvis import providers

BUTTON, BOX, CLICK, VALUE = 50000, 50004, 10000, 10002


class Away(Exception):
    """The bar did not take the words. Nothing was started."""


def open_bar(exe, home, within=8.0):
    """Starting the engine again makes the running one open its bar, and the new one ends."""
    env = os.environ.copy()
    for provider in providers.CATALOG.values():
        if provider.get("keyVariable"):
            env.pop(provider["keyVariable"], None)
    env["OPENSKYDIVE_HOME"] = str(home)
    second = subprocess.Popen([str(exe)], env=env, cwd=Path(exe).parent)
    try:
        second.wait(within)
    except subprocess.TimeoutExpired:
        second.terminate()  # the one before it has ended, and this one came without its key
        raise Away("The floating assistant did not open.") from None


def window(pid):
    found = []

    def look(handle, _):
        if win32gui.IsWindowVisible(handle) and win32gui.GetWindowText(handle) == "openSkydive" and win32process.GetWindowThreadProcessId(handle)[1] == pid:
            found.append(handle)
    win32gui.EnumWindows(look, None)
    return found[0] if found else None


class Bar:
    def __init__(self, pid):
        import comtypes.client
        comtypes.client.GetModule("UIAutomationCore.dll")
        import comtypes.gen.UIAutomationClient as uia
        self._pid, self._uia = pid, uia
        self._client = comtypes.client.CreateObject(uia.CUIAutomation, interface=uia.IUIAutomation)

    def _find(self, kind, look=""):
        handle = window(self._pid)
        if not handle:
            return None
        match = self._client.CreatePropertyCondition(30003, kind)
        if look:
            match = self._client.CreateAndCondition(match, self._client.CreatePropertyCondition(30012, look))
        return self._client.ElementFromHandle(handle).FindFirst(4, match) or None

    def box(self):
        return self._find(BOX)

    def read(self, box):
        return box.GetCurrentPattern(VALUE).QueryInterface(self._uia.IUIAutomationValuePattern).CurrentValue

    def write(self, box, words):
        box.GetCurrentPattern(VALUE).QueryInterface(self._uia.IUIAutomationValuePattern).SetValue(words)

    def run(self):
        button = self._find(BUTTON, "btn primary run")  # its name changes with the mode and the language
        if not button or not button.CurrentIsEnabled:
            return False
        button.GetCurrentPattern(CLICK).QueryInterface(self._uia.IUIAutomationInvokePattern).Invoke()
        return True


def give(bar, words, within=5.0, wait=time.sleep):
    """Put the words in the bar's box and run them. Words the person left there stay. While a task runs, they go to that task."""
    until = time.monotonic() + within

    def soon(ask):
        while not (answer := ask()) and time.monotonic() < until:
            wait(0.1)
        return answer
    if not (box := soon(bar.box)):
        raise Away("The floating assistant's bar did not open.")
    if bar.read(box).strip():
        raise Away("There are words in the floating assistant's box. Run or clear them first.")
    bar.write(box, words)
    if not soon(lambda: bar.read(box) == words and bar.run()):
        if bar.read(box) == words:
            bar.write(box, "")
        raise Away("The floating assistant is busy. Wait for its task or stop it, then say it again.")


def ask(pid, words):
    """``give`` on a thread of its own, since COM keeps to one thread."""
    failed = []

    def work():
        import pythoncom
        pythoncom.CoInitialize()
        try:
            give(Bar(pid), words)
        except Away as error:
            failed.append(error)
        except Exception:  # noqa: BLE001 - a COM error says nothing to the person
            failed.append(Away("The floating assistant's bar could not be read."))
        finally:
            pythoncom.CoUninitialize()
    thread = threading.Thread(target=work, name="floating", daemon=True)
    thread.start()
    thread.join(20)
    if thread.is_alive():
        raise Away("The floating assistant did not answer.")
    if failed:
        raise failed[0]

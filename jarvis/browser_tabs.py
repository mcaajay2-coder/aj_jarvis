"""Close and switch browser tabs through Windows UI Automation. Tab titles stay on this PC."""

import os
import re
import time

import psutil
import win32gui
import win32process

from jarvis import windows_control

BROWSERS = {"chrome.exe": "Chrome", "msedge.exe": "Edge", "brave.exe": "Brave"}
GENERIC = {"browser", "the browser", "web browser", "my browser"}


def front_browser(name=""):
    """The (window, exe) of the topmost browser window, or of the named browser. Open windows come before minimized ones."""
    wanted = name.casefold().removeprefix("google ").removeprefix("microsoft ").strip()
    found = []
    hwnd = win32gui.GetWindow(win32gui.GetDesktopWindow(), 5)
    while hwnd:
        try:
            if win32gui.IsWindowVisible(hwnd) and win32gui.GetWindowText(hwnd):
                pid = win32process.GetWindowThreadProcessId(hwnd)[1]
                exe = psutil.Process(pid).name().casefold() if pid != os.getpid() else ""
                if exe in BROWSERS and (not wanted or wanted in GENERIC or BROWSERS[exe].casefold() == wanted) \
                        and windows_control._matches(hwnd, exe):
                    found.append((bool(win32gui.IsIconic(hwnd)), len(found), hwnd, exe))
        except (win32gui.error, psutil.Error):
            pass
        hwnd = win32gui.GetWindow(hwnd, 2)
    return min(found)[2:] if found else None


class Strip:
    """The tab strip of one browser window. The web page is never searched, so a page cannot pose as a tab."""

    def __init__(self, hwnd):
        import comtypes.client
        try:
            from comtypes.gen import UIAutomationClient as uia
        except ImportError:
            uia = comtypes.client.GetModule("UIAutomationCore.dll")
        self._uia = uia
        self._client = comtypes.client.CreateObject(uia.CUIAutomation, interface=uia.IUIAutomation)
        self._walker = self._client.ControlViewWalker
        self._root = self._client.ElementFromHandle(hwnd)

    def _find(self, element, depth=0):
        if depth > 14 or element.CurrentControlType == 50030:  # Document
            return None
        if element.CurrentControlType == 50018:
            return element
        child = self._walker.GetFirstChildElement(element)
        while child:
            if strip := self._find(child, depth + 1):
                return strip
            child = self._walker.GetNextSiblingElement(child)
        return None

    def tabs(self):
        """(title, selected, element) for each tab, in order."""
        strip = self._find(self._root)
        if not strip:
            return []
        found = strip.FindAll(4, self._client.CreatePropertyCondition(30003, 50019))
        items = [found.GetElement(i) for i in range(found.Length)]
        return [(item.CurrentName or "", bool(item.GetCurrentPropertyValue(30079)), item) for item in items]

    def close(self, tab):
        buttons = tab.FindAll(4, self._client.CreatePropertyCondition(30003, 50000))
        for i in reversed(range(buttons.Length)):
            button = buttons.GetElement(i)
            if button.CurrentClassName == "TabCloseButton":
                button.GetCurrentPattern(10000).QueryInterface(self._uia.IUIAutomationInvokePattern).Invoke()
                return True
        return False

    def select(self, tab):
        tab.GetCurrentPattern(10010).QueryInterface(self._uia.IUIAutomationSelectionItemPattern).Select()


def pick(tabs, target):
    """Indexes of the tabs meant by current, all, others, or words of a title."""
    words = " ".join(target.casefold().split())
    current = [i for i, tab in enumerate(tabs) if tab[1]]
    if words in {"", "current", "this", "active"}:
        return current[:1]
    if words == "all":
        return list(range(len(tabs)))
    if words in {"others", "other"}:
        return [i for i in range(len(tabs)) if i not in current]
    return [i for i, tab in enumerate(tabs) if words in tab[0].casefold()]


def _label(title):
    return re.sub(r" [-–] (?:Audio playing|Audio muted|Memory usage).*$", "", title)[:70]


def close(target, strip, browser, confirm):
    """(done, sentence). One tab closes at once, as the browser can reopen it. More than one asks first."""
    tabs = strip.tabs()
    if not tabs:
        return False, f"Could not read the {browser} tabs."
    chosen = pick(tabs, target)
    if not chosen:
        return False, f"No {browser} tab matches “{target[:60]}”."
    if len(chosen) > 1:
        names = "\n".join("• " + _label(tabs[i][0]) for i in chosen[:12])
        more = f"\n…and {len(chosen) - 12} more" if len(chosen) > 12 else ""
        if not confirm(f"Close {len(chosen)} {browser} tabs?", names + more):
            return False, "Cancelled. No tab was closed."
    closed = 0
    for i in chosen:
        try:
            closed += strip.close(tabs[i][2])
        except Exception as error:  # noqa: BLE001 - comtypes raises its own error when a tab went by itself
            if type(error).__name__ not in {"COMError", "ValueError"}:
                raise
        time.sleep(0.04)
    if not closed:
        return False, f"{browser} did not close the tab."
    if len(chosen) == 1:
        return True, f"Closed “{_label(tabs[chosen[0]][0])}”."
    return closed == len(chosen), f"Closed {closed} of {len(chosen)} {browser} tabs."


def switch(target, strip, browser):
    tabs = strip.tabs()
    if not tabs:
        return False, f"Could not read the {browser} tabs."
    words = target.casefold().strip()
    now = next((i for i, tab in enumerate(tabs) if tab[1]), 0)
    if words in {"next", "previous"}:
        index = (now + (1 if words == "next" else -1)) % len(tabs)
    elif words == "last":
        index = len(tabs) - 1
    elif words.isdecimal():
        index = int(words) - 1
    else:
        index = next(iter(pick(tabs, words)), -1)
    if not 0 <= index < len(tabs):
        return False, f"No {browser} tab matches “{target[:60]}”."
    strip.select(tabs[index][2])
    return True, f"Showing “{_label(tabs[index][0])}”."


def run(action, target, browser, confirm):
    """(done, sentence) for closing or switching tabs in the browser the person was using."""
    import comtypes
    found = front_browser(browser)
    if not found:
        return False, f"No open {browser.title() if browser and browser.casefold() not in GENERIC else 'Chrome, Edge or Brave'} window."
    hwnd, exe = found
    try:
        comtypes.CoInitialize()
        entered = True
    except OSError:
        entered = False
    try:
        strip = Strip(hwnd)
        if action == "close":
            return close(target, strip, BROWSERS[exe], confirm)
        return switch(target, strip, BROWSERS[exe])
    except (comtypes.COMError, ValueError):
        return False, f"{BROWSERS[exe]} stopped answering. Check its tabs."
    finally:
        strip = None
        if entered:
            comtypes.CoUninitialize()

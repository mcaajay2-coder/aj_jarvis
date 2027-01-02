"""Send one WhatsApp message through Windows UI Automation, without a model or screenshots. Nothing is read but names, the title of the chat and its message box."""

import os
import re
import time

import win32gui

from jarvis import hearing, teams, windows_control
from jarvis.teams import Stopped, Unsure, wait_for

LABEL = "WhatsApp"
EXECUTABLE = windows_control.APPS[LABEL][1]
# The message box is named after the chat it belongs to. That name decides whether the right chat is open.
BOX = re.compile(r"Type (?:a message )?to (?:group )?(.+)", re.S)
# A row starts with the name and the time of the last message, which ends the name.
ROW = re.compile(r"(.+?) (?:\d{1,2}:\d\d(?: ?[ap]m)?|Yesterday|(?:Mon|Tues|Wednes|Thurs|Fri|Satur|Sun)day|\d{1,2}[/.-]\d{1,2}[/.-]\d{2,4})(?= |$)", re.I | re.S)
ENTER = 0x0D


def name_in(row):
    found = ROW.match(" ".join(row.split()))
    return found[1] if found else ""


class Window(teams.Window):
    """The accessible parts of the WhatsApp window. Its page appears dozens of times in the tree, so everything is read below the first copy."""
    app = LABEL

    def __init__(self, hwnd):
        super().__init__(hwnd)
        self._outer, self._inner = self._root, 0

    def page(self):
        """True once the page is there, with its search box."""
        page = self._outer.FindFirst(4, self._client.CreatePropertyCondition(30011, "RootWebArea"))
        if not page:
            return False
        self._root = page
        box = self._search()
        if box:
            # The page has a window of its own, which is the one in front when WhatsApp is.
            self._inner = win32gui.GetAncestor(box.GetRuntimeId()[1], 2)
        return bool(box)

    def _all(self, kind, name=None):
        import comtypes
        for _ in range(4):
            try:
                return super()._all(kind, name)
            except comtypes.COMError:  # the page changed while it was read
                time.sleep(0.08)
        return []

    def _search(self):
        return next((box for box in self._all(50004) if not BOX.match(box.CachedName or "")), None)

    def compose(self):
        boxes = [box for box in self._all(50004) if BOX.match(box.CachedName or "")]
        return boxes[0] if len(boxes) == 1 else None

    def title(self):
        """The name of the open chat, or "" when none is open."""
        box = self.compose()
        return " ".join(BOX.match(box.CachedName)[1].split()) if box else ""

    def text(self, box):
        value = box.GetCurrentPattern(10002).QueryInterface(self._uia.IUIAutomationValuePattern).CurrentValue
        return " ".join((value or "").replace("\u200b", "").replace("\ufeff", "").split())

    def find(self, words):
        """Write into the search box. An empty search shows all chats again."""
        self._search().GetCurrentPattern(10002).QueryInterface(self._uia.IUIAutomationValuePattern).SetValue(words)

    def rows(self):
        return [(row.CachedName or "", row) for row in self._all(50029)]

    def names(self):
        return list(dict.fromkeys(name for row, _ in self.rows() if (name := name_in(row))))

    def in_front(self):
        front = win32gui.GetForegroundWindow()
        return bool(front) and win32gui.GetAncestor(front, 2) in {self.hwnd, self._inner}

    def activate(self):
        if not self.in_front():
            windows_control._activate(self.hwnd, win32gui.GetForegroundWindow())
            if not wait_for(self.in_front, 0.6):
                os.startfile("shell:AppsFolder\\" + windows_control.APPS[LABEL][0])
                wait_for(self.in_front, 3)

    def open_row(self, row, name):
        """Put the keyboard on this row and press Enter. Only the group inside a row takes the key."""
        cells = row.FindAll(4, self._client.CreateAndCondition(
            self._client.CreatePropertyCondition(30009, True), self._client.CreatePropertyCondition(30003, 50026)))
        if not cells.Length:
            return
        cell = cells.GetElement(0)

        def there():
            cell.SetFocus()
            return self.in_front() and bool(self._client.CompareElements(self._client.GetFocusedElement(), cell))
        if wait_for(there, 1):
            teams.press(ENTER)


def rows_for(rows, person):
    """The rows with exactly this name, else those whose name starts with it."""
    wanted, named, outer = teams._plain(person), [], None
    for text, row in rows:
        name = name_in(text)
        if name:
            named.append((teams._plain(name), name, row))
        elif teams._plain(text) == wanted:
            # A contact without a chat has no time in its row. The name then stands in a cell of its own, inside the row before it.
            named.append((wanted, text, outer or row))
        outer = row if teams._plain(text).startswith(wanted + " ") else outer
    return [pair[1:] for pair in named if pair[0] == wanted] or [pair[1:] for pair in named if pair[0].startswith(wanted + " ")]


def deliver(window, person, body, typing=teams.type_text):
    """Open this person's chat, type, read it back, and only then press Send."""
    open_chat(window, person)
    return teams.write(window, person, body, typing, lambda: teams.same_name(window.title(), person))


def open_chat(window, person):
    """Open exactly this person's chat. Raises Unsure when only another name fits."""
    window.activate()
    if not teams.same_name(window.title(), person):
        window.find(person)
        found = wait_for(lambda: rows_for(window.rows(), person), 2.5)
        if not found:
            # Speech writes a name by its sound, so look for the chat that sounds like it.
            window.find("")
            wait_for(window.names, 2)
            close = hearing.sounds_like(person, window.names())
            if not close:
                raise Stopped(f"I found no WhatsApp chat named “{person}”. Say the name as it is in WhatsApp. Nothing was sent.")
            raise Unsure(close, LABEL)
        name, row = found[0]
        if len({teams._plain(other) for other, _ in found}) > 1:
            raise Stopped("WhatsApp has several chats that start with “" + person + "”: " + ", ".join(dict.fromkeys(other for other, _ in found[:4]))
                          + ". Say the full name. Nothing was sent.")
        if not teams.same_name(name, person):
            raise Unsure(name, LABEL)
        window.open_row(row, name)
        if not wait_for(lambda: teams.same_name(window.title(), person), 4):
            raise Stopped(f"WhatsApp did not open the chat with “{person}”. Nothing was sent.")
        window.find("")


def _deliver_on_com_thread(person, body):
    return deliver(_window(), person, body)


def _open_on_com_thread(person):
    open_chat(_window(), person)


def _window():
    hwnd = windows_control.visible_window(EXECUTABLE)
    if not hwnd:
        os.startfile("shell:AppsFolder\\" + windows_control.APPS[LABEL][0])
        hwnd = wait_for(lambda: windows_control.visible_window(EXECUTABLE), 10)
    if not hwnd:
        raise Stopped("WhatsApp did not open a window. Nothing was sent.")
    window = Window(hwnd)
    if not wait_for(window.page, 12):
        raise Stopped("WhatsApp is not ready. Check that you are signed in. Nothing was sent.")
    return window

"""Send one Teams chat message through Windows UI Automation, without a model or screenshots. The writing part also serves WhatsApp."""

import ctypes
import re
import time
from ctypes import wintypes

import win32gui

from jarvis import hearing, windows_control

EXECUTABLE = "ms-teams.exe"
LIMIT = 1000
PLACEHOLDER = "Type a message"
TITLE = re.compile(r"(?:\(\d+\) )?Chat \| (.+) \| Microsoft Teams")
ROW = re.compile(r"(?:Unread(?: messages?)? )?(?:Group chat|Chat) (.+)", re.I | re.S)
_TEAMS = r"(?:(?:microsoft |ms )?teams|whats ?app)"
_JOIN = r"(?:\s*,\s*|\s+)(?:(?:and|then)\s+)*"
PATTERNS = [
    rf"(?:(?:open|launch|start|switch to|go to) {_TEAMS}(?: app)?{_JOIN})(?:(?:go to|open|find|select) )?"
    rf"(?:the )?(?:chat (?:with|of) )?(?P<to>.+?)(?:'s)?(?: chat)?{_JOIN}send (?:a )?(?:message )?(?P<body>.+)",
    rf"(?:(?:open|launch|start|switch to|go to) {_TEAMS}(?: app)?{_JOIN})send (?P<body>.+) to (?P<to>.+)",
    rf"send (?:a )?(?:{_TEAMS} )?message to (?P<to>.+?) (?:on|in|via) {_TEAMS}\s*(?::|,|saying)\s*(?P<body>.+)",
    rf"send (?P<body>.+) to (?P<to>.+?) (?:on|in|via) {_TEAMS}",
    rf"{_TEAMS} ?la (?P<to>.+?) ?(?:kku|ku|க்கு) (?P<body>.+?) (?:anuppu|send pannu|message pannu|அனுப்பு)(?:nga|ங்க)?",
]
# Leave anything that asks for less, or more, than sending one message to the desktop agent.
HOLD = re.compile(r"\b(?:stop before|before sending|don'?t send|do not send|without sending|draft|attach)\b", re.I)


class Stopped(Exception):
    """Nothing was sent, for the reason in the message."""


class Unsure(Stopped):
    """Nothing was sent: the chat that fits best has another name than the one asked for."""

    def __init__(self, name, app):
        super().__init__(f"The closest {app} chat is “{name}”. Nothing was sent.")
        self.name = name


def parse(text):
    """The (person, message, app) of a request to send one message, else None."""
    words = " ".join(text.split())
    words = re.sub(r"^(?:(?:hey )?(?:aj )?jarvis[ ,]+)?(?:(?:can|could|would) you )?(?:please )?", "", words, flags=re.I)
    if HOLD.search(words):
        return None
    # The second form is the stricter reading of "open Teams and send hi to X".
    for pattern in (PATTERNS[1], PATTERNS[0], *PATTERNS[2:]):
        if match := re.fullmatch(pattern, words, re.I):
            person = re.sub(r"(?:'s)? chat$", "", match["to"].strip(" .\"“”"), flags=re.I)
            body = match["body"].strip()
            if len(body) > 1 and body[0] + body[-1] in {'""', "“”", "''"}:
                body = body[1:-1].strip()
            if person and body and body.casefold() not in {"message", "a message"} and len(person) <= 100:
                return person, body, "WhatsApp" if re.search(r"whats ?app", words[:match.start("body")] + words[match.end("body"):], re.I) else "Teams"
    return None


def _plain(name):
    return " ".join(name.casefold().removesuffix(" (you)").split())


def same_name(name, person):
    return bool(name) and _plain(name) == _plain(person)


def chat_name(title):
    """The name of the open chat in a Teams window title, or ""."""
    match = TITLE.fullmatch(title)
    return match[1] if match else ""


def same_person(title, person):
    """Whether the open chat in this window title is exactly the requested one."""
    return same_name(chat_name(title), person)


def nearest_row(names, person):
    """The index of the chat row whose first words sound like the name, else None. Where a name ends in a row is not marked."""
    starts = {}
    for i, name in enumerate(names):
        if row := ROW.match(" ".join(name.split())):
            words = row[1].split()
            for count in range(1, min(5, len(words)) + 1):
                starts.setdefault(" ".join(words[:count]), i)
    close = hearing.sounds_like(person, starts)
    return starts[close] if close else None


def matching_rows(names, person):
    """Indexes of chat rows that start with the name. A row also holds its last message, so the title decides."""
    wanted = re.compile(re.escape(" ".join(person.split())) + r"(?!\w)", re.I)
    return [i for i, name in enumerate(names)
            if (row := ROW.match(" ".join(name.split()))) and wanted.match(row[1])]


def wait_for(check, seconds):
    deadline = time.monotonic() + seconds
    while True:
        if value := check():
            return value
        if time.monotonic() >= deadline:
            return None
        time.sleep(0.04)


class Window:
    """The accessible parts of one Teams window. Created and used on a single COM thread."""
    app = "Teams"

    def __init__(self, hwnd):
        import comtypes.client
        try:
            from comtypes.gen import UIAutomationClient as uia
        except ImportError:
            uia = comtypes.client.GetModule("UIAutomationCore.dll")
        self.hwnd, self._uia = hwnd, uia
        self._client = comtypes.client.CreateObject(uia.CUIAutomation, interface=uia.IUIAutomation)
        self._root = self._client.ElementFromHandle(hwnd)

    def _all(self, kind, name=None):
        condition = self._client.CreatePropertyCondition(30003, kind)
        if name:
            condition = self._client.CreateAndCondition(
                condition, self._client.CreatePropertyCondition(30005, name))
        cache = self._client.CreateCacheRequest()
        for prop in (30005, 30011):  # Name, AutomationId
            cache.AddProperty(prop)
        found = self._root.FindAllBuildCache(4, condition, cache)
        return [found.GetElement(i) for i in range(found.Length)]

    def title(self):
        return win32gui.GetWindowText(self.hwnd)

    def rows(self):
        return [(row.CachedName or "", row) for row in self._all(50024)]

    def show_chats(self):
        for button in self._all(50000, "Chat")[:1]:
            button.GetCurrentPattern(10018).QueryInterface(
                self._uia.IUIAutomationLegacyIAccessiblePattern).DoDefaultAction()

    def select(self, row):
        row.GetCurrentPattern(10010).QueryInterface(self._uia.IUIAutomationSelectionItemPattern).Select()

    def compose(self):
        boxes = [box for box in self._all(50004) if (box.CachedAutomationId or "").startswith("new-message-")]
        return boxes[0] if len(boxes) == 1 else None

    def text(self, box):
        value = box.GetCurrentPattern(10002).QueryInterface(self._uia.IUIAutomationValuePattern).CurrentValue
        value = " ".join((value or "").replace("\u200b", "").replace("\ufeff", "").split())
        return "" if value == PLACEHOLDER else value

    def in_front(self):
        return win32gui.GetForegroundWindow() == self.hwnd

    def focus(self, box):
        box.SetFocus()

    def ready(self, box):
        """Whether keys typed now would land in this box."""
        return self.in_front() and bool(
            self._client.CompareElements(self._client.GetFocusedElement(), box))

    def activate(self):
        windows_control._activate(self.hwnd, win32gui.GetForegroundWindow())

    def send(self):
        buttons = self._all(50000, "Send")
        if len(buttons) != 1:
            raise Stopped("The Send button was not found. Your message is in the box, unsent.")
        buttons[0].GetCurrentPattern(10000).QueryInterface(self._uia.IUIAutomationInvokePattern).Invoke()


class _Key(ctypes.Structure):
    _fields_ = [("vk", wintypes.WORD), ("scan", wintypes.WORD), ("flags", wintypes.DWORD),
                ("time", wintypes.DWORD), ("extra", ctypes.c_size_t)]


class _Payload(ctypes.Union):
    _fields_ = [("key", _Key), ("size", ctypes.c_byte * (32 if ctypes.sizeof(ctypes.c_void_p) == 8 else 24))]


class _Input(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("payload", _Payload)]


def press(key):
    user = ctypes.windll.user32
    user.keybd_event(key, 0, 0, 0)
    user.keybd_event(key, 0, 2, 0)


def type_text(text):
    """Type literal characters in one batch, so no other input lands between them. Never presses Enter."""
    user = ctypes.windll.user32
    if any(user.GetAsyncKeyState(key) & 0x8000 for key in (0x10, 0x11, 0x12, 0x5B, 0x5C)):
        raise Stopped("Release Ctrl, Alt, Shift and the Windows key, then try again. Nothing was sent.")
    raw = text.encode("utf-16-le")
    units = [int.from_bytes(raw[i:i + 2], "little") for i in range(0, len(raw), 2)]
    events = (_Input * (2 * len(units)))()
    for i, unit in enumerate(units):
        for j, flags in enumerate((0x4, 0x6)):  # KEYEVENTF_UNICODE, then with KEYEVENTF_KEYUP
            events[2 * i + j].type = 1
            events[2 * i + j].payload.key = _Key(0, unit, flags, 0, 0)
    if user.SendInput(len(events), events, ctypes.sizeof(_Input)) != len(events):
        raise Stopped("Windows refused part of the typing. Check the message box. Nothing was sent.")


def deliver(window, person, body, typing=type_text):
    """Open exactly this person's chat, type, read it back, and only then press Send."""
    open_chat(window, person)
    return write(window, person, body, typing, lambda: same_person(window.title(), person))


def open_chat(window, person):
    """Open exactly this person's chat. Raises Unsure when the one that opened has another name."""
    # Only once: if the person moves to another app after this, stop instead of taking the focus back.
    window.activate()
    if not same_person(window.title(), person):
        rows = wait_for(window.rows, 6)
        if not rows:
            window.show_chats()
            rows = wait_for(window.rows, 5)
        found = matching_rows([name for name, _ in rows or []], person)
        if not found and (close := nearest_row([name for name, _ in rows or []], person)) is not None:
            found = [close]
        if not found:
            raise Stopped(f"“{person}” is not in the Teams chat list. Open that chat once, then try again. Nothing was sent.")
        if len(found) > 1:
            raise Stopped(f"{len(found)} Teams chats start with “{person}”. Use the full name. Nothing was sent.")
        before, row = chat_name(window.title()), " ".join(rows[found[0]][0].split())
        window.select(rows[found[0]][1])

        def opened():
            name = chat_name(window.title())
            return name and (same_name(name, person) or name != before or _plain(name) in row.casefold())
        if not wait_for(opened, 6):
            raise Stopped(f"Teams did not open the chat with “{person}”. Nothing was sent.")
        # The title can name the old chat for a moment, and the row that was opened decides whom it may name.
        if not wait_for(lambda: same_person(window.title(), person), 0.5):
            raise Unsure(chat_name(window.title()).removesuffix(" (You)"), window.app)


def write(window, person, body, typing, same):
    """Type into the open chat, read it back, and only then press Send. ``same`` says whether the right chat is still open."""
    app = getattr(window, "app", "Teams")
    box = wait_for(window.compose, 6)
    if not box:
        raise Stopped(f"The {app} message box was not found. Nothing was sent.")
    if window.text(box):
        raise Stopped("That chat already has an unsent draft. Send or clear it first. Nothing was sent.")

    def focused():
        if not window.in_front():
            return False
        window.focus(box)
        return window.ready(box)
    if not wait_for(focused, 1.5):
        raise Stopped(f"{app} did not get the keyboard. Select {app}, then try again. Nothing was sent.")
    if not same():
        raise Stopped("The open chat changed. Nothing was sent.")
    typing(body)
    if not wait_for(lambda: window.text(box) == body, 3):
        raise Stopped(f"The {app} box does not match your message. Check it there. Nothing was sent.")
    # The person may have switched chats or typed since the check, so look once more right before Send.
    if not (window.ready(box) and same() and window.text(box) == body):
        raise Stopped(f"{app} changed while typing. Check the message there. Nothing was sent.")
    window.send()

    def emptied():
        current = window.compose()
        return current is not None and not window.text(current)
    if not wait_for(emptied, 4):
        return f"Pressed Send in {app}, but could not confirm it left the box. Check {person}'s chat."
    return f"Sent to {person} on {app}: {body}"


def _deliver_on_com_thread(person, body):
    return deliver(_window(), person, body)


def _open_on_com_thread(person):
    open_chat(_window(), person)


def _window():
    hwnd = windows_control.visible_window(EXECUTABLE)
    if not hwnd:
        raise Stopped("Teams did not open a window. Nothing was sent.")
    return Window(hwnd)


def send(app, person, body, workspace):
    """Send one message to exactly this person. The answer says what happened. Raises Unsure when only a similar name was found."""
    body = " ".join(body.split())
    if len(body) > LIMIT:
        return f"Use a message under {LIMIT} characters. Nothing was sent."
    return _with_app(app, workspace, "_deliver_on_com_thread", person, body)


def find(app, person, workspace):
    """Open the chat that fits the name and return (its name, ""), or ("", why not). Nothing is typed into it."""
    try:
        trouble = _with_app(app, workspace, "_open_on_com_thread", person)
    except Unsure as close:
        return close.name, ""
    return ("", trouble) if trouble else (person, "")


def _with_app(app, workspace, work, *args):
    import comtypes
    from jarvis import whatsapp
    if app == "Teams" and not windows_control.visible_window(EXECUTABLE):
        windows_control.launch("Teams", workspace)
    try:
        comtypes.CoInitialize()
        entered = True
    except OSError:  # This thread already runs COM in its other mode, which works too.
        entered = False
    try:
        return (getattr(whatsapp, work) if app == "WhatsApp" else globals()[work])(*args)
    except Unsure:
        raise
    except Stopped as stop:
        return str(stop)
    except (comtypes.COMError, AttributeError, OSError, ValueError, win32gui.error):
        # A control vanished mid-step, or the app stopped answering. Do not guess and do not retry.
        return f"{app} stopped responding to Windows accessibility. Check the chat before trying again."
    finally:
        if entered:
            comtypes.CoUninitialize()

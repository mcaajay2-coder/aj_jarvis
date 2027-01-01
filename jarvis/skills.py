"""What Jarvis can do on Windows by itself. A plan names one of these skills; it can never supply a command."""

import difflib
import os
import re
import threading
import time
from pathlib import Path
from urllib.parse import quote_plus

import win32api
import win32con
import win32gui
import win32process
from bridge.openskydive_bridge.commands.websites import SITES
from bridge.openskydive_bridge.computer_appearance import appearance_control

from jarvis import browser_tabs, quick, teams, windows_control

PAGES = {
    "home": "", "display": "display", "night light": "nightlight", "sound": "sound", "notifications": "notifications",
    "power": "powersleep", "battery": "batterysaver", "storage": "storagesense", "multitasking": "multitasking",
    "about": "about", "bluetooth": "bluetooth", "printers": "printers", "mouse": "mousetouchpad", "touchpad": "devices-touchpad",
    "keyboard": "typing", "wifi": "network-wifi", "network": "network", "vpn": "network-vpn", "hotspot": "network-mobilehotspot",
    "airplane mode": "network-airplanemode", "proxy": "network-proxy", "personalization": "personalization",
    "background": "personalization-background", "wallpaper": "personalization-background", "colors": "colors", "themes": "themes",
    "lock screen": "lockscreen", "taskbar": "taskbar", "start menu": "personalization-start", "fonts": "fonts",
    "installed apps": "appsfeatures", "default apps": "defaultapps", "startup apps": "startupapps", "accounts": "yourinfo",
    "sign-in options": "signinoptions", "date and time": "dateandtime", "language": "regionlanguage", "speech": "speech",
    "accessibility": "easeofaccess", "microphone": "privacy-microphone", "camera": "privacy-webcam", "privacy": "privacy",
    "location": "privacy-location", "windows update": "windowsupdate", "recovery": "recovery", "troubleshoot": "troubleshoot",
}
KEYS = {"play_pause": 0xB3, "next": 0xB0, "previous": 0xB1, "stop": 0xB2}
FOLDERS = {"downloads", "documents", "pictures", "desktop", "music", "videos"}
# Each skill with the words the planner is told. target and value are plain text, checked again here.
SKILLS = {
    "open_app": "target: installed Windows app name",
    "close_app": "target: app name, or browser for the one in use",
    "close_tabs": "browser tabs, never close_app. target: current, all, others, or words of the tab title such as youtube; value: browser name if the user named one",
    "switch_tab": "target: tab number, next, previous, last, or words of the title; value: browser name if named",
    "open_site": "target: site name or domain the user said",
    "look_up": "finds current facts and news online and answers here. target: English search words with full names, and the year if it helps",
    "web_search": "opens a results page in the browser, only when the user asks for a browser, Google or a site. target: words to find; value: site name, or empty for Google",
    "play_youtube": "target: song or video to find and play in the browser",
    "theme": "target: dark or light",
    "settings": "target: one of " + ", ".join(PAGES),
    "volume": "target: 0-100, up, down, mute or unmute",
    "brightness": "target: 0-100, up or down",
    "media": "target: play_pause, next, previous or stop",
    "window": "target: show_desktop, minimize, maximize, left or right",
    "folder": "target: " + ", ".join(sorted(FOLDERS)),
    "lock_screen": "",
    "screenshot": "opens the Windows snipping bar",
    "system_info": "target: battery, disk space, uptime, system status or time",
    "teams_message": "target: full name of the person; value: exact message",
    "create_note": "target: file name ending in .txt or .md; value: text",
    "desktop_task": "target: full instruction. Slow. Only for clicking inside an app when no other skill fits",
}


# How a skill that answers with a sentence says that it did its work. Any other sentence is a failure.
DONE = {
    "open_app": r"(?:Opened|Switched to|Asked Windows|\w[\w ]* is open)", "close_app": r"(?:Closed the|.+ received the close request)",
    "volume": r"(?:Volume is|Muted|Unmuted)", "brightness": r"Brightness is", "teams_message": r"Sent to ",
    "desktop_task": r"Started in ", "play_youtube": r"Opened the first", "system_info": r"(?!No battery)", "folder": r"Asked Windows",
}
TITLES = {
    "open_app": "Open {0}", "close_app": "Close {0}", "close_tabs": "Close tabs: {0}", "switch_tab": "Go to tab: {0}",
    "open_site": "Open {0}", "look_up": "Look up {0}", "web_search": "Search for {0}", "play_youtube": "Play {0} on YouTube", "theme": "Turn on {0} mode",
    "settings": "Open {0} settings", "volume": "Volume {0}", "brightness": "Brightness {0}", "media": "Media: {0}",
    "window": "Window: {0}", "folder": "Open {0}", "lock_screen": "Lock Windows", "screenshot": "Open the snipping bar",
    "system_info": "Read {0}", "teams_message": "Send a Teams message to {0}", "create_note": "Create the note {0}",
}


def title(step):
    return TITLES[step["do"]].format(step["target"].strip().replace("_", " ")[:80] or "it").strip()


class Failed(Exception):
    """The skill did not do its work, for the reason in the message."""


_apps = {}
_apps_read = threading.Event()


def warm_apps():
    """Read the Start menu once in the background: it takes seconds, and nobody should wait for it."""
    def read():
        import pythoncom
        from win32com.client import Dispatch
        pythoncom.CoInitialize()
        try:
            found = {}
            for item in Dispatch("Shell.Application").NameSpace("shell:AppsFolder").Items():
                name = " ".join(item.Name.split())
                if name and not re.search(r"\b(?:uninstall|remove|readme|release notes|documentation)\b", name, re.I):
                    found.setdefault(name.casefold(), (name, item.Path))
            _apps.update(found)
        except (pythoncom.com_error, AttributeError):
            pass
        finally:
            _apps_read.set()
            pythoncom.CoUninitialize()
    threading.Thread(target=read, name="start-menu", daemon=True).start()


def find_app(name, wait=0.0):
    """The (name, id) of the one installed app that fits, else None."""
    if wait:
        _apps_read.wait(wait)
    wanted = re.sub(r"^(?:the|microsoft|ms) | app$", "", " ".join(name.casefold().split()))
    if not wanted:
        return None
    if exact := _apps.get(wanted) or _apps.get("microsoft " + wanted) or _apps.get("google " + wanted):
        return exact
    # Shortest first: "Spotify" before "Spotify Widget".
    parts = sorted((key for key in _apps if re.search(rf"(?<!\w){re.escape(wanted)}(?!\w)", key)), key=len)
    if parts and len(wanted) >= 3:
        return _apps[parts[0]]
    close = difflib.get_close_matches(wanted, _apps, 1, 0.84)
    return _apps[close[0]] if close else None


def open_app(name, workspace):
    label = windows_control.ALIASES.get(name.casefold().strip())
    if label:
        return windows_control.launch(label, workspace)
    app = find_app(name, 6)
    if not app:
        raise Failed(f"No installed app is called “{name[:60]}”.")
    os.startfile("shell:AppsFolder\\" + app[1])
    return f"Opened {app[0]}."


def set_theme(mode):
    if mode not in {"dark", "light"}:
        raise Failed("Choose dark or light mode.")
    if not appearance_control("win32", {})(mode == "dark", lambda: True):
        raise Failed(f"Windows did not switch to {mode} mode.")
    return f"{mode.title()} mode is on."


def _site(name):
    name = name.casefold().strip()
    return quick.ALIASES.get(name, name)


def open_site(name, said):
    site = _site(name)
    if site in {"youtube", "you tube"}:
        quick.browse("https://www.youtube.com/")
        return "Opened YouTube."
    if site in quick.EXTRA or any(site in known.names for known in SITES):
        if opened := quick.action("open " + site, "open " + site, lambda *_: True):
            return opened
    # A domain opens only when the person said it, so an invented address never does.
    if re.fullmatch(r"(?:[a-z0-9-]{1,63}\.)+[a-z]{2,24}", site) and site.removeprefix("www.") in said.casefold():
        quick.browse("https://" + site)
        return f"Opened {site}."
    return web_search(name, "")


def web_search(words, site):
    words = " ".join(words.split())
    if not words:
        raise Failed("Nothing to search for.")
    site = _site(site)
    if site in {"youtube", "you tube"}:
        quick.browse("https://www.youtube.com/results?search_query=" + quote_plus(words))
        return f"Searched YouTube for {words}."
    if site and site != "google" and any(site in known.names for known in SITES):
        request = f"search {site} for {words}"
        if quick.action(request, request.casefold(), lambda *_: True):
            return f"Searched {site.title()} for {words}."
    quick.browse("https://www.google.com/search?q=" + quote_plus(words))
    return f"Searched Google for {words}."


def _front_window():
    """The window the person was in: the first normal one that is not Jarvis itself."""
    hwnd = win32gui.GetWindow(win32gui.GetDesktopWindow(), 5)
    while hwnd:
        try:
            owner = win32process.GetWindowThreadProcessId(hwnd)[1]
            style = win32gui.GetWindowLong(hwnd, win32con.GWL_EXSTYLE)
            if (owner != os.getpid() and win32gui.IsWindowVisible(hwnd) and not win32gui.IsIconic(hwnd)
                    and win32gui.GetWindowText(hwnd) and not style & (win32con.WS_EX_TOOLWINDOW | win32con.WS_EX_NOACTIVATE)
                    and win32gui.GetClassName(hwnd) not in {"Progman", "WorkerW", "Shell_TrayWnd"}
                    and win32gui.GetWindowLong(hwnd, win32con.GWL_STYLE) & win32con.WS_CAPTION == win32con.WS_CAPTION):
                cloaked = windows_control.ctypes.c_int()
                windows_control.ctypes.windll.dwmapi.DwmGetWindowAttribute(hwnd, 14, windows_control.ctypes.byref(cloaked), 4)
                if not cloaked.value:
                    return hwnd
        except win32gui.error:
            pass
        hwnd = win32gui.GetWindow(hwnd, 2)
    raise Failed("No open window to arrange.")


def window(action):
    if action == "show_desktop":
        import pythoncom
        from win32com.client import Dispatch
        pythoncom.CoInitialize()
        try:
            Dispatch("Shell.Application").MinimizeAll()
        finally:
            pythoncom.CoUninitialize()
        return "Showing the desktop."
    if action not in {"minimize", "maximize", "left", "right"}:
        raise Failed("That window action is not available.")
    hwnd = _front_window()
    if action in {"minimize", "maximize"}:
        win32gui.ShowWindow(hwnd, 6 if action == "minimize" else 3)
        return f"{action.title()}d the window."
    if win32gui.IsZoomed(hwnd):
        win32gui.ShowWindow(hwnd, 9)
    left, top, right, bottom = win32api.GetMonitorInfo(win32api.MonitorFromWindow(hwnd, 2))["Work"]
    half = (right - left) // 2
    win32gui.SetWindowPos(hwnd, 0, left + (half if action == "right" else 0), top, half, bottom - top, 0x14)
    return f"Moved the window to the {action}."


def _level(kind, target, confirm):
    target = target.casefold().strip().rstrip("%").strip()
    words = target if target in {"mute", "unmute"} and kind == "volume" else f"set {kind} to {target}"
    if target in {"up", "down"}:
        words = f"{kind} {target}"
    level = windows_control._level_command(words)
    if not level:
        raise Failed(f"Choose a {kind} between 0 and 100.")
    return windows_control._level(*level, confirm)


def settings(name):
    name = re.sub(r" (?:settings|page)$", "", name.casefold().strip().replace("wi-fi", "wifi")) or "home"
    page = PAGES.get(name)
    if page is None:
        close = difflib.get_close_matches(name, PAGES, 1, 0.75)
        if not close:
            raise Failed(f"I don't know a Settings page called “{name[:60]}”.")
        name = close[0]
        page = PAGES[name]
    os.startfile("ms-settings:" + page)
    return f"Opened {name} settings."


def run(step, *, said, workspace, confirm, app):
    """Carry out one planned step and return what happened, as a sentence or as a dict with ``text``. ``app`` supplies notes, status and the desktop engine."""
    do, target, value = step["do"], step["target"].strip(), step["value"].strip()
    if do == "open_app":
        if _site(target) in {"youtube", "gmail"}:
            return open_site(target, said)
        return open_app(target, workspace)
    if do == "close_app":
        name = target.casefold()
        if name in browser_tabs.GENERIC or name in {label.casefold() for label in browser_tabs.BROWSERS.values()}:
            hwnd, exe = browser_tabs.front_browser(name) or (None, "")
            label = browser_tabs.BROWSERS.get(exe, target)
            return windows_control.close_window(label, exe, hwnd, confirm)
        return windows_control.direct(f"close {target}", f"close {name}", confirm) or f"I can't close {target[:60]}."
    if do in {"close_tabs", "switch_tab"}:
        done, text = browser_tabs.run("close" if do == "close_tabs" else "switch", target, value, confirm)
        if not done:
            raise Failed(text)
        return text
    if do == "open_site":
        return open_site(target, said)
    if do == "look_up":
        return app.look_up(target, said)
    if do == "web_search":
        return web_search(target, value)
    if do == "play_youtube":
        if not target:
            raise Failed("Tell me what to play.")
        return quick.play(target)
    if do == "theme":
        return set_theme(target.casefold())
    if do == "settings":
        return settings(target)
    if do in {"volume", "brightness"}:
        return _level(do, target, confirm)
    if do == "media":
        key = KEYS.get(target.casefold())
        if not key:
            raise Failed("That media control is not available.")
        win32api.keybd_event(key, 0, 1, 0)
        win32api.keybd_event(key, 0, 3, 0)
        return "Sent " + target.replace("_", " ").casefold() + " to the player."
    if do == "window":
        return window(target.casefold())
    if do == "folder":
        if target.casefold() not in FOLDERS:
            raise Failed("That folder is not available.")
        return windows_control.direct(f"open {target}", f"open {target.casefold()}", confirm)
    if do == "lock_screen":
        windows_control.ctypes.windll.user32.LockWorkStation()
        return "Locked Windows."
    if do == "screenshot":
        os.startfile("ms-screenclip:")
        return "Opened the snipping bar."
    if do == "system_info":
        return app.system_info(target.casefold())
    if do == "teams_message":
        if not target or not value:
            raise Failed("Tell me the full name and the message.")
        return teams.send(target, value, workspace, confirm)
    if do == "create_note":
        app.write_file(target, value, None)
        return f"Created {target} in your workspace."
    if do == "desktop_task":
        return app.hand_over(target)
    raise Failed("That skill is not available.")


def run_all(steps, **context):
    """Run the steps in order. A failed step ends the plan, since later ones may depend on it."""
    done = []
    for step in steps:
        started, more = time.monotonic(), {}
        try:
            text = run(step, **context) or "Done."
            if isinstance(text, dict):
                more, text = text, text["text"]
            ok = bool(re.match(DONE.get(step["do"], ""), text))
        except (Failed, ValueError) as error:
            text, ok = str(error), False
        except (OSError, win32gui.error, win32api.error):
            text, ok = f"Windows refused: {step['do'].replace('_', ' ')}.", False
        done.append({**more, "do": step["do"], "ok": ok, "text": text, "ms": round(1000 * (time.monotonic() - started))})
        if not ok:
            break
    return done

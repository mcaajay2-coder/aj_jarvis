"""Direct, explicitly requested Windows actions. Never interpret input as shell code."""

import ctypes
import os
import re
import subprocess
import sys
import time
from urllib.parse import quote_plus
from pathlib import Path

import psutil
import win32gui
import win32process
from bridge.openskydive_bridge.commands.websites import destination, youtube_command


# Windows Start menu application IDs and the expected owner of a visible window.
APPS = {
    "Teams": ("MSTeams_8wekyb3d8bbwe!MSTeams", "ms-teams.exe"),
    "Outlook": (
        "Microsoft.OutlookForWindows_8wekyb3d8bbwe!Microsoft.OutlookforWindows",
        "olk.exe",
    ),
    "WhatsApp": ("5319275A.WhatsAppDesktop_cv1g1gvanyjgm!App", "whatsapp.root.exe"),
    "Word": ("Microsoft.Office.WINWORD.EXE.15", "winword.exe"),
    "Excel": ("Microsoft.Office.EXCEL.EXE.15", "excel.exe"),
    "PowerPoint": ("Microsoft.Office.POWERPNT.EXE.15", "powerpnt.exe"),
    "Chrome": ("Chrome", "chrome.exe"),
    "Edge": ("MSEdge", "msedge.exe"),
    "VS Code": ("Microsoft.VisualStudioCode", "code.exe"),
    "Notepad": ("Microsoft.WindowsNotepad_8wekyb3d8bbwe!App", "notepad.exe"),
    "Calculator": (
        "Microsoft.WindowsCalculator_8wekyb3d8bbwe!App",
        "calculatorapp.exe",
    ),
}
ALIASES = {label.casefold(): label for label in APPS}
ALIASES.update(
    {
        "visual studio code": "VS Code",
        "vscode": "VS Code",
        "google chrome": "Chrome",
        "calc": "Calculator",
        "கால்குலேட்டர்": "Calculator",
        "கணிப்பான்": "Calculator",
        "நோட்பேட்": "Notepad",
        "டீம்ஸ்": "Teams",
        "குரோம்": "Chrome",
        "power point": "PowerPoint",
        "ms teams": "Teams",
        "file explorer": "File Explorer",
        "explorer": "File Explorer",
        "settings": "Settings",
        "windows settings": "Settings",
        "workspace": "Workspace",
    }
)


PROGRAMS = {"msedgewebview2": "Edge WebView inside other apps", "code": "VS Code", "msedge": "Edge", "chrome": "Chrome", "ms-teams": "Teams",
            "explorer": "File Explorer", "winword": "Word", "powerpnt": "PowerPoint", "aj jarvis": "AJ JARVIS"}


def busy_apps(seconds=0.7):
    """Percent of the whole processor that each app used during this time."""
    import win32api
    import win32process

    def read():
        used = {}
        for pid in win32process.EnumProcesses():
            try:
                handle = win32api.OpenProcess(0x1000, False, pid)
            except win32api.error:
                continue
            try:
                times = win32process.GetProcessTimes(handle)
                used[pid] = (_program(handle), times["KernelTime"] + times["UserTime"])
            except win32api.error:
                pass
            finally:
                handle.Close()
        return used
    started, before = time.monotonic(), read()
    time.sleep(seconds)
    after, passed = read(), time.monotonic() - started
    apps = {}
    for pid, (name, used) in after.items():
        if name and pid in before and before[pid][0] == name:
            apps[name] = apps.get(name, 0) + (used - before[pid][1]) / 1e7 / passed / (os.cpu_count() or 1) * 100
    return apps


def _program(handle):
    path, size = ctypes.create_unicode_buffer(1024), ctypes.c_ulong(1024)
    if not ctypes.windll.kernel32.QueryFullProcessImageNameW(ctypes.c_void_p(int(handle)), 0, path, ctypes.byref(size)):
        return ""
    name = path.value.rsplit("\\", 1)[-1].removesuffix(".exe").removesuffix(".EXE")
    return PROGRAMS.get(name.casefold(), name)


def memory_by_app():
    """Bytes that closing each app would give back. psutil takes seconds for this, as it falls back for protected processes."""
    import win32api
    import win32process
    apps = {}
    for pid in win32process.EnumProcesses():
        try:
            handle = win32api.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        except win32api.error:
            continue  # Windows itself
        try:
            if name := _program(handle):
                apps[name] = apps.get(name, 0) + win32process.GetProcessMemoryInfo(handle)["PagefileUsage"]
        except win32api.error:
            pass
        finally:
            handle.Close()
    return apps


def normalize(text):
    command = " ".join(text.casefold().split()).strip(" .?!")
    command = re.sub(r"^(?:hey )?(?:aj )?jarvis[ ,]+", "", command)
    command = re.sub(r"^(?:(?:can|could|would) you )?(?:please )?", "", command)
    return command.removesuffix(" please")


def requested_app(command):
    match = re.fullmatch(
        r"(?:open|start|launch|show|switch to|bring up) (?:the )?(?:microsoft )?(.+?)(?: app)?",
        command,
    )
    if not match:
        match = re.fullmatch(r"(.+?)(?: ah)? (?:open (?:pannu|pannunga|பண்ணு)|திற|திறக்கவும்|திறந்து வை)", command)
    return ALIASES.get(match[1]) if match else None


def _level_command(command):
    if command in {"mute", "mute volume", "unmute", "unmute volume"}:
        return "volume", command.split()[0]
    match = re.fullmatch(
        r"(?:(?:set|check|show|what is) (?:the )?)?(?:system )?"
        r"(volume|brightness)(?: (?:to )?(up|down|\d{1,3})(?:%| percent)?)?", command
    )
    if match:
        return match[1], match[2] or ""
    match = re.fullmatch(r"(increase|decrease|raise|lower) (?:the )?(volume|brightness)", command)
    if match:
        return match[2], "up" if match[1] in {"raise", "increase"} else "down"


def _level(kind, action, confirm):
    import pythoncom
    pythoncom.CoInitialize()
    try:
        if kind == "volume":
            from pycaw.pycaw import AudioUtilities
            device = AudioUtilities.GetSpeakers().EndpointVolume
            if action in {"mute", "unmute"}:
                device.SetMute(int(action == "mute"), None)
                return "Muted." if device.GetMute() else "Unmuted."
            def read():
                return round(100 * device.GetMasterVolumeLevelScalar())
        else:
            from win32com.client import GetObject
            service = GetObject(r"winmgmts:\\.\root\WMI")
            def read():
                return next(int(m.CurrentBrightness) for m in service.ExecQuery(
                    "SELECT * FROM WmiMonitorBrightness WHERE Active=True"))
        before = read()
        if action:
            if action in {"up", "down"} or action[0] in "+-":
                change = {"up": 10, "down": -10}.get(action) or int(action)
                target = max(0, min(100, before + change))
            else:
                target = int(action)
            if target > 100:
                return "Choose a percentage between 0 and 100."
            if kind == "volume" and target > 75 and target > before:
                if not confirm("Confirm level", f"Change {kind} from {before}% to {target}%?"):
                    return "Cancelled."
            if kind == "volume":
                device.SetMasterVolumeLevelScalar(target / 100, None)
            else:
                monitor = next(iter(service.ExecQuery(
                    "SELECT * FROM WmiMonitorBrightnessMethods WHERE Active=True")))
                monitor.WmiSetBrightness(0, target)
                time.sleep(0.15)
        actual = read()
        return f"{kind.title()} is {actual}%."
    except (OSError, pythoncom.com_error, AttributeError, StopIteration, ImportError):
        return f"Windows could not access {kind} on this device."
    finally:
        pythoncom.CoUninitialize()


_BROWSER_TABS = r"""
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName UIAutomationClient
Add-Type -AssemblyName UIAutomationTypes
$root = [Windows.Automation.AutomationElement]::FromHandle([IntPtr]::new([long]$env:AJ_TAB_WINDOW))
$walker = [Windows.Automation.TreeWalker]::ControlViewWalker
function Find-TabStrip($element, $depth) {
    if ($depth -gt 14) { return }
    $kind = $element.Current.ControlType.ProgrammaticName
    if ($kind -eq 'ControlType.Document') { return }
    if ($kind -eq 'ControlType.Tab') { return $element }
    $child = $walker.GetFirstChild($element)
    while ($child) {
        $strip = Find-TabStrip $child ($depth+1)
        if ($strip) { return $strip }
        $child = $walker.GetNextSibling($child)
    }
}
$strip = Find-TabStrip $root 0
if (!$strip) { exit 2 }
$condition = [Windows.Automation.PropertyCondition]::new(
    [Windows.Automation.AutomationElement]::ControlTypeProperty,
    [Windows.Automation.ControlType]::TabItem)
$tabs = $strip.FindAll([Windows.Automation.TreeScope]::Descendants, $condition)
$index = [int]$env:AJ_TAB_NUMBER - 1
if ($index -lt 0 -or $index -ge $tabs.Count) { exit 3 }
$target = $tabs[$index].GetCurrentPattern([Windows.Automation.SelectionItemPattern]::Pattern)
$target.Select()
if (!$target.Current.IsSelected) { exit 4 }
"""


def _select_tab(label, number):
    hwnd = visible_window(APPS[label][1])
    if not hwnd:
        return f"Open {label} first."
    shell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    try:
        result = subprocess.run(
            [str(shell), "-NoProfile", "-NonInteractive", "-Command", _BROWSER_TABS],
            env=dict(os.environ, AJ_TAB_WINDOW=str(hwnd), AJ_TAB_NUMBER=number),
            creationflags=subprocess.CREATE_NO_WINDOW, timeout=8,
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
    except (OSError, subprocess.TimeoutExpired):
        return f"Could not read the {label} tab strip."
    if result.returncode:
        return f"Could not select {label} tab {number}."
    return f"Selected {label} tab {number}."


def open_youtube(text):
    request = youtube_command(text)
    if not request:
        return None
    page = destination(request, text, False)
    if not page:
        return None
    # Pass the whole encoded HTTPS address as one argument, never as shell text.
    for variable in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA"):
        folder = os.environ.get(variable)
        if not folder:
            continue
        chrome = Path(folder) / "Google/Chrome/Application/chrome.exe"
        if chrome.is_file():
            subprocess.Popen([str(chrome), page.address], shell=False)
            target = "YouTube search" if "?" in page.address else "YouTube"
            return f"Sent {target} to Chrome."
    if re.search(r"chrome|குரோ|க்ரோ", text, re.I):
        return "Chrome was not found. Check your Chrome installation."
    os.startfile(page.address)
    return "Sent YouTube to your default browser."


def direct(text, command, confirm):
    from jarvis import quick
    if result := quick.action(text, command, confirm):
        return result
    if "tube" in command or "டியூ" in command or "டியு" in command:
        result = open_youtube(text)
        if result:
            return result
    tab = re.fullmatch(r"(?:switch to|select|show) (chrome|edge) tab ([1-9]\d?)", command)
    if tab:
        return _select_tab(tab[1].title(), tab[2])
    level = _level_command(command)
    if level:
        return _level(*level, confirm)
    folder = re.fullmatch(r"open (?:my )?(downloads|documents|pictures|desktop|music|videos)(?: folder)?", command)
    if folder:
        os.startfile("shell:" + {
            "downloads": "Downloads", "documents": "Personal", "pictures": "My Pictures",
            "desktop": "Desktop", "music": "My Music", "videos": "My Video",
        }[folder[1]])
        return f"Asked Windows to open {folder[1].title()}."
    search = re.fullmatch(r"(?:search (?:the web|google) for|google search) (.{1,500})", text, re.I)
    if search:
        if not confirm("Search Google?", f"Send this query to Google in your browser?\n\n{search[1]}"):
            return "Search cancelled."
        os.startfile("https://www.google.com/search?q=" + quote_plus(search[1]))
        return "Sent the search to your default browser."
    close = re.fullmatch(r"close (?:the )?(?:microsoft )?(.+?)(?: app)?", command)
    label = ALIASES.get(close[1]) if close else None
    if label in APPS:
        return close_window(label, APPS[label][1], visible_window(APPS[label][1]), confirm)


def close_window(label, exe, hwnd, confirm):
    if not hwnd:
        return f"No visible {label} window found."
    title = win32gui.GetWindowText(hwnd)
    if not confirm("Close one window?", f"Request that Windows close {label}?\n\n{title[:180]}"):
        return "Close cancelled."
    if not _matches(hwnd, exe) or win32gui.GetWindowText(hwnd) != title:
        return "The window changed. Close cancelled."
    win32gui.PostMessage(hwnd, 0x0010, 0, 0)  # WM_CLOSE, preserving any save prompt.
    for _ in range(12):
        if not win32gui.IsWindow(hwnd):
            return f"Closed the {label} window."
        time.sleep(0.05)
    return f"{label} received the close request. Check for a save prompt."


def _owns_window(hwnd, executable):
    pid = win32process.GetWindowThreadProcessId(hwnd)[1]
    return psutil.Process(pid).name().casefold() == executable


def _matches(hwnd, executable):
    try:
        if not win32gui.IsWindowVisible(hwnd) or not win32gui.GetWindowTextLength(hwnd):
            return False
        cloaked = ctypes.c_int()
        ctypes.windll.dwmapi.DwmGetWindowAttribute(hwnd, 14, ctypes.byref(cloaked), 4)
        if cloaked.value:
            return False
        if win32gui.GetClassName(hwnd) == "ApplicationFrameWindow":
            # UWP apps such as Calculator have a separate frame owned by Windows.
            child = win32gui.FindWindowEx(hwnd, 0, "Windows.UI.Core.CoreWindow", None)
            return bool(child and _owns_window(child, executable))
        return _owns_window(hwnd, executable)
    except (win32gui.error, psutil.Error, OSError):
        return False


_known_windows = {}


def visible_window(executable):
    cached = _known_windows.get(executable)
    if cached and _matches(cached, executable):
        return cached
    found = []

    def inspect(hwnd, _):
        if not found and _matches(hwnd, executable):
            found.append(hwnd)

    win32gui.EnumWindows(inspect, None)
    if found:
        _known_windows[executable] = found[0]
        return found[0]
    _known_windows.pop(executable, None)
    return None


def _focused(executable):
    hwnd = win32gui.GetForegroundWindow()
    if not hwnd or win32gui.IsIconic(hwnd):
        return False
    return _matches(hwnd, executable) or _page_of(hwnd, executable)


def _page_of(hwnd, executable):
    """Whether this is the web page inside the app. WhatsApp's page has a top window of its own, in another process."""
    try:
        owner = psutil.Process(win32process.GetWindowThreadProcessId(hwnd)[1])
        return owner.name().casefold() == "msedgewebview2.exe" and any(parent.name().casefold() == executable for parent in owner.parents())
    except (win32gui.error, psutil.Error, OSError, TypeError, ValueError):
        return False


def _activate(hwnd, original):
    if win32gui.GetForegroundWindow() != original or hwnd == original:
        return
    try:
        if win32gui.IsIconic(hwnd):
            win32gui.ShowWindow(hwnd, 9)
        if win32gui.GetForegroundWindow() != original:
            return
        # When Jarvis owns focus it can request the switch itself. Recheck
        # immediately before the request and never retry a denied switch.
        if original and win32process.GetWindowThreadProcessId(original)[1] == os.getpid():
            if win32gui.GetForegroundWindow() == original:
                win32gui.SetForegroundWindow(hwnd)
            return
        # Background callers use the single guarded helper. It checks again
        # after startup in case the user has already moved to another app.
        helper = Path(__file__).resolve().parents[1] / "bridge/openskydive_bridge/windows_activation.py"
        python = Path(sys.base_prefix) / "python.exe"
        if getattr(sys, "frozen", False):
            python = Path(sys.executable).parent / "engine/bridge/runtime/python.exe"
        subprocess.run(
            [str(python), "-I", "-S", str(helper), str(hwnd), str(original)],
            creationflags=subprocess.CREATE_NO_WINDOW, timeout=2,
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
    except (win32gui.error, OSError, subprocess.TimeoutExpired):
        return


def launch(label, workspace):
    if label in {"Workspace", "File Explorer", "Settings"}:
        target = {
            "Workspace": str(workspace),
            "File Explorer": str(Path.home()),
            "Settings": "ms-settings:",
        }[label]
        os.startfile(target)
        return f"Asked Windows to open {label}."
    app_id, executable = APPS[label]
    original = win32gui.GetForegroundWindow()
    if _focused(executable):
        return f"Switched to {label}."
    hwnd = visible_window(executable)
    if hwnd:
        _activate(hwnd, original)
        if _focused(executable):
            return f"Switched to {label}."
    # App activation is asynchronous. A background window alone is not a switch.
    if not hwnd:
        os.startfile("shell:AppsFolder\\" + app_id)
    deadline = time.monotonic() + (0.8 if hwnd else 8)
    while time.monotonic() < deadline:
        if _focused(executable):
            return f"Switched to {label}."
        if not hwnd and win32gui.GetForegroundWindow() == original:
            hwnd = visible_window(executable)
            if hwnd:
                _activate(hwnd, original)
                deadline = min(deadline, time.monotonic() + 1)
        time.sleep(0.075)
    if visible_window(executable):
        return f"{label} is open in the background. Select it on the taskbar."
    return f"Windows received the request, but I couldn't verify a visible {label} window yet."

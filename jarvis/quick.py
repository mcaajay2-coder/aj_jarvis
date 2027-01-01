"""Short, explicit desktop and web actions. No model-generated commands."""
import json
import os
import re
import shutil
import subprocess
import time
import urllib.request
from pathlib import Path
from urllib.parse import quote_plus

import psutil
from bridge.openskydive_bridge.commands.websites import SITES, destination, youtube_command

SETTINGS = {
    "settings": "", "wifi settings": "network-wifi", "wi-fi settings": "network-wifi",
    "bluetooth settings": "bluetooth", "display settings": "display",
    "sound settings": "sound", "windows update": "windowsupdate",
    "network settings": "network", "storage settings": "storagesense",
    "power settings": "powersleep", "installed apps": "appsfeatures",
    "microphone settings": "privacy-microphone", "camera settings": "privacy-webcam",
}
PROGRAMS = {"task manager": "taskmgr.exe", "control panel": "control.exe",
            "system information": "msinfo32.exe", "character map": "charmap.exe"}
EXTRA = {"chatgpt": "https://chatgpt.com/", "claude": "https://claude.ai/",
         "gemini": "https://gemini.google.com/", "whatsapp web": "https://web.whatsapp.com/",
         "instagram": "https://www.instagram.com/", "google meet": "https://meet.google.com/",
         "google photos": "https://photos.google.com/", "google news": "https://news.google.com/",
         "outlook web": "https://outlook.live.com/", "canva": "https://www.canva.com/"}
ALIASES = {"drive": "google drive", "maps": "google maps", "calendar": "google calendar",
           "sheets": "google sheets", "docs": "google docs", "g mail": "gmail"}


def browse(address):
    for env in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA"):
        if os.getenv(env):
            exe = Path(os.environ[env]) / "Google/Chrome/Application/chrome.exe"
            if exe.is_file():
                subprocess.Popen([str(exe), address], shell=False)
                return
    os.startfile(address)


def play_query(words):
    words = words.strip().rstrip(".?!")
    # "open YouTube and play X" and "youtube open panni X play pannu". A second request in X goes to the planner.
    direct = re.fullmatch(r"(?:open |launch |go to )?(?:you ?tube|யூடியூப்)(?: ah)?,?(?: open (?:panni|pannitu)| ஓபன் பண்ணி)?"
                          r"(?: (?:and |then |and then )?play (?P<a>.+)| (?P<b>.+?) (?:play pannu|ப்ளே பண்ணு)(?:nga|ங்க)?)", words, re.I)
    if direct:
        wanted = direct["a"] or re.sub(r"^la ", "", direct["b"], flags=re.I)
        if not re.search(r"\b(?:first|1st|and|then|search)\b|,", wanted, re.I) and len(wanted) <= 200:
            return wanted
    suffix = re.fullmatch(r"(.+?)(?:,? (?:and |then |and then )?play (?:the )?(?:first|1st) (?:video|result)| (?:search panni )?first video play pannu(?:nga)?)", words, re.I)
    if suffix:
        base = suffix[1]
        tanglish = re.fullmatch(r"youtube la (.+)", base, re.I)
        canonical = "search YouTube for " + tanglish[1] if tanglish else youtube_command(base)
    else:
        play = re.fullmatch(r"play (.+?) on you ?tube|(?:search and play|play) (?:on )?you ?tube(?: for)? (.+)|youtube la (.+?) play pannu(?:nga)?", words, re.I)
        if not play:
            return
        canonical = "search YouTube for " + next(x for x in play.groups() if x)
    if canonical and canonical.startswith("search YouTube for ") and destination(canonical, words, False):
        return canonical[len("search YouTube for "):]


def first_video(query):
    url = "https://www.youtube.com/results?search_query=" + quote_plus(query)
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0.0.0 Safari/537.36"})
    with urllib.request.urlopen(req, timeout=7) as response:
        html = response.read(5000000).decode("utf8", "replace")
    data = html.partition("var ytInitialData = ")[2]
    if not data:
        return
    primary = json.JSONDecoder().raw_decode(data)[0]["contents"]["twoColumnSearchResultsRenderer"]["primaryContents"]
    for section in primary["sectionListRenderer"]["contents"]:
        for entry in section.get("itemSectionRenderer", {}).get("contents", []):
            video = entry.get("videoRenderer", {})
            code = video.get("videoId", "")
            if re.fullmatch(r"[\w-]{11}", code, re.ASCII) and not video.get("isUnplayable"):
                return code


def play(query):
    try:
        video = first_video(query)
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError):
        video = None
    if video and re.fullmatch(r"[a-zA-Z0-9_-]{11}", video):
        browse("https://www.youtube.com/watch?v=" + video + "&autoplay=1")
        return "Opened the first regular YouTube video. Press Play if your browser pauses it."
    browse("https://www.youtube.com/results?search_query=" + quote_plus(query))
    return "I couldn't verify the first video. Opened the search results instead."


def action(words, command, confirm):
    words = re.sub(r"^(?:(?:hey )?(?:aj )?jarvis[ ,]+)?(?:(?:can|could|would) you )?(?:please )?", "", words.strip(), flags=re.I)
    if query := play_query(words):
        return play(query)
    if command in ("battery", "battery status", "battery level", "check battery", "battery percentage"):
        b = psutil.sensors_battery()
        return f"Battery {b.percent:.0f}%. " + ("Plugged in." if b.power_plugged else "On battery.") if b else "No battery detected."
    if command in ("disk space", "storage space", "free disk space", "check disk space"):
        disk = shutil.disk_usage(os.environ["SystemDrive"] + os.sep)
        return f"System drive has {disk.free / 2**30:.1f} GB free of {disk.total / 2**30:.1f} GB."
    if command in ("uptime", "system uptime"):
        h, m = divmod(int((time.time() - psutil.boot_time()) / 60), 60)
        return f"Windows uptime is {h} hours and {m} minutes."
    opened = re.fullmatch(r"(?:open|launch|start|show) (?:the )?(.+)|(.+?) (?:open pannu(?:nga)?|திற)", command)
    if opened:
        name = opened[1] or opened[2]
        name = ALIASES.get(name, name)
        if name in SETTINGS or name in PROGRAMS or name in EXTRA:
            target = EXTRA.get(name) or ("ms-settings:" + SETTINGS[name] if name in SETTINGS else
                     str(Path(os.environ["SystemRoot"]) / "System32" / PROGRAMS[name]))
            os.startfile(target)
            return "Opened " + name + "."
        if name in ("youtube", "you tube"):
            return
        if any(name in site.names for site in SITES):
            words = "open " + name
    match = re.fullmatch(r"(?:open )?([a-z ]+?)(?: la|ல| and)? (?:search(?: for)? (.+)|(.+?) (?:search pannu(?:nga)?|சர்ச் பண்ணு))", words, re.I)
    if match:
        name = match[1].lower()
        words = "search " + ALIASES.get(name, name) + " for " + (match[2] or match[3])
    if not re.match(r"^(open|search|look up|go to|visit) ", words, re.I):
        return
    page = destination(words, words, False)
    if not page or not any(page.address == site.home or (site.search and page.address.startswith(site.search)) for site in SITES):
        return
    if page.address.startswith("https://www.youtube.com/"):
        return
    if page.address.startswith("https://www.google.com/search?") and not confirm("Search Google?", "Send this search to Google?\n" + words):
        return "Search cancelled."
    os.startfile(page.address)
    return "Opened " + page.address.split("/")[2] + "."


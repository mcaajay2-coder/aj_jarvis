import datetime as dt
import difflib
import hashlib
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import threading
import time
from contextlib import closing, contextmanager
from pathlib import Path

import psutil
import webview
import win32gui

from jarvis import providers, routing
from jarvis import windows_control, shared, google_mcp, handsfree, speech_turn, teams, handoff, brain, skills, browser_tabs, fast_server, quick, web, phrases, voices
from jarvis.ocr import read_preview
from jarvis.workspace import TEXT, extract, read_text, safe_path, save_text

ASSETS = Path(__file__).resolve().parent
PROJECT = ASSETS.parent
DATA = Path(os.environ["LOCALAPPDATA"]) / "AJ Jarvis"
IDLE_SECONDS = 60


def realign_webview(hwnd):
    """Repair the WinForms child if restore left it outside the client area."""
    if win32gui.IsIconic(hwnd):
        return
    child = win32gui.GetWindow(hwnd, 5)  # GW_CHILD
    if not child or not win32gui.GetClassName(child).startswith("WindowsForms"):
        return
    x, y = win32gui.ScreenToClient(hwnd, win32gui.GetWindowRect(child)[:2])
    _, _, width, height = win32gui.GetClientRect(hwnd)
    left, top, right, bottom = win32gui.GetWindowRect(child)
    if width and height and (abs(x) >= width or abs(y) >= height or (right - left, bottom - top) != (width, height)):
        # Preserve z-order and the user's foreground app.
        win32gui.SetWindowPos(child, 0, 0, 0, width, height, 0x14)


def engine_executable():
    roots = [Path(sys.executable).parent / "engine",
             PROJECT / "release" / "AJ JARVIS" / "engine", PROJECT / ".local" / "engine"]
    return next(
        (
            root / "openskydive.exe"
            for root in roots
            if (root / "openskydive.exe").is_file()
        ),
        None,
    )


class Assistant:
    def __init__(self, data=DATA):
        self._data = data
        data.mkdir(exist_ok=True, parents=True)
        self._db = data / "jarvis.sqlite"
        self._lock = threading.RLock()
        self._speech = None
        self._wake = None
        self._voice_level = 0
        self._waiting = False  # the listener waits for the wake phrase
        self._opened_at = 0.0
        self._near_at = 0.0
        self._cancel_voice = threading.Event()
        self._window = None
        self._turns = []
        self._chat_lock = threading.Lock()
        self._chat_epoch = 0
        self._vision_retry = 0.0
        self._sources = []
        self._overlay = None
        self._normal_bounds = None
        self._hotkey_stop = threading.Event()
        self._restarting = False
        self._build = self._installed_build()
        with self._connect() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS prefs(k TEXT PRIMARY KEY,v TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS memory(id INTEGER PRIMARY KEY, name TEXT NOT NULL, body TEXT NOT NULL);
                CREATE VIRTUAL TABLE IF NOT EXISTS library USING fts5(name, body);
                CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY, at TEXT, title TEXT, detail TEXT);
                CREATE TABLE IF NOT EXISTS chats(id INTEGER PRIMARY KEY, stamp INTEGER, payload BLOB);
            """)
        (data / "Workspace").mkdir(exist_ok=True)

    @contextmanager
    def _connect(self):
        with closing(sqlite3.connect(self._db, timeout=10)) as connection, connection:
            yield connection

    def _get(self, key, default=None):
        with self._connect() as db:
            row = db.execute("SELECT v FROM prefs WHERE k=?", (key,)).fetchone()
        return json.loads(row[0]) if row else default

    def _set(self, key, value):
        with self._connect() as db:
            db.execute(
                "INSERT OR REPLACE INTO prefs VALUES (?,?)", (key, json.dumps(value))
            )

    def _event(self, title, detail=""):
        with self._connect() as db:
            db.execute(
                "INSERT INTO events(at,title,detail) VALUES (?,?,?)",
                (dt.datetime.now().isoformat(timespec="seconds"), title, detail),
            )
            db.execute(
                "DELETE FROM events WHERE id <= (SELECT MAX(id)-300 FROM events)"
            )

    def _root(self):
        return Path(self._get("workspace", str(self._data / "Workspace")))

    def _automatic(self):
        return self._get("automatic", self._get("active") is None)

    def _profile(self, route=None):
        pid = route or self._get("active", "groq")
        profile = self._get("profile/" + pid, {})
        return (
            pid,
            profile.get("model")
            or (providers.ROUTE_MODELS.get(pid, "") if route else ""),
            providers.endpoint(pid, profile.get("address", "")),
        )

    @staticmethod
    def _installed_build():
        """What the program file on disk is now. It differs from the start once a new version was installed."""
        if not getattr(sys, "frozen", False):
            return None
        try:
            stat = os.stat(sys.executable)
            return stat.st_mtime_ns, stat.st_size
        except OSError:
            return None

    def update_ready(self):
        """Whether a newer Jarvis is installed than the one that runs."""
        return (build := self._installed_build()) is not None and build != self._build

    def watch_reopen(self, event):
        """Opening the app again while an update waits starts the new one. Else the old one would only come to the front."""
        import win32event
        while not self._hotkey_stop.is_set():
            if win32event.WaitForSingleObject(event, 1000) == 0:
                self._opened_at = time.monotonic()
                if self.update_ready():
                    return self.restart()

    def restart(self):
        self._restarting = True
        self.exit_jarvis()

    def status(self):
        pid = self._get("active", "groq")
        profile = self._get("profile/" + pid, {})
        ram = psutil.virtual_memory()
        return {
            "automatic": self._automatic(),
            "provider": pid,
            "model": profile.get("model", ""),
            "root": str(self._root()),
            "ram": round(ram.used / 2**30, 1),
            "ramTotal": round(ram.total / 2**30, 1),
            "cpu": psutil.cpu_percent(0.02),
            "engine": engine_executable() is not None,
            "brain": self._brain_ready(),
            "update": self.update_ready(),
            "voiceCloud": self.voice_cloud(),
            "profiles": [
                {"id": p["id"], "name": p["name"]} for p in providers.CATALOG.values()
            ],
        }

    def profile(self, pid):
        entry = providers.CATALOG[pid]
        profile = self._get("profile/" + pid, {})
        url = entry["address"] or profile.get("address", "")
        return {
            "suggestion": providers.ROUTE_MODELS.get(pid, ""),
            "address": url,
            "fixed": bool(entry["address"]),
            "model": profile.get("model", ""),
            "key": bool(url and providers.get_key(pid, url.rstrip("/"))),
            "needsKey": bool(entry["keyVariable"]),
        }

    def set_automatic(self, enabled):
        with self._lock:
            self._set("automatic", bool(enabled))
            self.clear_chat()
        return bool(enabled)

    def save_profile(self, pid, address, model, key, automatic=False):
        providers.validate_selection(pid, address, model, key.strip())
        url = providers.endpoint(pid, address)
        if not model.strip() or len(model) > 256:
            raise ValueError("Enter a model ID or discover models first.")
        with self._lock:
            providers.save_key(pid, url, key.strip())
            if pid == "openrouter":
                self._vision_retry = 0.0
            with self._connect() as db:
                db.executemany(
                    "INSERT OR REPLACE INTO prefs VALUES (?,?)",
                    [
                        (
                            "profile/" + pid,
                            json.dumps({"model": model.strip(), "address": url}),
                        ),
                        ("active", json.dumps(pid)),
                        (
                            "automatic",
                            json.dumps(
                                bool(automatic) and pid in {"groq", "openrouter"}
                            ),
                        ),
                    ],
                )
            self._turns.clear()
            self._chat_epoch += 1
        self._event("Model selected", providers.CATALOG[pid]["name"])
        return "Model saved."

    def forget_key(self, pid, address):
        providers.validate_selection(pid, address)
        providers.forget_key(pid, providers.endpoint(pid, address))
        return "Saved credential removed."

    def discover(self, pid, address, key):
        providers.validate_selection(pid, address, key=key.strip())
        url = providers.endpoint(pid, address)
        return providers.models(pid, url, key.strip() or providers.get_key(pid, url))

    def test_route(self, pid, model, key):
        if pid not in providers.ROUTE_MODELS:
            raise ValueError("Choose Groq or OpenRouter.")
        credential = key.strip() or providers.get_key(pid, providers.endpoint(pid))
        started = time.perf_counter()
        passed = providers.check_route(pid, model, credential)
        if passed and pid == "openrouter":
            self._vision_retry = 0.0
        elapsed = time.perf_counter() - started
        result = (
            "Correct test answer"
            if passed
            else "Connected, but the answer differed from the expected result"
        )
        detail = f"{providers.CATALOG[pid]['name']} · {result} · {elapsed:.2f}s"
        self._event("Provider test", detail)
        return detail

    def clear_chat(self):
        with self._lock:
            self._chat_epoch += 1
            self._turns.clear()
        return True

    def chat(self, text, attachment=""):
        return self.ask(text, attachment)["text"]

    def conversations(self):
        with self._connect() as db:
            return shared.archive_rows(db, self._data)

    def delete_conversations(self):
        if not self._window.create_confirmation_dialog(
            "Clear Jarvis history?", "Delete saved Jarvis chats from this PC? Desktop task records stay in the desktop engine."
        ):
            return False
        with self._connect() as db:
            db.execute("DELETE FROM chats")
        return True

    def _remember_exchange(self, text, result):
        try:
            payload = shared.protect(text, result["text"], result["route"])
            with self._connect() as db:
                db.execute("INSERT INTO chats(stamp,payload) VALUES (?,?)", (int(time.time()*1000), payload))
                db.execute("DELETE FROM chats WHERE id <= (SELECT MAX(id)-100 FROM chats)")
        except (OSError, sqlite3.Error, shared.VaultError):
            result["archiveWarning"] = True
        return result

    def ask(self, text, attachment="", image=""):
        if not attachment and not image:
            query = windows_control.normalize(text)
            if query in {"gmail updates", "unread emails", "check gmail", "drive updates", "recent files", "recent drive files"}:
                service = "Drive" if "drive" in query or "files" in query else "Gmail"
                return {"text": self.google_updates(service), "route": service + " MCP"}
        result = self._answer(text, attachment, image)
        if not (attachment or image or result.get("preview")):
            self._remember_exchange(text, result)
        return result

    def _brain_ready(self):
        return bool(self._automatic() and providers.get_key("groq", providers.endpoint("groq")))

    def _plan(self, text):
        """Answer or act through one planner call. None when no usable plan came back, so the plain chat takes over."""
        with self._lock:
            _, model, url = self._profile("groq")
            epoch = self._chat_epoch
            # Document passages are reference text for a chat, never something that may lead to an action.
            turns = [turn for turn in self._turns if isinstance(turn["content"], str)
                     and "Reference selected by Ajay:" not in turn["content"]]
        if not self._chat_lock.acquire(blocking=False):
            raise ValueError("A model request is already running.")
        started = time.monotonic()
        try:
            found, used = brain.plan(text, turns, model, url, providers.get_key("groq", url))
        except ValueError as exc:
            self._event("Model request failed", f"Groq · {time.monotonic() - started:.1f}s")
            raise ValueError(f"Groq · {exc}") from None
        finally:
            self._chat_lock.release()
        if not found:
            return None
        # A model likes to answer from memory, which ends long before today. A question back to the person stays.
        if not found["steps"] and web.timely(text) and not found["reply"].rstrip().endswith("?"):
            found = {**found, "steps": [{"do": "look_up", "target": text, "value": ""}]}
        thought = time.monotonic() - started
        with self._lock:
            if epoch != self._chat_epoch:
                raise ValueError("Conversation cleared or model changed. The previous reply was discarded.")
        done = skills.run_all(
            found["steps"], said=text, workspace=self._root(), app=self,
            confirm=lambda title, message: self._window.create_confirmation_dialog(title, message),
        )
        results = " ".join(step["text"] for step in done)
        # "Let me check." says nothing more once the answer is there.
        checked = bool(done) and all(step["do"] == "look_up" and step["ok"] for step in done)
        answer = "\n".join(filter(None, ["" if checked else found["reply"], results]))
        with self._lock:
            if epoch == self._chat_epoch:
                self._turns = [*self._turns, {"role": "user", "content": text}, {"role": "assistant", "content": answer}][-40:]
        # Skill names and times only: the words of the request stay out of the activity log.
        self._event("Jarvis plan", f"{thought:.2f}s thinking · " + (
            ", ".join(f"{step['do']} {'ok' if step['ok'] else 'failed'} {step['ms']} ms" for step in done) or "answered"))
        return {"text": answer, "reply": found["reply"], "steps": done, "route": "Groq", "model": used,
                "thought": round(thought, 2), "spoken": " ".join([*(step.get("spoken") or step["text"] for step in done),
                                    # A reading comes with advice, which is worth hearing. Other replies only announce the step.
                                    *([found["spoken"]] if any(step["do"] == "system_info" for step in done) else [])])
                if done else found["spoken"]}

    def look_up(self, words, question):
        """Search the public feeds and answer from them. The answer carries the pages it came from."""
        if not words:
            raise skills.Failed("Tell me what to look up.")
        started = time.monotonic()
        try:
            rows = web.find(words)
        except web.Offline:
            raise skills.Failed("I could not reach the search service. Check the internet connection.") from None
        if not rows:
            raise skills.Failed("I found nothing about that. Try other words.")
        found_in = time.monotonic() - started
        _, model, url = self._profile("groq")
        try:
            said, _ = brain.from_results(question, words, rows, model, url, providers.get_key("groq", url))
        except ValueError:
            said = None
        self._event("Looked up online", f"{len(rows)} results in {found_in:.1f}s · {time.monotonic() - started:.1f}s in all")
        if said:
            # The model's numbers can be wrong, so only rows that exist count.
            used = [rows[n - 1] for n in dict.fromkeys(said["used"]) if 1 <= n <= len(rows)] or rows[:3]
        else:
            used = rows[:4]
            said = {"reply": "I could not sum these up, but this is what I found:\n" + "\n".join("• " + row["title"] for row in used),
                    "spoken": "This is what I found. " + ". ".join(row["title"] for row in used[:2])}
        sources = [{key: row[key] for key in ("title", "url", "site", "when")} for row in used]
        with self._lock:
            self._sources = [*self._sources, *(row["url"] for row in sources)][-200:]
        return {"text": said["reply"], "spoken": said["spoken"], "sources": sources}

    def open_source(self, url):
        """Open a page that an answer in this session came from."""
        if url not in self._sources:
            raise ValueError("Ask again to open this page.")
        quick.browse(url)

    def _plain(self, text, smart):
        """The steps of a request that needs no model to understand, or None."""
        text = skills.tidy(text)
        steps = phrases.understand(text, web.timely if smart else None)
        if steps and not smart and any(step["do"] == "look_up" for step in steps):
            return None
        if not steps and (found := re.fullmatch(r"(?:open|launch|start) (?:the )?(.+?)(?: app)?", windows_control.normalize(speech_turn.command(text)))):
            if skills.exact_app(found[1]):
                return [{"do": "open_app", "target": found[1], "value": ""}]
        return steps

    def _do_plain(self, text, steps):
        """Carry out a request that no model had to read."""
        epoch = self._chat_epoch
        done = skills.run_all(steps, said=text, workspace=self._root(), app=self,
                              confirm=lambda title, message: self._window.create_confirmation_dialog(title, message))
        answer = "\n".join(step["text"] for step in done)
        with self._lock:
            if epoch == self._chat_epoch:
                self._turns = [*self._turns, {"role": "user", "content": text}, {"role": "assistant", "content": answer}][-40:]
        self._event("Done on this PC", ", ".join(f"{step['do']} {'ok' if step['ok'] else 'failed'} {step['ms']} ms" for step in done))
        return {"text": answer, "reply": "", "steps": done, "route": "Groq" if any(step["do"] == "look_up" for step in done) else "Windows",
                "spoken": " ".join(step.get("spoken") or step["text"] for step in done)}

    def fast_plan(self, text):
        """The steps of a request typed in the desktop assistant, or None when that assistant should do it itself."""
        smart = self._brain_ready()
        if steps := self._plain(text, smart):
            return [{**step, "title": skills.title(step)} for step in steps]
        if not smart:
            return None
        _, model, url = self._profile("groq")
        started = time.monotonic()
        try:
            found, _ = brain.plan(text, [], model, url, providers.get_key("groq", url))
        except ValueError:
            return None
        # A question may be about the screen, which only the desktop assistant sees.
        if not found or not found["steps"] or any(step["do"] == "desktop_task" for step in found["steps"]):
            return None
        self._event("Desktop request planned", f"{time.monotonic() - started:.2f}s · {len(found['steps'])} steps")
        return [{**step, "title": skills.title(step)} for step in found["steps"]]

    def fast_step(self, step, text):
        def confirm(title, message):
            # The person is in another window, so the question has to come to the front by itself.
            import win32api
            return win32api.MessageBox(0, message, title, 0x1 | 0x20 | 0x10000 | 0x40000) == 1
        done = skills.run_all([step], said=text, workspace=self._root(), app=self, confirm=confirm)[0]
        self._event("Desktop fast step", f"{done['do']} {'ok' if done['ok'] else 'failed'} {done['ms']} ms")
        return done

    def restart_desktop(self):
        """Start the floating assistant again with the present settings. A task it is running ends."""
        with self._lock:
            running = self._running_overlay(engine_executable())
            if running:
                if not self._window.create_confirmation_dialog(
                    "Restart the floating assistant?", "A task it is running now will stop."):
                    return "Not restarted."
                family = [*running.children(recursive=True), running]
                for proc in family:
                    try:
                        proc.terminate()
                    except psutil.NoSuchProcess:
                        pass
                psutil.wait_procs(family, timeout=6)
                self._overlay = None
            return self.desktop(False)

    def _desktop_is_old(self, running):
        """Whether the floating assistant runs without the fast path that is installed now."""
        try:
            return bool(running) and "AJ_JARVIS_FAST_FILE" not in running.environ()
        except psutil.Error:
            return False

    def _answer(self, text, attachment, image, voice=False):
        text = text.strip()
        if not text:
            raise ValueError("I did not get any words. Type or say your message again.")
        if (size := len(text) + len(attachment)) > 24000:
            raise ValueError(f"This message has {size:,} characters and the limit is 24,000. Send it in smaller parts.")
        if image and (
            attachment
            or not image.startswith("data:image/jpeg;base64,")
            or len(image) > 950000
        ):
            raise ValueError(
                "Use a single screen preview without a document attachment."
            )
        if not attachment and not image:
            smart = self._brain_ready()
            local = self._local(text, smart)
            if local is not None:
                return {"text": local, "route": "Windows"}
            if not routing.screen_request(text) and (steps := self._plain(text, smart)):
                return self._do_plain(text, steps)
            if smart and not routing.screen_request(text) and (planned := self._plan(text)):
                return planned
        with self._lock:
            automatic = self._automatic()
            vision = bool(image) or (
                automatic and not attachment and routing.screen_request(text)
            )
            if vision and not automatic:
                raise ValueError(
                    "Enable automatic routing in AI providers for screen analysis."
                )
            route = ("openrouter" if vision else "groq") if automatic else None
            pid, model, url = self._profile(route)
            epoch = self._chat_epoch
            turns = [] if vision else list(self._turns[-12:])
        name = providers.CATALOG[pid]["name"]
        if not model:
            raise ValueError(
                "Open AI providers and select a model. Local commands are ready."
            )
        key = providers.get_key(pid, url)
        if vision and not image:
            return {
                "preview": True, "model": model, "route": name, "localOnly": not key,
                "cooldown": time.monotonic() < self._vision_retry,
            }
        if vision and not key:
            return self.read_screen_text(image)
        if not key and providers.CATALOG[pid]["keyVariable"] and pid != "custom":
            raise ValueError(
                f"Add your {name} API key in AI providers. Windows commands are available offline."
            )
        if not self._chat_lock.acquire(blocking=False):
            raise ValueError("A model request is already running.")
        try:
            message = text + (
                "\n\nReference selected by Ajay:\n" + attachment if attachment else ""
            )
            if voice and not vision:
                message += ("\n[Voice conversation. Give a natural, direct answer in one or two short sentences. "
                            "If the user speaks Tamil, first answer in Tamil, then write || followed by the same "
                            "answer in spoken English for the English-only voice. Otherwise answer in English. "
                            "No markdown. Never claim that an action was performed.]")
            content = message
            if vision:
                content = [
                    {
                        "type": "text",
                        "text": text.removeprefix("/screen").strip()
                        or "Explain this screen.",
                    },
                    {"type": "image_url", "image_url": {"url": image}},
                ]
            turns.append({"role": "user", "content": content})
            start = time.monotonic()
            try:
                answer, usage = providers.complete(
                    pid,
                    url,
                    model,
                    key,
                    [*brain.context(turns[:-1], 8000, 14000), turns[-1]],
                    fast=automatic
                    and not vision
                    and routing.fast_reasoning(text, attachment),
                )
            except ValueError as exc:
                self._event(
                    "Model request failed", f"{name} · {time.monotonic() - start:.1f}s"
                )
                if vision and image and pid == "openrouter" and isinstance(exc, providers.Unavailable):
                    self._vision_retry = time.monotonic() + 60
                    try:
                        result = self.read_screen_text(image)
                    except ValueError as local:
                        raise ValueError(f"{name} · {exc} {local}") from None
                    with self._lock:
                        if epoch != self._chat_epoch:
                            raise ValueError("Screen request discarded.") from None
                    result["text"] = f"OpenRouter unavailable. {exc}\n\n" + result["text"]
                    return result
                raise ValueError(f"{name} · {exc}") from None
            with self._lock:
                if epoch != self._chat_epoch:
                    raise ValueError(
                        "Conversation cleared or model changed. The previous reply was discarded."
                    )
                if not vision:
                    self._turns = [*turns, {"role": "assistant", "content": answer}][
                        -12:
                    ]
            tokens = usage.get("total_tokens") or (
                usage.get("input_tokens", 0) + usage.get("output_tokens", 0)
            )
            self._event(
                "Model response",
                f"{providers.CATALOG[pid]['name']} · {time.monotonic() - start:.1f}s · {tokens} reported tokens",
            )
            if voice:
                display, _, spoken = answer.partition("||")
                return {"text": display.strip(), "spoken": spoken.strip() or display.strip(), "route": name, "model": model}
            return {"text": answer, "route": name, "model": model}
        finally:
            self._chat_lock.release()

    def read_screen_text(self, image):
        return {"route": "Windows OCR", "text": "Text detected locally\n\n" + read_preview(image)}

    def local_command(self, text):
        result = self._local(text.strip())
        if result is None:
            raise ValueError("A model is busy. Try a Windows command or wait for its reply.")
        self._remember_exchange(text, {"route": "Windows", "text": result})
        return result

    def preview_screen(self):
        if not self._automatic():
            raise ValueError("Enable automatic routing first.")
        return routing.capture_primary(self._window)

    def memory_use(self):
        """RAM in use and the apps that hold most of it. Every process of an app counts towards that app."""
        apps = windows_control.memory_by_app()
        ram = psutil.virtual_memory()
        most = sorted(((size, name) for name, size in apps.items()), reverse=True)[:4]
        return (f"RAM is {ram.percent:.0f}% used: {ram.used / 2**30:.1f} of {ram.total / 2**30:.1f} GB. Most is held by "
                + ", ".join(f"{name} ({size / 2**30:.1f} GB)" for size, name in most) + "." if most else f"RAM is {ram.percent:.0f}% used.")

    def performance(self):
        """What loads the PC now, and the one thing that would help most."""
        busy = windows_control.busy_apps()
        held = windows_control.memory_by_app()
        cpu, ram = min(100, sum(busy.values())), psutil.virtual_memory()
        disk = shutil.disk_usage(os.environ["SystemDrive"] + os.sep)
        days = (time.time() - psutil.boot_time()) / 86400
        battery = psutil.sensors_battery()
        fixed = {"Edge WebView inside other apps", "File Explorer", "AJ JARVIS", "svchost", "dwm", "csrss", "MsMpEng", "services", "lsass"}
        top = sorted(((size, name) for name, size in busy.items() if size >= 1), reverse=True)[:3]
        most = sorted(((size, name) for name, size in held.items()), reverse=True)[:3]
        closable = next((row for row in sorted(((size, name) for name, size in held.items() if name not in fixed), reverse=True)), None)
        lines = [f"Processor {cpu:.0f}%, RAM {ram.percent:.0f}% ({ram.used / 2**30:.1f} of {ram.total / 2**30:.1f} GB), "
                 f"{disk.free / 2**30:.0f} GB free on the system drive"
                 + (f", battery {battery.percent:.0f}%{' and charging' if battery.power_plugged else ''}." if battery else ".")]
        if top:
            lines.append("Busiest: " + ", ".join(f"{name} {size:.0f}%" for size, name in top) + ".")
        if most:
            lines.append("Most RAM: " + ", ".join(f"{name} {size / 2**30:.1f} GB" for size, name in most) + ".")
        advice = []
        if ram.percent >= 80 and closable:
            advice.append(f"RAM is nearly full. Closing {closable[1]} gives back about {closable[0] / 2**30:.1f} GB.")
        if cpu >= 70 and top:
            advice.append(f"{top[0][1]} keeps the processor busy.")
        if disk.free < 0.1 * disk.total:
            advice.append("The system drive is almost full. Open storage settings to clear space.")
        if days >= 7:
            advice.append(f"Windows has run for {days:.0f} days. A restart helps.")
        return "\n".join([*lines, " ".join(advice) or "Nothing stands out. The PC is in good shape."])

    def own_report(self):
        """How Jarvis performed today, from its activity log. The log holds times and skill names, never words."""
        with self._connect() as db:
            rows = db.execute("SELECT title,detail FROM events WHERE at >= ?", (dt.date.today().isoformat(),)).fetchall()
        rows = [tuple(row) for row in rows]
        plans = [detail for title, detail in rows if title == "Jarvis plan"]
        local = [detail for title, detail in rows if title == "Done on this PC"]
        lookups = [detail for title, detail in rows if title == "Looked up online"]
        steps = [found for detail in plans + local for found in re.findall(r"\w+ (ok|failed) \d+ ms", detail)]
        thought = [float(found[1]) for detail in plans if (found := re.match(r"([\d.]+)s thinking", detail))]
        searched = [float(found[1]) for detail in lookups if (found := re.search(r"([\d.]+)s in all", detail))]
        if not plans and not local:
            return "No requests today yet, so there is nothing to measure."
        said = [f"Today: {len(plans) + len(local)} requests, {len(local)} of them done on this PC without a model."]
        if thought:
            said.append(f"Groq took {sum(thought) / len(thought):.1f} s on average and {max(thought):.1f} s at most.")
        if searched:
            said.append(f"{len(searched)} web look-ups took {sum(searched) / len(searched):.1f} s on average.")
        if steps:
            said.append(f"{steps.count('ok')} of {len(steps)} actions worked.")
        failed = sum(title == "Model request failed" for title, _ in rows)
        return " ".join(said + ([f"{failed} model calls failed."] if failed else []))

    def system_info(self, name):
        name = {"status": "system status", "cpu": "performance", "ram": "memory", "disk": "disk space"}.get(name, name)
        if reading := {"memory": self.memory_use, "performance": self.performance, "jarvis": self.own_report}.get(name):
            return reading()
        if name not in {"battery", "disk space", "uptime", "system status", "time", "date"}:
            raise ValueError("That reading is not available.")
        return self._local(name)

    def _local(self, text, smart=False):
        command = windows_control.normalize(text)
        theme = re.fullmatch(
            r"(?:(?:turn|switch|change|set|put|make|enable|activate)(?: on)? )?(?:(?:the |my )?(?:system|windows|computer|pc|laptop) )?"
            r"(?:in)?(?:to )?(?:the )?(dark|light) (?:mode|theme)(?: on)?(?: (?:pannu|podu|maathu|pannunga))?", command)
        if theme:
            try:
                return skills.set_theme(theme[1])
            except (skills.Failed, OSError):
                return "Windows did not change the theme. Try Settings → Personalization → Colors."
        action = windows_control.direct(
            text, command, lambda title, message: self._window.create_confirmation_dialog(title, message)
        )
        if action is not None:
            return action
        started = time.monotonic()

        def confirm_send(title, message):
            nonlocal started
            allowed = self._window.create_confirmation_dialog(title, message)
            started = time.monotonic()  # Time the work, not the reading of the question.
            return allowed
        sent = teams.action(text, self._root(), confirm_send)
        if sent is not None:
            # The recipient and the message stay out of the activity log.
            self._event("Teams message", f"{'Sent' if sent.startswith('Sent ') else 'Not confirmed as sent'} · {time.monotonic() - started:.2f}s")
            return sent
        folder = re.fullmatch(r"create folder (.+)", text, re.I)
        if folder:
            path = safe_path(self._root(), folder[1])
            path.mkdir()
            return f"Created {folder[1]} in your workspace."
        move = re.fullmatch(r"(?:move|rename) file (.+?) to (.+)", text, re.I)
        if move:
            with self._lock:
                root = self._root()
                source, dest = (safe_path(root, name) for name in move.groups())
                if not source.is_file() or source.suffix.lower() not in TEXT:
                    raise ValueError("Select an existing workspace text file.")
                if dest.exists() or dest.suffix.lower() != source.suffix.lower():
                    raise ValueError("Choose a new file name with the same extension.")
                if not self._window.create_confirmation_dialog(
                    "Move workspace file?", f"From {source}\nTo {dest}"
                ):
                    return "Move cancelled."
                safe_path(root, move[1]).rename(safe_path(root, move[2]))
                return f"Moved {move[1]} to {move[2]}."
        if command in {"hi", "hey", "hello", "vanakkam", "வணக்கம்"}:
            return "Hello, Ajay. Try “open Teams”, “open Chrome”, or “system status”."
        if command in {
            "time",
            "current time",
            "what time is it",
            "what's the time",
            "what is the time",
            "today's date",
            "what is today's date",
            "what day is it",
            "date",
        }:
            return dt.datetime.now().strftime("%A, %d %B %Y · %I:%M %p")
        if command in {"help", "/help", "local commands"}:
            return (
                "Try “open Calculator”, “close Notepad”, “open downloads”, “set volume to 30%”, "
                "“brightness up”, “switch to Chrome tab 2”, “search Google for weather”, “system status” or “list files”.\n"
                "Teams: “open Teams, go to [full name] chat and send [message]”.\n"
                "Workspace examples: “create folder Work”, “create note memo.txt: Friday”, "
                "“move file memo.txt to Work/memo.txt”. Use Ask about screen for local OCR or OpenRouter."
            )
        if re.fullmatch(r"(?:(?:check|show|what is|what's|how much is|tell me) )?(?:the |my )?(?:system |pc )?(?:ram|memory)(?: (?:%|percent|percentage|usage|use|used|status))*(?: (?:in|on) (?:my|this|the) (?:system|pc|computer|laptop))?", command):
            return self.memory_use()
        if command in {"system status", "check system status", "/status"}:
            ram = psutil.virtual_memory()
            return (
                f"CPU usage is {psutil.cpu_percent(0.02)}%. "
                f"Memory usage is {ram.used / 2**30:.1f} GB of {ram.total / 2**30:.1f} GB."
            )
        if command in {"list files", "show workspace", "/files"}:
            names = self.files("")
            return "Workspace\n" + (
                "\n".join(x["name"] + ("/" if x["folder"] else "") for x in names)
                or "This folder is empty."
            )
        label = windows_control.requested_app(command)
        if label:
            started = time.monotonic()
            try:
                result = windows_control.launch(label, self._root())
            except OSError:
                raise ValueError(
                    f"Windows couldn't open {label}. Check its Start menu entry."
                ) from None
            self._event(
                "Windows command", f"{result} · {time.monotonic() - started:.2f}s"
            )
            return result
        tabs = re.fullmatch(r"close (?:(?P<one>(?:this|the|current|the current) tab)|(?P<all>(?:all )?(?:the |my |these )?(?:browser )?tabs)"
                            r"|(?:all )?(?:the |my )?(?P<word>[\w.]+) tabs?)", command)
        if tabs:
            word = tabs["word"] or ""
            browser = word if word in {label.casefold() for label in browser_tabs.BROWSERS.values()} else ""
            target = "current" if tabs["one"] else "all" if tabs["all"] or browser else "others" if word == "other" else word
            return browser_tabs.run("close", target, browser,
                                    lambda title, message: self._window.create_confirmation_dialog(title, message))[1]
        named = re.fullmatch(r"(?:open|launch|start) (?:the )?([^,&]{2,60})", command)
        if named and not re.search(r"\b(?:and|then|to|in|on|with)\b", named[1]) and (app := skills.find_app(named[1])):
            os.startfile("shell:AppsFolder\\" + app[1])
            return f"Opened {app[0]}."
        if smart:
            return None if not command.startswith("create note") else self._note(text)
        if re.match(r"^(open|launch|switch to|bring up) ", command) or re.match(
            r"^start .+ (?:and|then) ", command
        ):
            return self.hand_over(text)
        return self._note(text)

    def _note(self, text):
        match = re.fullmatch(r"create note\s+([^:\n]+):\s*(.+)", text, re.I | re.S)
        if match:
            name, body = match.groups()
            self.write_file(name.strip(), body, None)
            return f"Created {name.strip()} in your workspace."
        return None

    def files(self, folder):
        root = self._root()
        directory = safe_path(root, folder) if folder else root
        rows = []
        for path in directory.iterdir():
            name = str(path.relative_to(root))
            try:
                checked = safe_path(root, name)
                if checked.is_dir() or checked.suffix.lower() in TEXT:
                    rows.append(
                        {"name": path.name, "path": name, "folder": checked.is_dir()}
                    )
            except (OSError, ValueError):
                continue
        return sorted(rows, key=lambda x: (not x["folder"], x["name"].casefold()))[
            :1000
        ]

    def choose_workspace(self):
        paths = self._window.create_file_dialog(webview.FileDialog.FOLDER)
        if paths:
            self._set("workspace", str(Path(paths[0]).resolve(strict=True)))
        return str(self._root())

    def read_file(self, name):
        return read_text(safe_path(self._root(), name))

    def write_file(self, name, body, before):
        with self._lock:
            root = self._root()
            if before is not None:
                diff = "\n".join(
                    difflib.unified_diff(before.splitlines(), body.splitlines(), n=1)
                )
                if not self._window.create_confirmation_dialog(
                    "Save file changes?", f"{root / name}\n\n{diff[:1200]}"
                ):
                    return False
            save_text(root, name, body, before, self._data / "Backups")
            self._event("File created" if before is None else "File edited", name)
        return True

    def import_document(self):
        paths = self._window.create_file_dialog(
            webview.FileDialog.OPEN, allow_multiple=False
        )
        if not paths:
            return ""
        path = Path(paths[0])
        body = extract(path).strip()
        if not body:
            raise ValueError("No readable text was found in this document.")
        if len(body) > 1_000_000:
            raise ValueError("Extracted text exceeds one million characters.")
        with self._connect() as db:
            for start in range(0, len(body), 1800):
                db.execute(
                    "INSERT INTO library(name,body) VALUES (?,?)",
                    (path.name, body[start : start + 1800]),
                )
        self._event("Document indexed", path.name)
        return path.name

    def knowledge(self, query):
        terms = re.findall(r"[^\W_]+", query, re.UNICODE)[:12]
        with self._connect() as db:
            if terms:
                rows = db.execute(
                    "SELECT rowid,name,body FROM library WHERE library MATCH ? ORDER BY rank LIMIT 25",
                    (" OR ".join('"' + term + '"*' for term in terms),),
                ).fetchall()
            else:
                rows = db.execute(
                    "SELECT rowid,name,body FROM library ORDER BY rowid DESC LIMIT 25"
                ).fetchall()
        return [{"id": i, "name": name, "body": body} for i, name, body in rows]

    def forget_document(self, name):
        with self._connect() as db:
            db.execute("DELETE FROM library WHERE name=?", (name,))
        return True

    def memories(self):
        with self._connect() as db:
            return [
                {"id": i, "name": n, "body": b}
                for i, n, b in db.execute(
                    "SELECT id,name,body FROM memory ORDER BY id DESC"
                )
            ]

    def export_memory(self):
        path = self._window.create_file_dialog(
            webview.FileDialog.SAVE, save_filename="AJ Jarvis memories.json"
        )
        if not path:
            return False
        target = Path(path if isinstance(path, str) else path[0])
        target.write_text(
            json.dumps(self.memories(), ensure_ascii=False, indent=2), encoding="utf-8"
        )
        return True

    def save_memory(self, ident, name, body):
        if not name.strip() or not body.strip() or len(body) > 12000:
            raise ValueError("Enter a title and a memory under 12,000 characters.")
        with self._connect() as db:
            if ident is None:
                db.execute("INSERT INTO memory(name,body) VALUES (?,?)", (name, body))
            else:
                db.execute(
                    "UPDATE memory SET name=?, body=? WHERE id=?", (name, body, ident)
                )
        return True

    def forget_memory(self, ident):
        with self._connect() as db:
            db.execute("DELETE FROM memory WHERE id=?", (ident,))
        return True

    def history(self):
        with self._connect() as db:
            return [
                {"at": at, "title": t, "detail": d}
                for at, t, d in db.execute(
                    "SELECT at,title,detail FROM events ORDER BY id DESC LIMIT 100"
                )
            ]

    def _overlay_config(self, running):
        """The settings file of the engine that is running now."""
        folder = Path(running.environ()["OPENSKYDIVE_HOME"]).resolve()
        if folder.parent != (self._data / "Overlay").resolve():
            raise ValueError("Not a Jarvis session.")
        return json.loads((folder / "settings.json").read_text("utf-8"))

    def hand_over(self, text):
        """Start a multi-step task in the running desktop engine, in the mode the person chose there."""
        running = self._running_overlay(engine_executable())
        if not running:
            return (
                "This multi-step task needs desktop automation. Choose Computer control → Start desktop, then try again. "
                "For a direct launch, try “open Teams” or “open VS Code”."
            )
        try:
            mode = self._overlay_config(running).get("mode")
        except (psutil.Error, KeyError, OSError, TypeError, AttributeError, ValueError):
            mode = None
        # run_task takes act, dry or guide. Background keeps its own setting under act. Anything unknown only plans.
        mode = {"act": "act", "background": "act", "guide": "guide"}.get(mode, "dry")
        if not self._window.create_confirmation_dialog(
            "Start this desktop task?", f"{text[:800]}\n\nMode: {'Dry run' if mode == 'dry' else mode.title()}"
        ):
            return "Cancelled. The task was not started."
        outcome = handoff.run(text, mode)
        self._event("Desktop task handed over", outcome)
        return {
            "started": "Started in desktop automation. Follow it in the floating bar. Esc Esc stops it.",
            "busy": "Desktop automation is already running a task. Finish or stop it first.",
            "rejected": "Desktop automation turned this task down. Check its bar for the reason.",
            "unanswered": "Desktop automation did not answer. Check its bar before trying again.",
        }.get(outcome, (
            "To start this multi-step task from here, turn on “Let other agents use openSkydive (MCP)” once in the desktop "
            "assistant: Settings → Privacy and safety. Until then, press Ctrl + Alt + O and enter the task there."
        ))

    def _saved_overlay(self):
        folder = self._data / "Overlay"
        paths = sorted(
            folder.glob("*/settings.json"),
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )
        for path in paths:
            try:
                config = json.loads(path.read_text("utf-8"))
                model = config.get("model") or {}
                if model.get("provider") != "demo" and model.get("model"):
                    return path.parent, config
            except (OSError, ValueError, AttributeError):
                continue
        return None

    def overlay_status(self):
        saved = self._saved_overlay()
        if not saved:
            return ""
        _, config = saved
        model = config["model"]
        return f"{model['provider']} / {model['model']} · {config.get('mode', 'act').upper()}"

    def _desktop_route(self):
        return self._profile("openrouter" if self._automatic() else None)

    def _running_overlay(self, exe):
        if not exe:
            return None
        if self._overlay is not None and self._overlay.poll() is None:
            try:
                return psutil.Process(self._overlay.pid)
            except psutil.NoSuchProcess:
                pass
        for proc in psutil.process_iter(["name"]):
            if (proc.info["name"] or "").lower() != exe.name.lower():
                continue
            try:
                if os.path.normcase(proc.exe()) == os.path.normcase(str(exe)):
                    return proc
            except psutil.NoSuchProcess:
                continue
            except psutil.AccessDenied:
                raise ValueError("Cannot verify the running desktop assistant.")
        return None

    def desktop_state(self):
        with self._lock:
            pid, model, url = self._desktop_route()
            entry = providers.CATALOG[pid]
            exe = engine_executable()
            running = self._running_overlay(exe)
            ready = bool(exe and model and url and (
                not entry["keyVariable"] or pid == "custom" or providers.get_key(pid, url)
            ))
            live = ""
            if running:
                live = "Running · session details unavailable"
                try:
                    config = self._overlay_config(running)
                    active = config["model"]
                    live = f"{active['provider']} / {active['model']} · {config['mode'].upper()}"
                except (psutil.Error, KeyError, OSError, TypeError, AttributeError, ValueError):
                    pass
            return {
                "running": bool(running), "live": live, "ready": ready,
                "linked": self._get("startDesktop", True), "old": self._desktop_is_old(running),
                "next": f"{entry['name']} / {model or 'Select a model'}",
            }

    def set_start_desktop(self, enabled):
        self._set("startDesktop", bool(enabled))
        return bool(enabled)

    def start_linked_desktop(self):
        with self._lock:
            state = self.desktop_state()
            if not state["linked"] or not state["ready"] or state["running"]:
                return ""
            return self.desktop(False)

    def desktop(self, demo, resume=False):
        # Older dashboard clients can still pass resume. Never revive stale
        # provider settings or an old Act session through that entry point.
        exe = engine_executable()
        if not exe:
            raise ValueError("Desktop engine missing. Run the project setup script.")
        with self._lock:
            if self._running_overlay(exe):
                raise ValueError(
                    "The desktop assistant is running. Use Ctrl + Alt + O. "
                    "Finish your task and quit from the tray to apply new settings."
                )
            pid, model, url = ("demo", "scripted", "") if demo else self._desktop_route()
            if not model:
                raise ValueError("Save a vision-capable model in AI providers first.")
            return self._launch_overlay(exe, pid, model, url)

    def _launch_overlay(self, exe, pid, model, url):
        native = pid in {
            "openai",
            "openrouter",
            "anthropic",
            "deepseek",
            "google",
            "ollama",
            "lmstudio",
            "demo",
        }
        home = (
            self._data
            / "Overlay"
            / (pid + hashlib.sha256(url.encode()).hexdigest()[:12])
        )
        if pid == "demo":
            home = self._data / "Overlay" / "practice"
            previous = home / "settings.json"
            if (
                previous.exists()
                and json.loads(previous.read_text("utf-8"))
                .get("model", {})
                .get("provider")
                != "demo"
            ):
                raise ValueError(
                    "This demo folder contains a real provider. Its settings were left unchanged."
                )
        home.mkdir(parents=True, exist_ok=True)
        settings_path = home / "settings.json"
        config = (
            json.loads(settings_path.read_text("utf-8"))
            if settings_path.exists()
            else {}
        )
        selected = {"provider": pid if native else "custom", "model": model}
        # Keep the choices made in the engine's own settings only when
        # reopening that same configured model and endpoint.
        same = (
            pid != "demo" and config.get("model") == selected
            and config.get("taskModel") == "configured"
            and (native or config.get("customAddress") == url)
        )
        config.update(
            model=selected,
            taskModel="configured",
            mode="act" if same and config.get("mode") == "act" else "dry",
            confirmAll=not same or config.get("confirmAll") is not False,
            confirmRisky=not same or config.get("confirmRisky") is not False,
            pauseOnInput=True,
            keepListening=False,
            micOn=False,
            voiceOn=False,
            voiceSource="dictation",
            voiceApprovals=False,
            setupSeen=True,
            checkUpdates=False,
        )
        bindings = config.setdefault("shortcuts", {})
        if bindings.get("toggle", "Alt+Space") in {"Alt+Space", "Ctrl+Shift+Space"}:
            bindings["toggle"] = "Ctrl+Alt+O"
        env = os.environ.copy()
        # Pass only the selected route's credential to the child process.
        for provider in providers.CATALOG.values():
            if provider.get("keyVariable"):
                env.pop(provider["keyVariable"], None)
        env.pop("OPENSKYDIVE_API_BASE", None)
        env.pop("OPENSKYDIVE_API_KEY", None)
        env["OPENSKYDIVE_HOME"] = str(home)
        env["AJ_JARVIS_FAST_FILE"] = str(self._data / "fast.json")
        if pid != "demo":
            key = providers.get_key(pid, url)
            providers.validate_selection(pid, url, model, key)
            if not key and providers.CATALOG[pid]["keyVariable"] and pid != "custom":
                raise ValueError(
                    "Save the provider key before opening desktop control."
                )
            if native:
                variable = providers.CATALOG[pid]["keyVariable"]
                if variable and key:
                    env[variable] = key
            else:
                config["customAddress"] = url
                env.update(OPENSKYDIVE_API_BASE=url, OPENSKYDIVE_API_KEY=key)
        temp = settings_path.with_suffix(".tmp")
        temp.write_text(json.dumps(config), "utf-8")
        os.replace(temp, settings_path)
        self._overlay = subprocess.Popen([str(exe)], env=env, cwd=exe.parent)
        self._event("Desktop overlay opened", f"{pid} · {config.get('mode', 'act')}")
        mode = "Act" if config["mode"] == "act" else "Dry run"
        return f"Desktop automation started in {mode}. Open with {bindings['toggle']}."

    def compact_view(self, compact):
        hwnd = self._window.native.Handle.ToInt64()
        if win32gui.IsIconic(hwnd):
            win32gui.ShowWindow(hwnd, 9)
        if compact and not self._normal_bounds:
            maximized = win32gui.IsZoomed(hwnd) if hasattr(win32gui, "IsZoomed") else win32gui.GetWindowPlacement(hwnd)[1] == 3
            if maximized:
                win32gui.ShowWindow(hwnd, 9)
            left, top, right, bottom = win32gui.GetWindowRect(hwnd)
            self._normal_bounds = (left, top, right-left, bottom-top, maximized)
            scale = (windows_control.ctypes.windll.user32.GetDpiForWindow(hwnd) or 96) / 96
            win32gui.SetWindowPos(hwnd, -1, left, top, round(500*scale), round(605*scale), 64)
        elif not compact and self._normal_bounds:
            x, y, width, height, maximized = self._normal_bounds
            win32gui.SetWindowPos(hwnd, -2, x, y, width, height, 64)
            if maximized:
                win32gui.ShowWindow(hwnd, 3)
            self._normal_bounds = None
        self._opened_at = time.monotonic()
        self._window.show()
        realign_webview(hwnd)
        return bool(self._normal_bounds)

    def hide_compact(self):
        if self._normal_bounds:
            self.leave_screen()

    def leave_screen(self):
        """Take the window off the screen and the taskbar. With Hey Jarvis on, the phrase or opening the app brings it back."""
        if self.hands_free_enabled():
            self._window.hide()
        else:
            self._window.minimize()

    def rest(self):
        """Called by the page after a minute without a sign of the person. True when the window went away."""
        if not self.hands_free_enabled() or time.monotonic() - self._opened_at < IDLE_SECONDS:
            return False
        self._window.hide()
        return True

    def dictate(self):
        script = """Add-Type -AssemblyName System.Speech
$r = New-Object System.Speech.Recognition.SpeechRecognitionEngine
$r.LoadGrammar((New-Object System.Speech.Recognition.DictationGrammar))
$r.SetInputToDefaultAudioDevice()
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
try { $r.Recognize([TimeSpan]::FromSeconds(8)).Text } finally { $r.Dispose() }"""
        result = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
            capture_output=True,
            creationflags=subprocess.CREATE_NO_WINDOW,
            timeout=20,
        )
        if result.returncode or not result.stdout.strip():
            raise ValueError(
                "No speech recognized. Check your Windows microphone and installed speech language."
            )
        return result.stdout.decode("utf-8").strip()

    def connection_state(self):
        return {service: bool(self._get("mcp-" + service)) for service in google_mcp.SERVICES}

    def google_connect(self, service):
        if service not in google_mcp.SERVICES:
            raise ValueError("Unknown service.")
        paths = self._window.create_file_dialog(webview.FileDialog.OPEN, allow_multiple=False,
                                                 file_types=("Desktop OAuth client (*.json)",))
        if not paths:
            return False
        try:
            grant = google_mcp.authorize(paths[0], service)
        except Exception:
            raise ValueError("Sign-in not completed. Check your Google Desktop OAuth client and consent screen.") from None
        self._set("mcp-" + service, grant)
        return True

    def google_disconnect(self, service):
        if service in google_mcp.SERVICES:
            self._set("mcp-" + service, None)

    def google_updates(self, service):
        if service not in google_mcp.SERVICES:
            raise ValueError("Unknown service.")
        grant = self._get("mcp-" + service)
        if not grant:
            return "Connect " + service + " on the Apps page first."
        try:
            return google_mcp.updates(service, grant)
        except Exception:
            return "Could not refresh " + service + ". Check the Google MCP service, network and account access."

    def hands_free_enabled(self):
        return self._get("hands-free", False)

    def set_hands_free(self, enabled):
        handsfree.startup(bool(enabled))
        self._set("hands-free", bool(enabled))
        if not enabled:
            self.stop_wake()
        return bool(enabled)

    def voice_cloud(self):
        return self._get("voice-cloud", False)

    def voice_settings(self, cloud):
        self._set("voice-cloud", bool(cloud))
        self.stop_wake()

    def voice_meter(self):
        return self._voice_level

    def talk(self):
        """One spoken turn from the Talk button, without the wake phrase."""
        if not (self.voice_cloud() and providers.get_key("groq", providers.endpoint("groq"))):
            return self.dictate()
        self._cancel_voice.clear()

        def cancelled():
            return self._cancel_voice.is_set() or self._hotkey_stop.is_set()
        try:
            pcm = speech_turn.record(cancelled, lambda value: setattr(self, "_voice_level", value))
        except Exception:
            raise ValueError("Microphone unavailable. Check your Windows default input device.") from None
        # None is silence. An empty answer means a voice was heard but no words, so Jarvis can ask again.
        if not pcm or cancelled():
            return None
        return skills.tidy(speech_turn.finish(speech_turn.transcribe(pcm), cancelled, lambda value: setattr(self, "_voice_level", value)))

    def capture_question(self):
        proc = self._wake
        if proc is None or not self.voice_cloud():
            return None
        def cancelled():
            return self._wake is not proc or self._hotkey_stop.is_set()
        try:
            pcm = speech_turn.record(cancelled, lambda value: setattr(self, "_voice_level", value))
        except Exception:
            raise ValueError("Microphone unavailable. Check your Windows default input device.") from None
        if not pcm or cancelled():
            return None
        words = skills.tidy(speech_turn.finish(speech_turn.transcribe(pcm), cancelled, lambda value: setattr(self, "_voice_level", value)))
        return None if cancelled() else words

    def ask_voice(self, words):
        text = speech_turn.command(words)
        if windows_control.normalize(text) in {"gmail updates", "unread emails", "check gmail", "drive updates", "recent files", "recent drive files"}:
            return self.ask(text)
        result = self._answer(text, "", "", voice=True)
        if not result.get("preview") and not result["route"].endswith("MCP"):
            self._remember_exchange(words, result)
        return result

    def tamil_voice(self):
        """Whether Windows has a voice that reads Tamil."""
        import pythoncom
        pythoncom.CoInitialize()
        try:
            return voices.tamil() is not None
        finally:
            pythoncom.CoUninitialize()

    def add_tamil_voice(self):
        """Open the Windows page where the person can add Tamil. Jarvis installs nothing by itself."""
        os.startfile("ms-settings:regionlanguage")

    def voice_reply(self, text, shown=""):
        """Say a reply. ``shown`` is the text on the screen, which a Tamil voice reads when it is in Tamil."""
        import pythoncom
        import win32com.client
        tamil = None
        if voices.has_tamil(shown) or voices.has_tamil(text):
            pythoncom.CoInitialize()
            tamil = voices.tamil()
            text = shown if tamil is not None and voices.has_tamil(shown) else text
        text = re.sub(r"https?://\S+|[`*#_]", "", text)[:900]
        if not text.strip():
            return
        self.stop_speech()
        self._cancel_voice.clear()
        pythoncom.CoInitialize()
        try:
            speaker = win32com.client.Dispatch("SAPI.SpVoice")
            speaker.Rate = 1
            if tamil is not None:
                speaker.Voice = tamil
            speaker.Speak(text, 1 | 16)  # Async, literal text
            while not speaker.WaitUntilDone(60):
                if self._cancel_voice.is_set() or self._hotkey_stop.is_set():
                    speaker.Speak("", 3)
                    break
        finally:
            pythoncom.CoUninitialize()

    def voice_event(self, resume=False):
        with self._lock:
            if not self.hands_free_enabled() or self._hotkey_stop.is_set():
                return "STOP"
            if self._wake is None:
                self._wake = handsfree.start(self.voice_cloud())
            proc = self._wake
        if resume:
            if self._speech:
                try:
                    self._speech.wait(timeout=75)
                except subprocess.TimeoutExpired:
                    self.stop_speech()
            if self._wake is not proc:
                return "STOP"
            proc.stdin.write({"again": b"AGAIN\n", "sleep": b"SLEEP\n"}.get(resume, b"NEXT\n"))
            proc.stdin.flush()
        event = proc.stdout.readline().decode("utf8", "replace").strip()
        self._waiting = event == "READY" or event.startswith("NEAR ")
        if event.startswith("NEAR ") and time.monotonic() - self._near_at > 60:
            self._near_at = time.monotonic()
            self._event("Wake phrase not sure", event[5:] + "% sure")  # never the words
        if self._wake is not proc:
            return "STOP"
        if not event:
            self.stop_wake()
            raise ValueError("Voice stopped. Check Windows microphone access and the installed speech language.")
        return event

    def mind_microphone(self, every=5):
        """Start the listener afresh after sleep and when Windows changes the default microphone. It stays on the old one by itself."""
        import pythoncom
        pythoncom.CoInitialize()
        try:
            known, seen = handsfree.microphone(), time.time()
            while not self._hotkey_stop.wait(every):
                now, slept = handsfree.microphone(), time.time() - seen > every + 20
                seen = time.time()
                if (now != known or slept) and not self._waiting:
                    if slept:
                        known = None  # after the conversation
                    continue
                if now != known or slept:
                    known = now
                    if now:
                        self._waiting = False
                        self.stop_wake()  # the page starts a new one
        finally:
            pythoncom.CoUninitialize()

    def exit_jarvis(self):
        self._hotkey_stop.set()
        self._window.destroy()


    def listen_for_wake(self):
        script = """$ErrorActionPreference='Stop'
Add-Type -AssemblyName System.Speech
$r=New-Object System.Speech.Recognition.SpeechRecognitionEngine
try {
  $r.LoadGrammar([System.Speech.Recognition.Grammar]::new([System.Speech.Recognition.GrammarBuilder]::new('Hey Jarvis')))
  $r.SetInputToDefaultAudioDevice()
  $wake=$r.Recognize([TimeSpan]::FromSeconds(30))
  if ($wake -and $wake.Confidence -ge 0.65) {
    $r.UnloadAllGrammars()
    $r.LoadGrammar([System.Speech.Recognition.DictationGrammar]::new())
    [Console]::OutputEncoding=[Text.UTF8Encoding]::new($false)
    $r.Recognize([TimeSpan]::FromSeconds(8)).Text
  }
} finally { $r.Dispose() }"""
        with self._lock:
            if self._wake and self._wake.poll() is None:
                raise ValueError("Wake listening is already active.")
            proc = subprocess.Popen(
                ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
            self._wake = proc
        try:
            audio_text, _ = proc.communicate(timeout=50)
            if proc.returncode:
                with self._lock:
                    if self._wake is not proc:
                        return ""
                raise ValueError(
                    "Windows speech recognition could not start. Check the microphone and installed speech language."
                )
            return audio_text.decode("utf-8").strip()
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()
            with self._lock:
                if self._wake is proc:
                    self._wake = None

    def stop_wake(self):
        with self._lock:
            if self._wake and self._wake.poll() is None:
                self._wake.terminate()
            self._wake = None
        return True

    def speak(self, text, shown=""):
        if (voices.has_tamil(shown) or voices.has_tamil(text)) and self.tamil_voice():
            threading.Thread(target=self.voice_reply, args=(text, shown or text), name="read-aloud", daemon=True).start()
            return True
        self.stop_speech()
        script = "Add-Type -AssemblyName System.Speech; $s=New-Object System.Speech.Synthesis.SpeechSynthesizer; [Console]::InputEncoding=[Text.UTF8Encoding]::new($false); $s.Speak([Console]::In.ReadToEnd()); $s.Dispose()"
        with self._lock:
            self._speech = subprocess.Popen(
                ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
                stdin=subprocess.PIPE,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
            self._speech.stdin.write(text[:8000].encode("utf-8"))
            self._speech.stdin.close()
        return True

    def stop_speech(self):
        self._cancel_voice.set()
        with self._lock:
            if self._speech and self._speech.poll() is None:
                self._speech.terminate()
        return True


def main():
    if "--check-voice" in sys.argv:
        raise SystemExit(handsfree.check())
    import win32api, win32event
    instance = win32event.CreateMutex(None, False, r"Local\AJJarvisDashboard")
    running = win32api.GetLastError() == 183
    reopened = win32event.CreateEvent(None, False, False, r"Local\AJJarvisReopened")
    if running:
        if "--background" not in sys.argv:
            win32event.SetEvent(reopened)
        # A background listener already owns the shortcut and microphone.
        import win32process
        def restore(hwnd, _):
            if win32gui.GetWindowText(hwnd) == "AJ JARVIS":
                try:
                    pid = win32process.GetWindowThreadProcessId(hwnd)[1]
                    if os.path.samefile(psutil.Process(pid).exe(), sys.executable):
                        win32gui.ShowWindow(hwnd, 9)
                        win32gui.SetForegroundWindow(hwnd)
                except (psutil.Error, OSError, win32gui.error):
                    pass
        win32gui.EnumWindows(restore, None)
        return
    api = Assistant()
    html = (
        (ASSETS / "index.html")
        .read_text("utf-8")
        .replace("/*STYLE*/", (ASSETS / "style.css").read_text("utf-8"))
        .replace("/*SCRIPT*/", (ASSETS / "ui.js").read_text("utf-8"))
    )
    api._window = webview.create_window(
        "AJ JARVIS",
        html=html,
        js_api=api,
        width=1210,
        height=820,
        min_size=(435, 480),
        hidden="--background" in sys.argv and api.hands_free_enabled(),
        background_color="#0a121e",
        text_select=True,
    )
    def on_restore():
        realign_webview(api._window.native.Handle.ToInt64())

    def on_closing():
        if not api._hotkey_stop.is_set() and api.hands_free_enabled():
            api._window.hide()
            return False

    api._window.events.closing += on_closing
    api._window.events.restored += on_restore
    api._window.events.maximized += on_restore
    api._window.events.closed += api.stop_speech
    api._window.events.closed += api.stop_wake
    api._window.events.closed += api._hotkey_stop.set
    skills.warm_apps()
    threading.Thread(target=api.watch_reopen, args=(reopened,), name="reopen", daemon=True).start()
    threading.Thread(target=api.mind_microphone, name="microphone", daemon=True).start()
    door = None
    try:
        door = fast_server.FastServer(DATA / "fast.json", api.fast_plan, api.fast_step)
        api._window.events.closed += door.close
    except OSError:
        pass  # The desktop assistant then works by itself, as before.
    webview.start(shared.shortcuts, (api._window, api._hotkey_stop), gui="edgechromium", private_mode=True)
    if api._restarting:
        win32api.CloseHandle(instance)  # Else the new process would find this one and leave.
        subprocess.Popen([sys.executable] if getattr(sys, "frozen", False) else [sys.executable, *sys.argv])

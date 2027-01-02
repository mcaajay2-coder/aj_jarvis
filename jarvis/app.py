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
from jarvis import windows_control, shared, google_mcp, handsfree, speech_turn, teams, handoff, hearing, brain, skills, browser_tabs, fast_server, quick, web, phrases, voices, sarvam, gemini, floating
from jarvis.ocr import read_preview
from jarvis.workspace import TEXT, extract, read_text, safe_path, save_text

ASSETS = Path(__file__).resolve().parent
PROJECT = ASSETS.parent
DATA = Path(os.environ["LOCALAPPDATA"]) / "AJ Jarvis"
IDLE_SECONDS = 60
ANSWER_SECONDS = 90  # a question about a message waits this long for yes or no
KEPT = 5  # exchanges of an earlier run that a new one starts with
YES = re.compile(r"(?:yes|yeah|yep|ok|okay|sure|correct|right|send|send it|go ahead|aama?|aamam?|seri|sari|anuppu|ஆமா|ஆமாம்|ஆம்|சரி|ஓகே|அனுப்பு|அனுப்புங்க|எஸ்)(?:[ ,]+(?:yes|ok|send|send it|please|anuppu|அனுப்பு|அனுப்புங்க|pannu|பண்ணு))?", re.I)
NO = re.compile(r"(?:no|nope|cancel|stop|don'?t|don'?t send|do not send|illa|illai|vend?aam|vendam|இல்ல|இல்லை|வேண்டாம்|நோ|கேன்சல்)(?:[ ,]+(?:no|cancel|don'?t send|வேண்டாம்|vendam))?", re.I)
# Words with which a person asks for a message. Without one nothing is sent unasked, whatever the plan says.
SENDS = re.compile(r"\b(?:send|sent|message|msg|(?:tell|ask)(?! (?:me|us)\b)|text|reply|inform|say|write|whats ?app|teams|anupp\w*|soll\w*)\b|அனுப்ப|சொல்ல|மெசேஜ்|செய்தி", re.I)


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
        self._sarvam_rests, self._sarvam_trouble = 0.0, ""
        self._cancel_voice = threading.Event()
        self._window = None
        self._turns = []
        self._turn_at = 0.0
        self._recalled = False
        self._floating = None  # the spoken request that the floating assistant works on
        self._asked = None  # a message that waits for yes or no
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
                CREATE TABLE IF NOT EXISTS people(app TEXT, heard TEXT, name TEXT NOT NULL, PRIMARY KEY(app,heard));
            """)
            if "told" not in {row[1] for row in db.execute("PRAGMA table_info(memory)")}:
                db.execute("ALTER TABLE memory ADD COLUMN told INTEGER NOT NULL DEFAULT 0")  # 1: goes along with every request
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
            self.clear_chat()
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
            self._asked, self._recalled = None, True
            self._set("chat-since", int(time.time() * 1000))
        return True

    def _recall(self):
        """Start with the last exchanges of the previous run, so that a restart does not end a conversation."""
        with self._lock:
            if self._recalled:
                return
            self._recalled = True
            # Older than half a day is another conversation.
            since = max(self._get("chat-since", 0), int((time.time() - 43200) * 1000))
            with self._connect() as db:
                kept = shared.last_exchanges(db, since, KEPT)
            self._turns[:0] = [turn for question, answer in kept
                               for turn in ({"role": "user", "content": question}, {"role": "assistant", "content": answer})]

    def _keep(self, text, answer, epoch):
        with self._lock:
            if epoch == self._chat_epoch:
                self._turns = [*self._turns, {"role": "user", "content": text}, {"role": "assistant", "content": answer}][-40:]
                self._turn_at = time.monotonic()

    def _expects(self):
        """Whether Jarvis has just asked something, so that "Hi" can be the answer and not a greeting."""
        with self._lock:
            return bool(self._turns and time.monotonic() - self._turn_at < 180 and self._turns[-1]["role"] == "assistant"
                        and isinstance(self._turns[-1]["content"], str) and "?" in self._turns[-1]["content"][-300:])

    def _facts(self):
        with self._connect() as db:
            rows = db.execute("SELECT name,body FROM memory WHERE told=1 ORDER BY id DESC LIMIT 20").fetchall()
        return [f"{name}: {body}"[:160] for name, body in rows][::-1]

    def remember(self, name, fact, said):
        """Keep a fact that goes along with every later request."""
        if not name or not fact:
            raise skills.Failed("Tell me what to remember.")
        if not re.search(r"\b(?:remember|note|keep in mind|don'?t forget|save|nyabagam|gnabagam|ninaiv\w*)\b|ஞாபக|நினைவ|மறக்காத|சேவ்|நோட்", said, re.I):
            raise skills.Failed("I only keep what you ask me to remember.")
        if re.search(r"\b(?:password|passcode|otp|pin|cvv|card number|api key)\b|பாஸ்வேர்ட்", name + " " + fact, re.I):
            raise skills.Failed("I don't keep passwords, PINs or card numbers.")
        with self._connect() as db:
            db.execute("DELETE FROM memory WHERE told=1 AND name=? COLLATE NOCASE", (name[:80],))
            db.execute("INSERT INTO memory(name,body,told) VALUES (?,?,1)", (name[:80], fact[:300]))
        return f"I will remember: {fact[:300]}"

    def message_settings(self):
        with self._connect() as db:
            people = db.execute("SELECT app,heard,name FROM people ORDER BY name,app").fetchall()
        return {"direct": self._get("send-directly", False), "people": [dict(zip(("app", "heard", "name"), row)) for row in people]}

    def send_directly(self, enabled):
        """Whether Jarvis sends a message that was asked for without asking once more."""
        self._set("send-directly", bool(enabled))

    def forget_person(self, app, heard):
        with self._connect() as db:
            db.execute("DELETE FROM people WHERE app=? AND heard=?", (app, heard))

    def _asked_for(self, person, said):
        """Whether the newest message, or the one that Jarvis asked back about, asks to send something, and the user named this
        person. A plan alone is not enough: an earlier answer can quote a web page."""
        with self._lock:
            words = [turn["content"] for turn in self._turns if turn["role"] == "user" and isinstance(turn["content"], str)][-KEPT:] + [said]
        asking = words[-3:] if self._expects() else [said]
        name = hearing.shape(person).replace("a", "")
        return (bool(name) and any(name in hearing.shape(text).replace("a", "") for text in words)
                and any(SENDS.search(text) for text in asking))

    def send_message(self, app, person, body, said, confirm=None):
        """Send one message on Teams or WhatsApp. Without ``confirm`` a doubt becomes a question in the chat."""
        heard, body = " ".join(person.split()), " ".join(body.split())
        if not heard or not body:
            raise skills.Failed("Tell me who gets the message and what it says.")
        with self._connect() as db:
            row = db.execute("SELECT name FROM people WHERE app=? AND heard=?", (app, heard.casefold())).fetchone()
        name = row[0] if row else heard
        if self._get("send-directly", False) and self._asked_for(heard, said):
            return self._send(app, name, body, heard, confirm)
        if confirm is None:
            if self._asked_for(heard, said):
                # Find the chat first, so that one question holds the right name.
                found, trouble = teams.find(app, name, self._root())
                if trouble:
                    return trouble
                name = found
            return self._ask_to_send(app, name, body, heard, f"Send this to {name} on {app}? “{body}”")
        if not confirm(f"Send this {app} message?", f"To: {name}\n\n{body}"):
            return "Cancelled. Nothing was sent."
        return self._send(app, name, body, heard, confirm)

    def _ask_to_send(self, app, name, body, heard, question):
        with self._lock:
            self._asked = {"app": app, "name": name, "body": body, "heard": heard, "until": time.monotonic() + ANSWER_SECONDS}
        # Spoken, every word delays the answer. The whole message is on the screen.
        spoken = f"Send “{body}” to {name}?" if len(body.split()) <= 8 else f"Send it to {name}?"
        return {"text": question + " Say yes or no.", "spoken": spoken, "asks": True}

    def _send(self, app, name, body, heard, confirm=None):
        started = time.monotonic()
        try:
            sent = teams.send(app, name, body, self._root())
        except teams.Unsure as close:
            self._event(f"{app} message", f"Asked about the name · {time.monotonic() - started:.2f}s")
            if confirm is None:
                return self._ask_to_send(app, close.name, body, heard, f"Did you mean {close.name}? I will send “{body}” on {app}.")
            if not confirm(f"Send this {app} message?", f"To: {close.name}\n\n{body}"):
                return "Cancelled. Nothing was sent."
            name = close.name
            try:
                sent = teams.send(app, name, body, self._root())
            except teams.Unsure as other:
                sent = str(other)
        done = sent.startswith("Sent to ")
        # The recipient and the message stay out of the activity log.
        self._event(f"{app} message", f"{'Sent' if done else 'Not confirmed as sent'} · {time.monotonic() - started:.2f}s")
        if done and heard.casefold() != name.casefold():
            with self._connect() as db:
                db.execute("INSERT OR REPLACE INTO people VALUES (?,?,?)", (app, heard.casefold(), name))
        return {"text": sent, "spoken": f"Sent to {name}."} if done else sent

    def _settle(self, text):
        """Take yes or no for the message that waits. None when this is something else, which also drops the message."""
        with self._lock:
            waits, self._asked, epoch = self._asked, None, self._chat_epoch
        if not waits or time.monotonic() > waits["until"]:
            return None
        words = " ".join(re.sub(r"[.,!?\"“”]+", " ", text).split())
        if NO.fullmatch(words):
            done = "Cancelled. Nothing was sent."
        elif YES.fullmatch(words):
            done = self._send(waits["app"], waits["name"], waits["body"], waits["heard"])
        else:
            return None
        more = done if isinstance(done, dict) else {"text": done}
        self._keep(text, more["text"], epoch)
        return {"text": more["text"], "route": waits["app"], "spoken": more.get("spoken") or more["text"]}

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
            found, used = brain.plan(text, turns, model, url, providers.get_key("groq", url), self._facts())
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
        meant = found.get("understood") or text
        if len(meant) > 2 * len(text) + 60:  # a correction, not another message
            meant = text
        with self._lock:
            if epoch != self._chat_epoch:
                raise ValueError("Conversation cleared or model changed. The previous reply was discarded.")
        done = skills.run_all(
            found["steps"], said=text, workspace=self._root(), app=self, inline=True,
            confirm=lambda title, message: self._window.create_confirmation_dialog(title, message),
        )
        results = " ".join(step["text"] for step in done)
        # "Let me check." says nothing more once the answer is there.
        checked = bool(done) and all(step["do"] == "look_up" and step["ok"] or step["do"] in {"teams_message", "whatsapp_message", "remember"} for step in done)
        answer = "\n".join(filter(None, ["" if checked else found["reply"], results]))
        self._keep(meant, answer, epoch)
        # Skill names and times only: the words of the request stay out of the activity log.
        self._event("Jarvis plan", f"{thought:.2f}s thinking · " + (
            ", ".join(f"{step['do']} {'ok' if step['ok'] else 'asked' if step.get('asks') else 'failed'} {step['ms']} ms" for step in done) or "answered"))
        return {"text": answer, "reply": "" if checked else found["reply"], "understood": meant, "steps": done, "route": "Groq", "model": used,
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
        done = skills.run_all(steps, said=text, workspace=self._root(), app=self, inline=True,
                              confirm=lambda title, message: self._window.create_confirmation_dialog(title, message))
        answer = "\n".join(step["text"] for step in done)
        self._keep(text, answer, epoch)
        self._event("Done on this PC", ", ".join(f"{step['do']} {'ok' if step['ok'] else 'asked' if step.get('asks') else 'failed'} {step['ms']} ms" for step in done))
        return {"text": answer, "reply": "", "steps": done, "route": "Groq" if any(step["do"] == "look_up" for step in done) else "Windows",
                "spoken": " ".join(step.get("spoken") or step["text"] for step in done)}

    def fast_plan(self, text):
        """The steps of a request typed in the desktop assistant, or None when that assistant should do it itself."""
        # What was said after Hey Moose is answered aloud too. A typed question stays with the assistant.
        spoken = self._floating if self._floating and self._floating["text"] == text.strip() else None
        steps = None
        try:
            steps = self._fast_steps(text, spoken)
        finally:
            if spoken:
                spoken["left"] = len(steps or [])
                if not steps:
                    spoken["over"].set()
                spoken["taken"].set()
        return steps

    def _fast_steps(self, text, spoken):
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
        if spoken and found and not found["steps"] and found["reply"]:
            return [{"do": "say", "text": found["reply"], "spoken": found["spoken"], "title": "Answer"}]
        # A typed question may be about the screen, which only the desktop assistant sees.
        if not found or not found["steps"] or any(step["do"] == "desktop_task" for step in found["steps"]):
            return None
        self._event("Desktop request planned", f"{time.monotonic() - started:.2f}s · {len(found['steps'])} steps")
        return [{**step, "title": skills.title(step)} for step in found["steps"]]

    def fast_step(self, step, text):
        def confirm(title, message):
            # The person is in another window, so the question has to come to the front by itself.
            import win32api
            return win32api.MessageBox(0, message, title, 0x1 | 0x20 | 0x10000 | 0x40000) == 1
        if step["do"] == "say":
            done = {"do": "say", "ok": True, "ms": 0, "text": step["text"], "spoken": step.get("spoken")}
        else:
            done = skills.run_all([step], said=text, workspace=self._root(), app=self, confirm=confirm)[0]
        spoken = self._floating
        if spoken and spoken["text"] == text.strip():
            spoken["said"].append(done.get("spoken") or done["text"])
            spoken["left"] -= 1
            if not done["ok"] or spoken["left"] <= 0:
                spoken["over"].set()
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
            self._recall()
            if settled := self._settle(text):
                return settled
            smart, epoch = self._brain_ready(), self._chat_epoch
            # What answers a question of Jarvis belongs to the planner, which knows the question.
            if smart and self._expects() and not routing.screen_request(text) and (planned := self._plan(text)):
                return planned
            if asked := self._message_request(text, smart):
                return asked
            local = self._local(text, smart)
            if local is not None:
                self._keep(text, local, epoch)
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

    def _message_request(self, text, smart):
        """Send a short message that was asked for in a plain form, without a model. A longer one goes to the planner, which puts its spelling right."""
        request = teams.parse(text)
        if not request or smart and len(request[1].split()) > 3:
            return None
        person, body, app = request
        epoch = self._chat_epoch
        done = self.send_message(app, person, body, text)
        more = done if isinstance(done, dict) else {"text": done}
        self._keep(text, more["text"], epoch)
        return {"text": more["text"], "route": "Windows", "spoken": more.get("spoken") or more["text"]}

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
                "Messages: “send [message] to [full name] on Teams”, or on WhatsApp.\n"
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
                {"id": i, "name": n, "body": b, "told": bool(t)}
                for i, n, b, t in db.execute(
                    "SELECT id,name,body,told FROM memory ORDER BY id DESC"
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

    def save_memory(self, ident, name, body, told=None):
        """``told`` sends the note along with every request. None leaves that as it is."""
        if not name.strip() or not body.strip() or len(body) > 12000:
            raise ValueError("Enter a title and a memory under 12,000 characters.")
        with self._connect() as db:
            if ident is None:
                ident = db.execute("INSERT INTO memory(name,body) VALUES (?,?)", (name, body)).lastrowid
            else:
                db.execute(
                    "UPDATE memory SET name=?, body=? WHERE id=?", (name, body, ident)
                )
            if told is not None:
                db.execute("UPDATE memory SET told=? WHERE id=?", (int(bool(told)), ident))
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
        return json.loads((self._overlay_home(running) / "settings.json").read_text("utf-8"))

    def _overlay_home(self, running):
        folder = Path(running.environ()["OPENSKYDIVE_HOME"]).resolve()
        if folder.parent != (self._data / "Overlay").resolve():
            raise ValueError("Not a Jarvis session.")
        return folder

    def moose(self):
        return self._get("moose", True)

    def set_moose(self, enabled):
        self._set("moose", bool(enabled))
        self.stop_wake()  # the page starts a listener with the new choice

    def open_floating(self):
        """Show the floating assistant's bar. "own" when its own cloud voice listens there, "" when it is not running."""
        exe = engine_executable()
        running = self._running_overlay(exe)
        if not running:
            return ""
        try:
            config = self._overlay_config(running)
            floating.open_bar(exe, self._overlay_home(running))
        except (psutil.Error, KeyError, OSError, TypeError, AttributeError, ValueError, floating.Away):
            return ""
        return "own" if config.get("voiceOn") and config.get("voiceSource") not in {None, "dictation"} else "open"

    def ask_floating(self, words):
        """Give spoken words to the floating assistant and wait for what Jarvis can say about them."""
        running = self._running_overlay(engine_executable())
        if not running:
            return {"away": "The floating assistant is not running, so I answer here."}
        text = words.strip()[:1000]
        request = self._floating = {"text": text, "over": threading.Event(), "taken": threading.Event(), "left": 0, "said": []}
        try:
            floating.ask(running.pid, text)
            # Only its Act mode asks Jarvis for a plan. Else, or for work inside an app, the assistant goes on by itself.
            if not request["taken"].wait(15) or not request["over"].wait(120) or not request["said"]:
                return {"text": "The floating assistant is working on it.", "spoken": "I am working on it."}
            said = " ".join(request["said"])
            return {"text": said, "spoken": said}
        except floating.Away as error:
            self._event("Floating assistant did not take the words", str(error))
            return {"away": str(error)}
        finally:
            self._floating = None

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
            setupSeen=True,
            checkUpdates=False,
        )
        if not same:  # else its own voice, chosen in its Settings, would be off again after each start
            config.update(keepListening=False, micOn=False, voiceOn=False, voiceSource="dictation", voiceApprovals=False)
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

    def voice_settings(self, cloud, engine="groq"):
        """``cloud`` is off for recognition on this PC. ``engine`` is who hears the speech otherwise."""
        if engine not in {"groq", "sarvam", "gemini"}:
            raise ValueError("Choose Sarvam, Gemini or Groq.")
        if cloud and engine == "gemini" and not gemini.key():
            raise ValueError("Save your OpenRouter key in AI providers first.")
        if cloud and engine == "sarvam" and not sarvam.key():
            raise ValueError("Save your Sarvam API key first.")
        self._sarvam_rests, self._sarvam_trouble = 0.0, ""
        self._set("voice-engine", engine)
        self._set("voice-cloud", bool(cloud))
        self.stop_wake()

    def _sarvam(self):
        return bool(self.voice_cloud() and self._get("voice-engine", "groq") == "sarvam" and time.monotonic() >= self._sarvam_rests and sarvam.key())

    def _gemini(self):
        return bool(self.voice_cloud() and self._get("voice-engine", "groq") == "gemini" and time.monotonic() >= self._sarvam_rests and gemini.key())

    def _sarvam_failed(self, error):
        """Leave the chosen service alone for a while, so that not every turn waits for its refusal."""
        self._sarvam_rests = time.monotonic() + (3600 if "credits" in str(error) else 20)
        self._sarvam_trouble = str(error)
        self._event("Speech service did not answer", str(error))

    def speech_state(self):
        engine = self._get("voice-engine", "groq") if self.voice_cloud() else "windows"
        return {"engine": engine, "sarvamKey": bool(sarvam.key()), "geminiKey": bool(gemini.key()), "moose": self.moose(), "sarvamReads": self._get("sarvam-reads", True),
                "trouble": self._sarvam_trouble if engine in {"sarvam", "gemini"} else ""}

    def save_sarvam(self, key):
        """Keep the key in Windows Credential Manager and hear speech with Sarvam from now on."""
        sarvam.save(key)
        self.voice_settings(True, "sarvam")
        self._event("Sarvam key saved", "Speech goes to Sarvam")
        return self.speech_state()

    def forget_sarvam(self):
        sarvam.forget()
        if self._get("voice-engine", "groq") == "sarvam":
            self.voice_settings(self.voice_cloud(), "groq")
        return self.speech_state()

    def open_sarvam(self):
        quick.browse("https://indus.sarvam.ai/key-management")

    def sarvam_reads(self, enabled):
        self._set("sarvam-reads", bool(enabled))

    def test_sarvam(self):
        """Hear one spoken sentence from Sarvam and let Sarvam write it down again. It shows that the key and both directions work."""
        import audioop
        if not sarvam.key():
            raise ValueError("Save your Sarvam API key first.")
        started = time.monotonic()
        samples, rate = sarvam.speech("வணக்கம், நான் Jarvis. Claude open பண்ணு.")
        spoken = time.monotonic()
        heard = sarvam.transcribe(audioop.ratecv(samples, 2, 1, rate, 16000, None)[0])
        ended = time.monotonic()
        self._sarvam_rests, self._sarvam_trouble = 0.0, ""
        self._event("Sarvam test", f"voice {spoken - started:.1f}s · hearing {ended - spoken:.1f}s")
        self._cancel_voice.clear()
        sarvam.play(samples, rate, self._cancel_voice.is_set)
        return f"It works. Sarvam read a sentence in {spoken - started:.1f} s and heard it in {ended - spoken:.1f} s as: {heard}"

    def _hear(self, pcm):
        """The words in a recording, from Sarvam or Gemini when chosen. Groq helps out while that one is busy, offline or out of credits."""
        pcm = speech_turn.even(pcm)
        chosen = sarvam if self._sarvam() else gemini if self._gemini() else None
        if chosen:
            try:
                return chosen.transcribe(pcm)
            except providers.Unavailable as error:
                self._sarvam_failed(error)
                if not providers.get_key("groq", providers.endpoint("groq")):
                    raise
        return speech_turn.transcribe(pcm)

    def _listen(self, cancelled, since=None):
        """One spoken turn as text. None is silence. An empty answer means a voice was heard but no words, so Jarvis can ask again."""
        def level(value):
            self._voice_level = value
        ahead = speech_turn.Ahead(self._hear)
        pause = speech_turn.SHORT_PAUSE if self._asked else speech_turn.PAUSE
        try:
            pcm = speech_turn.record(cancelled, level, early=ahead, pause=pause, since=since)
        except Exception:
            raise ValueError("Microphone unavailable. Check your Windows default input device.") from None
        if not pcm or cancelled():
            return None
        ended = time.monotonic()
        words = ahead.words(pcm)
        # Times only. The words stay out of the activity log.
        self._event("Speech written down", f"{len(pcm) / 32000:.1f}s of sound · {time.monotonic() - ended:.1f}s wait after it")
        return skills.tidy(speech_turn.finish(words, cancelled, level, self._hear))

    def voice_meter(self):
        return self._voice_level

    def talk(self):
        """One spoken turn from the Talk button, without the wake phrase."""
        if not (self.voice_cloud() and (self._sarvam() or self._gemini() or providers.get_key("groq", providers.endpoint("groq")))):
            return self.dictate()
        self._cancel_voice.clear()

        def cancelled():
            return self._cancel_voice.is_set() or self._hotkey_stop.is_set()
        return self._listen(cancelled)

    def capture_question(self):
        proc = self._wake
        if proc is None or not self.voice_cloud():
            return None
        def cancelled():
            return self._wake is not proc or self._hotkey_stop.is_set()
        words = self._listen(cancelled, getattr(proc, "since", None))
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
        if self._sarvam() and self._get("sarvam-reads", True) and self._read_with_sarvam(shown if re.search("[\u0900-\u0d7f]", shown) else text):
            return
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

    def _read_with_sarvam(self, text):
        """Read a reply with Sarvam's voice. False when it did not work, so the Windows voice takes over."""
        text = re.sub(r"https?://\S+|[`*#_]", "", text)[:900].strip()
        if not text:
            return True
        self.stop_speech()
        self._cancel_voice.clear()

        def stopped():
            return self._cancel_voice.is_set() or self._hotkey_stop.is_set()
        try:
            samples, rate = sarvam.speech(text)
            if not stopped():
                sarvam.play(samples, rate, stopped)
        except providers.Unavailable as error:
            self._sarvam_failed(error)
            return False
        except Exception as error:  # also a missing speaker
            self._event("Sarvam voice not used", str(error)[:120] if isinstance(error, ValueError) else type(error).__name__)
            return False
        return True

    def voice_event(self, resume=False):
        with self._lock:
            if not self.hands_free_enabled() or self._hotkey_stop.is_set():
                return "STOP"
            if self._wake is None:
                self._wake = handsfree.start(self.voice_cloud(), self.moose())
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
        if (self._sarvam() and self._get("sarvam-reads", True)) or (voices.has_tamil(shown) or voices.has_tamil(text)) and self.tamil_voice():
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
    # Loading the voice check takes over a second, which the first spoken turn would wait for.
    threading.Thread(target=speech_turn.has_voice, args=(bytes(1024),), name="voice-check", daemon=True).start()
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

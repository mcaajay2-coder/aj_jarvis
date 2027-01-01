"""A loopback door for the desktop assistant: it asks for a plan, then for one step at a time."""

import hmac
import json
import os
import secrets
import socketserver
import threading
import time

PLAN_SECONDS = 300
MOST_PLANS = 8


class FastServer:
    def __init__(self, path, plan, step):
        """``plan(text)`` gives steps with titles or None. ``step(step, text)`` carries one out."""
        self._path, self._plan, self._step = path, plan, step
        self._token = secrets.token_hex(32)
        self._plans, self._lock = {}, threading.Lock()
        outer = self

        class Handler(socketserver.StreamRequestHandler):
            timeout = 10

            def handle(self):
                try:
                    request = json.loads(self.rfile.readline(65536))
                    if not isinstance(request, dict) or not hmac.compare_digest(str(request.get("token")).encode(), outer._token.encode()):
                        return
                    answer = outer._answer(request)
                except (OSError, ValueError):
                    return
                except Exception:  # noqa: BLE001 - the assistant then goes on by itself
                    answer = {"ok": False, "text": "Jarvis could not do this step."}
                try:
                    self.wfile.write(json.dumps(answer).encode() + b"\n")
                except OSError:
                    pass

        class Server(socketserver.ThreadingTCPServer):
            daemon_threads = True
            allow_reuse_address = False

        self._server = Server(("127.0.0.1", 0), Handler)
        threading.Thread(target=self._server.serve_forever, name="fast-door", daemon=True).start()
        temp = path.with_suffix(".tmp")
        temp.write_text(json.dumps({"port": self._server.server_address[1], "token": self._token}), "utf-8")
        os.replace(temp, path)

    def _answer(self, request):
        if request.get("type") == "plan":
            text = str(request.get("text") or "")[:1000]
            steps = self._plan(text)
            if not steps:
                return {"titles": []}
            name = secrets.token_hex(8)
            with self._lock:
                now = time.monotonic()
                for old in [key for key, row in self._plans.items() if now - row["at"] > PLAN_SECONDS]:
                    del self._plans[old]
                while len(self._plans) >= MOST_PLANS:
                    del self._plans[next(iter(self._plans))]
                self._plans[name] = {"at": now, "steps": steps, "next": 0, "text": text}
            return {"plan": name, "titles": [step["title"] for step in steps]}
        if request.get("type") == "step":
            with self._lock:
                row = self._plans.get(request.get("plan"))
                # Each step runs once and in order, whatever is asked.
                if not row or request.get("index") != row["next"] or row["next"] >= len(row["steps"]):
                    return {"ok": False, "text": "This plan is over."}
                step = row["steps"][row["next"]]
                row["next"] += 1
            done = self._step(step, row["text"])
            if not done["ok"]:
                with self._lock:
                    self._plans.pop(request.get("plan"), None)
            return {"ok": done["ok"], "text": done["text"]}
        return {"ok": False, "text": "Unknown request."}

    def close(self):
        self._server.shutdown()
        self._server.server_close()
        try:
            if json.loads(self._path.read_text("utf-8")).get("token") == self._token:
                self._path.unlink()
        except (OSError, ValueError):
            pass

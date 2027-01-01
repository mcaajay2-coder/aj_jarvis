"""Read-only Google Workspace MCP client. Only selected Google services receive tokens."""
import base64
import hashlib
import json
import os
import secrets
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import urlencode, urlsplit, parse_qs

import win32crypt

SERVICES = {
    "Gmail": ("gmailmcp", "gmail.readonly", "search_threads", {"query": "in:inbox is:unread", "pageSize": 5}),
    "Drive": ("drivemcp", "drive.readonly", "list_recent_files", {"pageSize": 5}),
}
TOKEN = "https://oauth2.googleapis.com/token"


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def post(url, body, headers, form=False):
    payload = urlencode(body).encode() if form else json.dumps(body).encode()
    req = urllib.request.Request(url, data=payload, headers=headers)
    with urllib.request.build_opener(NoRedirect()).open(req, timeout=12) as response:
        raw = response.read(2000000).decode()
        if response.status == 202 or not raw:
            return {}, response.headers
        if response.headers.get_content_type() == "text/event-stream":
            raw = next(line[5:] for line in raw.splitlines() if line.startswith("data:") and line[5:].strip().startswith("{"))
        return json.loads(raw), response.headers


def authorize(path, service):
    client = json.loads(Path(path).read_text(encoding="utf-8-sig"))["installed"]
    creds = {k: client[k] for k in ("client_id", "client_secret")}
    if not creds["client_id"].endswith(".apps.googleusercontent.com"):
        raise ValueError("Invalid desktop client")
    state = secrets.token_urlsafe(32)
    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    codes = []

    class Callback(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            params = parse_qs(urlsplit(self.path).query)
            if params.get("state") != [state]:
                self.send_error(400)
                return
            codes.append(params.get("code", [""])[0])
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"Return to AJ Jarvis to check the connection.")

    with HTTPServer(("127.0.0.1", 0), Callback) as server:
        redirect = f"http://127.0.0.1:{server.server_port}/"
        os.startfile("https://accounts.google.com/o/oauth2/v2/auth?" + urlencode(dict(
            client_id=creds["client_id"], redirect_uri=redirect, state=state, response_type="code",
            access_type="offline", prompt="consent", code_challenge=challenge, code_challenge_method="S256",
            scope="https://www.googleapis.com/auth/" + SERVICES[service][1])))
        server.timeout = 1
        deadline = time.monotonic() + 150
        while not codes and time.monotonic() < deadline:
            server.handle_request()
    if not codes or not codes[0]:
        raise ValueError("Cancelled")
    grant, _ = post(TOKEN, dict(creds, redirect_uri=redirect, grant_type="authorization_code",
                                code=codes[0], code_verifier=verifier), {}, True)
    creds["refresh_token"] = grant["refresh_token"]
    return base64.b64encode(win32crypt.CryptProtectData(json.dumps(creds).encode(), "Jarvis Google", None, None, None, 1)).decode()


def updates(service, encrypted):
    host, _, tool, args = SERVICES[service]
    creds = json.loads(win32crypt.CryptUnprotectData(base64.b64decode(encrypted), None, None, None, 1)[1])
    grant, _ = post(TOKEN, dict(creds, grant_type="refresh_token"), {}, True)
    url = f"https://{host}.googleapis.com/mcp/v1self"
    headers = {"Authorization": "Bearer " + grant["access_token"], "Accept": "application/json, text/event-stream",
               "Content-Type": "application/json"}

    def rpc(method, params, number=None):
        request = dict(jsonrpc="2.0", method=method, params=params)
        if number is not None:
            request["id"] = number
        reply, metadata = post(url, request, headers)
        if metadata.get("Mcp-Session-Id"):
            headers["Mcp-Session-Id"] = metadata["Mcp-Session-Id"]
        if "error" in reply or reply.get("id") != number:
            raise ValueError("MCP error")
        return reply.get("result", {})

    init = rpc("initialize", dict(protocolVersion="2025-06-18", capabilities={},
                                  clientInfo=dict(name="aj-jarvis", version="1.0")), 1)
    headers["MCP-Protocol-Version"] = init["protocolVersion"]
    rpc("notifications/initialized", {})
    data = rpc("tools/call", dict(name=tool, arguments=args), 2)
    if data.get("isError"):
        raise ValueError("Tool unavailable")
    result = data.get("structuredContent")
    if not result:
        text = "\n".join(part["text"] for part in data.get("content", []) if part.get("type") == "text")
        try:
            result = json.loads(text)
        except ValueError:
            return text[:1800] or "No updates."
    items = result.get("threads" if service == "Gmail" else "files", [])
    return "\n".join(str(x.get("name") or x.get("subject") or x.get("snippet") or x.get("viewUrl") or "New item")[:240]
                     for x in items[:5]) or "No updates."

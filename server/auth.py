"""Independent password/session gates for Fieldwork pages. Only Caddy connects."""
import argparse
from datetime import datetime, timezone
from html import escape
import json
import os
import secrets
from collections import deque
from getpass import getpass
from http.cookies import CookieError, SimpleCookie
from pathlib import Path
from threading import Lock
from time import monotonic, time
from urllib.parse import parse_qs

from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError
from waitress import serve

ORIGIN = "https://fieldwork.mynetgear.com"
COOKIE = "__Host-grenville"
LIFETIME = 12 * 60 * 60
HASHER = PasswordHasher(time_cost=2, memory_cost=19456, parallelism=1, hash_len=32)
SITES = {
    "grenville": (COOKIE, "/", "/logout", "/download/", "invite.html"),
    "rickfiles": ("__Host-rickfiles", "/rickfiles/login", "/rickfiles/logout", "/rickfiles/", "rickfiles-invite.html"),
}
UPDATE_PATH = "/rickfiles/update"
UPDATE_REQUEST = Path("/run/rickfiles-auth/update-request")
UPDATE_STATE = Path("/var/lib/rickfiles-deploy/status.json")


def set_password(site="grenville"):
    password = getpass(f"New {site} password: ")
    if not password or len(password) > 128:
        raise SystemExit("Enter a password of 1 to 128 characters.")
    if password != getpass("Confirm password: "):
        raise SystemExit("Passwords do not match.")
    target = Path(f"/etc/{site}-auth/password.hash")
    os.umask(0o077)
    tmp = target.with_suffix(".new")
    tmp.write_text(HASHER.hash(password))
    tmp.replace(target)


def session_id(environ, cookie=COOKIE):
    cookies = SimpleCookie()
    try:
        cookies.load(environ.get("HTTP_COOKIE", ""))
    except CookieError:
        return ""
    return cookies[cookie].value if cookie in cookies else ""


class Playtest:
    def __init__(self, site="grenville"):
        self.site = site
        self.cookie, self.login, self.logout, self.destination, page = SITES[site]
        self.verifier = (Path(os.environ["CREDENTIALS_DIRECTORY"]) / "password.hash").read_text().strip()
        self.page = Path(__file__).with_name(page).read_bytes()
        self.update_page = Path(__file__).with_name("rickfiles-update.html").read_text() if site == "rickfiles" else ""
        self.update_script = Path(__file__).with_name("rickfiles-update-poll.js").read_bytes() if site == "rickfiles" else b""
        self.sessions = {}
        self.update_tokens = {}
        self.update_requested_at = 0
        self.attempts = deque()
        self.lock = Lock()

    def update_state(self):
        try:
            state = json.loads(UPDATE_STATE.read_text())
        except (OSError, ValueError):
            state = {"state": "idle", "message": "Ready to check for updates."}
        if UPDATE_REQUEST.exists():
            state = {**state, "state": "queued", "message": "Update requested. This page will refresh when it is ready."}
        return state

    def render_update(self, token, state=None):
        state = self.update_state() if state is None else state
        with self.lock:
            csrf = self.update_tokens.setdefault(token, secrets.token_urlsafe(32))
        busy = state.get("state") in ("queued", "running")
        revision = state.get("revision", "")[:12]
        updated = state.get("completed_at")
        detail = f"Published version: {revision}" if revision else ""
        if updated:
            detail += " · Last check: " + datetime.fromtimestamp(updated, timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
        return (self.update_page
                .replace("__CSRF__", escape(csrf, quote=True))
                .replace("__MESSAGE__", escape(state.get("message", "Ready to check for updates.")))
                .replace("__DETAIL__", escape(detail))
                .replace("__DISABLED__", "disabled" if busy else "")
                .replace("__STATE__", escape(state.get("state", "idle"), quote=True))
                .encode("utf-8"))

    def allow_attempt(self, ip):
        now = monotonic()
        with self.lock:
            while self.attempts and self.attempts[0][0] <= now - 60:
                self.attempts.popleft()
            if len(self.attempts) >= 60 or sum(addr == ip for _, addr in self.attempts) >= 5:
                return False
            self.attempts.append((now, ip))
            return True

    def __call__(self, env, respond):
        method, path = env["REQUEST_METHOD"], env["PATH_INFO"]
        token = session_id(env, self.cookie)

        def reply(status, body=b"", headers=()):
            respond(status, [("Content-Type", "text/html; charset=utf-8"), *headers])
            return [b"" if method == "HEAD" else body]

        def redirect(location, session=None):
            headers = [("Location", location)]
            if session is not None:
                age = LIFETIME if session else 0
                headers.append(("Set-Cookie", f"{self.cookie}={session}; Max-Age={age}; Path=/; Secure; HttpOnly; SameSite=Lax"))
            return reply("303 See Other", headers=headers)

        now = monotonic()
        with self.lock:
            for expired in [key for key, expiry in self.sessions.items() if expiry <= now]:
                del self.sessions[expired]
                self.update_tokens.pop(expired, None)
            signed_in = token in self.sessions

        if self.site == "rickfiles" and path == "/rickfiles/update-poll.js" and method in ("GET", "HEAD"):
            if not signed_in:
                return reply("401 Unauthorized")
            respond("200 OK", [("Content-Type", "application/javascript; charset=utf-8")])
            return [b"" if method == "HEAD" else self.update_script]

        update_route = self.site == "rickfiles" and path == UPDATE_PATH
        page = self.page
        if update_route:
            page = page.replace(b'action="/rickfiles/login"', b'action="/rickfiles/update"').replace(b"Open storyboard", b"Sign in to update")
            if method in ("GET", "HEAD"):
                return reply("200 OK", self.render_update(token) if signed_in else page)
            if method == "POST" and signed_in:
                if env.get("HTTP_ORIGIN") != ORIGIN:
                    return reply("403 Forbidden")
                if env.get("CONTENT_TYPE", "").split(";")[0] != "application/x-www-form-urlencoded":
                    return reply("415 Unsupported Media Type")
                body = env["wsgi.input"].read(2049)
                if len(body) > 2048:
                    return reply("413 Content Too Large")
                try:
                    csrf = parse_qs(body.decode("utf-8"), max_num_fields=1, errors="strict")["csrf"][0]
                except (ValueError, KeyError):
                    return reply("403 Forbidden")
                state = self.update_state()
                with self.lock:
                    expected = self.update_tokens.get(token, "")
                    if not expected or not secrets.compare_digest(csrf, expected):
                        return reply("403 Forbidden")
                    if state.get("state") in ("queued", "running"):
                        return redirect(UPDATE_PATH)
                    if time() - max(self.update_requested_at, state.get("started_at", 0)) < 60:
                        return reply("429 Too Many Requests", b"Wait a minute before checking for another update.", [("Retry-After", "60")])
                    try:
                        descriptor = os.open(UPDATE_REQUEST, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
                        os.close(descriptor)
                    except FileExistsError:
                        return redirect(UPDATE_PATH)
                    self.update_requested_at = time()
                return redirect(UPDATE_PATH)

        if method in ("GET", "HEAD"):
            if path == "/check":
                return reply("200 OK") if signed_in else redirect(self.login)
            if path == self.login:
                return redirect(self.destination) if signed_in else reply("200 OK", self.page)
        if method != "POST" or path not in (self.login, self.logout) and not update_route:
            return reply("404 Not Found")
        if env.get("HTTP_ORIGIN") != ORIGIN and env.get("HTTP_SEC_FETCH_SITE") != "same-origin":
            return reply("403 Forbidden", b"Open the sign-in page and try again.")
        if path == self.logout:
            with self.lock:
                self.sessions.pop(token, None)
                self.update_tokens.pop(token, None)
            return redirect(self.login, "")

        if env.get("CONTENT_TYPE", "").split(";")[0] != "application/x-www-form-urlencoded":
            return reply("415 Unsupported Media Type")
        if not self.allow_attempt(env["HTTP_X_LOGIN_IP"]):
            return reply("429 Too Many Requests", page.replace(
                b"<!--LOGIN_MESSAGE-->", b"Too many attempts. Wait a minute and try again."
            ), [("Retry-After", "60")])

        body = env["wsgi.input"].read(2049)
        if len(body) > 2048:
            return reply("413 Content Too Large")
        try:
            fields = parse_qs(body.decode("utf-8"), max_num_fields=1, errors="strict")
            password = fields["password"][0]
            HASHER.verify(self.verifier, password)
        except (ValueError, KeyError, VerifyMismatchError):
            return reply("401 Unauthorized", page.replace(
                b"<!--LOGIN_MESSAGE-->", b"Incorrect password. Check with your host and try again."
            ))

        session = secrets.token_urlsafe(32)
        with self.lock:
            self.sessions.pop(token, None)
            self.update_tokens.pop(token, None)
            if len(self.sessions) >= 1024:
                oldest = next(iter(self.sessions))
                self.sessions.pop(oldest)
                self.update_tokens.pop(oldest, None)
            self.sessions[session] = monotonic() + LIFETIME
        return redirect(UPDATE_PATH if update_route else self.destination, session)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--site", choices=SITES, default="grenville")
    parser.add_argument("--set-password", action="store_true")
    args = parser.parse_args()
    if args.set_password:
        set_password(args.site)
    else:
        serve(Playtest(args.site), unix_socket=f"/run/{args.site}-auth/auth.sock", unix_socket_perms="660",
              threads=3, max_request_body_size=2048, max_request_header_size=16384)

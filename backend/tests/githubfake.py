"""A stand-in for GitHub: its API over HTTP, and its repositories as folders on this computer."""

import base64
import gzip
import hashlib
import json
import re
import secrets
import subprocess
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from html import escape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from gitrepo import GitRepo

from specdiff.github import GitHub
from specdiff.github_app import GitHubApp

CLIENT_ID = "test-client"
CLIENT_SECRET = "test-client-secret"  # noqa: S105


_ISSUES = re.compile("/repos/([^/]+/[^/]+)/issues")
APP_ID = "test-app"
APP_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)


def _decode(text: str) -> bytes:
    return base64.urlsafe_b64decode(text.replace("+", "-").replace("/", "_") + "==")


class FakeGitHub:
    def __init__(self, folder: Path) -> None:
        self.folder = folder
        self.known: dict[str, dict[str, Any]] = {}  # What the API says, by name in lower case.
        self.moved: dict[str, int] = {}  # Old names, and the ID that has another name now.
        self.failure: tuple[int, dict[str, str]] | None = None  # A status and headers.
        self.asked: list[str] = []
        self.port = 0
        self.people: dict[str, int] = {}  # Names, and their IDs.
        self.visitor = ""  # Who is signed in on the page of GitHub in this browser.
        self.codes: dict[str, tuple[str, dict[str, str]]] = {}  # A name, and what was asked for.
        self.tokens: dict[str, str] = {}

        self.installed: dict[str, int] = {}  # Private repositories that the app may read.
        self.permissions = {"contents": "read", "metadata": "read"}  # Of the app.
        self.app_tokens: dict[str, str] = {}  # Each reads one repository.
        self.may: dict[str, dict[str, str]] = {}  # What each of these tokens may do.
        self.issues: dict[str, list[dict[str, Any]]] = {}  # By name in lower case, oldest first.
        self.loses_answers = False  # Creates an issue, but its answer never arrives.
        self.refuses_issues: int | None = None  # A status, such as 410 if issues are turned off.
        self.signed_in: list[str] = []  # What was asked for with a token, by API and by Git.

    @property
    def private_client(self) -> GitHub:
        """With the GitHub App, and with Git over HTTP, where a token counts."""
        address = f"http://127.0.0.1:{self.port}"
        return GitHub(address, address, GitHubApp(APP_ID, APP_KEY))

    @property
    def client(self) -> GitHub:
        return GitHub(f"http://127.0.0.1:{self.port}", self.folder.as_uri())

    def add(self, name: str, github_id: int, files: dict[str, bytes] | None = None) -> GitRepo:
        repo = GitRepo(self.folder / name)
        if files is not None:
            repo.commit(files)
        self.known[name.lower()] = {
            "id": github_id,
            "full_name": name,
            "default_branch": "main",
            "size": 10,
            "private": False,
        }
        return repo

    def add_private(self, name: str, github_id: int, files: dict[str, bytes]) -> GitRepo:
        repo = self.add(name, github_id, files)
        self.known[name.lower()]["private"] = True
        self.installed[name.lower()] = 50
        return repo

    def is_app(self, bearer: str) -> bool:
        """What GitHub checks: the signature, who signed, and for how long it is valid."""
        try:
            text, _, signature = bearer.rpartition(".")
            header, claims = (json.loads(_decode(x)) for x in text.split("."))
            key = APP_KEY.public_key()
            key.verify(_decode(signature), text.encode(), padding.PKCS1v15(), hashes.SHA256())
        except (ValueError, InvalidSignature):
            return False
        now = time.time()
        is_now = claims["iat"] <= now < claims["exp"] <= now + 600
        return bool(header["alg"] == "RS256" and claims["iss"] == APP_ID and is_now)

    def make_token(self, path: str, bearer: str, body: Any) -> tuple[int, dict[str, str], Any]:
        if not self.is_app(bearer):
            return 401, {}, {"message": "A JSON web token could not be decoded"}
        wanted = {str(x).lower() for x in body.get("repositories", body.get("repository_ids"))}
        found = [
            name
            for name, installation in self.installed.items()
            if path == f"/app/installations/{installation}/access_tokens"
            and wanted & {name.partition("/")[2], str(self.known[name]["id"])}
        ]
        if len(found) != 1 or not body["permissions"].items() <= self.permissions.items():
            return 422, {}, {"message": "The permissions requested are not granted"}
        token = f"ghs_{secrets.token_hex(200)}"  # Real ones are this long too.
        self.app_tokens[token] = found[0]
        self.may[token] = body["permissions"]
        return 201, {}, {"token": token, "permissions": body["permissions"]}

    def answer(self, path: str, bearer: str = "") -> tuple[int, dict[str, str], Any]:
        status, headers, body = self._answer(path)
        if path.endswith("/installation") and status == 200:
            if not self.is_app(bearer):
                return 401, {}, {"message": "A JSON web token could not be decoded"}
            installation = self.installed.get(body["full_name"].lower())
            return (200, {}, {"id": installation}) if installation else (404, {}, {})
        if status == 200 and isinstance(body, dict) and body.get("private"):
            if self.app_tokens.get(bearer) != body["full_name"].lower():
                return 404, {}, {"message": "Not Found"}
            self.signed_in.append(path)
        return status, headers, body

    def list_issues(self, name: str, query: dict[str, str], bearer: str) -> Any:
        """The newest first, in pages. Without the permission, GitHub says that nothing is there."""
        if self.failure:
            return *self.failure, {"message": "no"}
        may = self.may.get(bearer, {}).get("issues")
        if self.app_tokens.get(bearer) != name.lower() or may not in ("read", "write"):
            return 404, {}, {"message": "Not Found"}
        assert (query["state"], query["sort"], query["direction"]) == ("all", "created", "desc")
        size = int(query["per_page"])
        first = (int(query["page"]) - 1) * size
        return 200, {}, self.issues.get(name.lower(), [])[::-1][first : first + size]

    def add_issue(self, name: str, bearer: str, text: dict[str, str]) -> Any:
        """None if the answer gets lost."""
        if self.failure:
            return *self.failure, {"message": "no"}
        if self.app_tokens.get(bearer) != name.lower() or self.may[bearer].get("issues") != "write":
            return 403, {}, {"message": "Resource not accessible by integration"}
        if self.refuses_issues:
            return self.refuses_issues, {}, {"message": "Issues are disabled for this repo"}
        created = self.write_issue(name, text["title"], text["body"])
        return None if self.loses_answers else (201, {}, created)

    def write_issue(self, name: str, title: str, body: str, author: str = "Bot") -> dict[str, Any]:
        issues = self.issues.setdefault(name.lower(), [])
        now = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        issue = {"title": title, "body": body, "user": {"type": author}, "created_at": now}
        issues.append(issue | {"number": len(issues) + 1})
        return issues[-1]

    def git(self, name: str, action: str, authorization: str, data: bytes) -> bytes | None:
        """What Git asks a server over HTTP. None if it may not know."""
        if self.known.get(name.lower(), {}).get("private"):
            _, _, token = _decode(authorization.removeprefix("Basic ")).partition(b":")
            if self.app_tokens.get(token.decode()) != name.lower():
                return None
            self.signed_in.append(action)
        command = ["git", "upload-pack", "--stateless-rpc"]
        if action == "info/refs":
            command.append("--advertise-refs")
        folder = str(self.folder / name)
        done = subprocess.run([*command, folder], input=data, capture_output=True, check=False)  # noqa: S603
        start = b"001e# service=git-upload-pack\n0000" if action == "info/refs" else b""
        return start + done.stdout

    def _answer(self, path: str) -> tuple[int, dict[str, str], Any]:
        self.asked.append(path)
        rest_of_path = "/installation" if path.endswith("/installation") else ""
        path = path.removesuffix(rest_of_path)
        if self.failure:
            return *self.failure, {"message": "no"}
        kind, _, rest = path.strip("/").partition("/")
        if kind == "users":
            name = next((x for x in self.people if x.lower() == rest.lower()), None)
            if name is None:
                return 404, {}, {"message": "Not Found"}
            return 200, {}, {"id": self.people[name], "login": name, "type": "User"}
        if kind == "repositories":
            found = next((x for x in self.known.values() if str(x["id"]) == rest), None)
        elif rest.lower() in self.moved:
            place = f"http://127.0.0.1:{self.port}/repositories/{self.moved[rest.lower()]}"
            return 301, {"Location": place + rest_of_path}, {"message": "Moved Permanently"}
        else:
            found = self.known.get(rest.lower())
        return (200, {}, found) if found else (404, {}, {"message": "Not Found"})

    def authorize(self, query: dict[str, str]) -> str:
        """The person agrees at once. Where the browser goes then."""
        code = secrets.token_hex(10)
        self.codes[code] = self.visitor, query
        return f"{query['redirect_uri']}?{urlencode({'code': code, 'state': query['state']})}"

    def exchange(self, form: dict[str, str]) -> dict[str, str]:
        """Like GitHub, this answers 200 also if something is wrong, and a code works once."""
        name, query = self.codes.pop(form["code"], ("", {}))
        digest = hashlib.sha256(form["code_verifier"].encode()).digest()
        challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode()
        expected = (CLIENT_ID, CLIENT_SECRET, query.get("redirect_uri"))
        given = (form["client_id"], form["client_secret"], form["redirect_uri"])
        if not name or given != expected or query["code_challenge"] != challenge:
            return {"error": "bad_verification_code"}
        token = secrets.token_hex(10)
        self.tokens[token] = name
        return {"access_token": token, "scope": "", "token_type": "bearer"}

    def user(self, authorization: str) -> tuple[int, dict[str, str], Any]:
        name = self.tokens.get(authorization.removeprefix("Bearer "))
        if name is None:
            return 401, {}, {"message": "Bad credentials"}
        return 200, {}, {"id": self.people[name], "login": name, "type": "User"}


@contextmanager
def fake_github(folder: Path) -> Iterator[FakeGitHub]:
    folder.mkdir(parents=True, exist_ok=True)
    fake = FakeGitHub(folder)

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            parts = urlsplit(self.path)
            if self._git(b""):
                return
            if parts.path == "/login/oauth/authorize":
                query = dict(parse_qsl(parts.query))
                if "text/html" in self.headers.get("Accept", ""):  # A person looks at it.
                    self._page(query)
                else:
                    self._send(302, {"Location": fake.authorize(query)}, {})
            elif found := _ISSUES.fullmatch(parts.path):
                query = dict(parse_qsl(parts.query))
                self._send(*fake.list_issues(found[1], query, self._bearer()))
            elif parts.path == "/user" and not fake.failure:
                self._send(*fake.user(self.headers.get("Authorization", "")))
            else:
                self._send(*fake.answer(self.path, self._bearer()))

        def do_POST(self) -> None:
            data = self.rfile.read(int(self.headers["Content-Length"]))
            if self.headers.get("Content-Encoding") == "gzip":
                data = gzip.decompress(data)
            if self._git(data):
                return
            if self.path.endswith("/access_tokens"):
                self._send(*fake.make_token(self.path, self._bearer(), json.loads(data)))
            elif found := _ISSUES.fullmatch(self.path):
                answer = fake.add_issue(found[1], self._bearer(), json.loads(data))
                if answer is None:
                    self.close_connection = True
                else:
                    self._send(*answer)
            else:
                self._send(200, {}, fake.exchange(dict(parse_qsl(data.decode()))))

        def _bearer(self) -> str:
            return str(self.headers.get("Authorization", "")).removeprefix("Bearer ")

        def _git(self, data: bytes) -> bool:
            """Whether Git asked, and got an answer."""
            found = re.fullmatch(
                "/([^/]+/[^/]+)/(info/refs|git-upload-pack)", urlsplit(self.path).path
            )
            if found is None or fake.failure or not (fake.folder / found[1]).is_dir():
                return False
            answer = fake.git(found[1], found[2], self.headers.get("Authorization", ""), data)
            if answer is None:
                self._send(401, {"WWW-Authenticate": 'Basic realm="x"'}, {})
                return True
            kind = "advertisement" if found[2] == "info/refs" else "result"
            self.send_response(200)
            self.send_header("Content-Type", f"application/x-git-upload-pack-{kind}")
            self.send_header("Content-Length", str(len(answer)))
            self.end_headers()
            self.wfile.write(answer)
            return True

        def _page(self, query: dict[str, str]) -> None:
            links = ""
            for name in fake.people:
                fake.visitor = name
                links += f'<p><a href="{escape(fake.authorize(query))}">Continue as {name}</a></p>'
            data = f"<!doctype html><title>Made-up GitHub</title>{links}".encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def _send(self, status: int, headers: dict[str, str], body: Any) -> None:
            data = json.dumps(body).encode()
            self.send_response(status)
            for name, value in {**headers, "Content-Length": str(len(data))}.items():
                self.send_header(name, value)
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *_: Any) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    fake.port = server.server_port
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield fake
    finally:
        server.shutdown()
        server.server_close()

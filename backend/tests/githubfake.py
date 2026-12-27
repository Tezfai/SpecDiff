"""A stand-in for GitHub: its API over HTTP, and its repositories as folders on this computer."""

import json
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from gitrepo import GitRepo

from specdiff.github import GitHub


class FakeGitHub:
    def __init__(self, folder: Path) -> None:
        self.folder = folder
        self.known: dict[str, dict[str, Any]] = {}  # What the API says, by name in lower case.
        self.moved: dict[str, int] = {}  # Old names, and the ID that has another name now.
        self.failure: tuple[int, dict[str, str]] | None = None  # A status and headers.
        self.asked: list[str] = []
        self.port = 0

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

    def answer(self, path: str) -> tuple[int, dict[str, str], Any]:
        self.asked.append(path)
        if self.failure:
            return *self.failure, {"message": "no"}
        kind, _, rest = path.strip("/").partition("/")
        if kind == "repositories":
            found = next((x for x in self.known.values() if str(x["id"]) == rest), None)
        elif rest.lower() in self.moved:
            place = f"http://127.0.0.1:{self.port}/repositories/{self.moved[rest.lower()]}"
            return 301, {"Location": place}, {"message": "Moved Permanently"}
        else:
            found = self.known.get(rest.lower())
        return (200, {}, found) if found else (404, {}, {"message": "Not Found"})


@contextmanager
def fake_github(folder: Path) -> Iterator[FakeGitHub]:
    folder.mkdir(parents=True, exist_ok=True)
    fake = FakeGitHub(folder)

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            status, headers, body = fake.answer(self.path)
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

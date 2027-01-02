"""Use the built screens in a real browser, with a server and a database of their own.

Needs PostgreSQL, `npm run check --prefix frontend` first, and Chrome or Edge. Models and GitHub are
simulated, so nothing is sent anywhere. The steps are in `frontend/tests/screens.test.ts`, and
those of the demo in `demo.test.ts`. `--watch` shows the demo slowly in a visible window, and
`--record` saves it as a video, such as `demo.mp4`.

Usage: uv run --project backend python scripts/check_screens.py [--demo | --watch | --record FILE]
"""

import os
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from tempfile import TemporaryDirectory

from dev import BACKEND, FRONTEND, ROOT, stop

sys.path.append(str(BACKEND / "tests"))
from conftest import migrate, temporary_database
from cryptography.hazmat.primitives.serialization import Encoding, NoEncryption, PrivateFormat
from githubfake import APP_ID, APP_KEY, CLIENT_ID, CLIENT_SECRET, fake_github

LEDGERLITE = ROOT / "examples" / "ledgerlite"
WAIT_SECONDS = 60
WEBHOOK_SECRET = "made-up-secret-for-tests"  # noqa: S105


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port: int = probe.getsockname()[1]
        return port


def wait_for(url: str, server: subprocess.Popen[bytes]) -> None:
    end = time.monotonic() + WAIT_SECONDS
    while time.monotonic() < end:
        if server.poll() is not None:
            break
        try:
            urllib.request.urlopen(url, timeout=5).close()  # noqa: S310 - always http://127.0.0.1
        except (urllib.error.URLError, OSError):
            time.sleep(0.2)
        else:
            return
    raise RuntimeError(f"{url} did not answer")


def start_worker(command: list[str], settings: dict[str, str]) -> subprocess.Popen[bytes]:
    """Return when it is ready. It has no address to ask, so this waits for its line in the log."""
    worker = subprocess.Popen(  # noqa: S603
        command,
        cwd=BACKEND,
        env=settings | {"SPECDIFF_LOG_LEVEL": "INFO"},
        stderr=subprocess.PIPE,
    )
    ready = threading.Event()

    def read() -> None:
        for line in worker.stderr or ():  # Until it ends, or a full pipe would stop it.
            if line.rstrip().endswith(b"ready"):
                ready.set()
            elif b" INFO " not in line:
                sys.stderr.buffer.write(line)
                sys.stderr.flush()

    threading.Thread(target=read, daemon=True).start()
    end = time.monotonic() + WAIT_SECONDS
    while not ready.wait(0.2):
        if worker.poll() is not None or time.monotonic() > end:
            stop(worker)
            raise RuntimeError("the worker did not start")
    return worker


def commit_example(folder: Path) -> Path:
    """The example code as a Git repository, because SpecDiff only reads what is committed."""
    repository = folder / "ledgerlite"
    shutil.copytree(LEDGERLITE / "repo", repository)
    identity = ["-c", "user.name=Example", "-c", "user.email=example@example.com"]
    identity += ["-c", "commit.gpgsign=false"]
    for arguments in (["init", "-q"], ["add", "."], [*identity, "commit", "-q", "-m", "Example"]):
        subprocess.run(["git", *arguments], cwd=repository, check=True)  # noqa: S603, S607
    return repository


def main() -> int:
    options = sys.argv[1:]
    record = options[:1] == ["--record"] and len(options) == 2
    if options not in ([], ["--demo"], ["--watch"]) and not record:
        print(__doc__)
        return 2
    node = shutil.which("node")
    next_command = FRONTEND / "node_modules" / "next" / "dist" / "bin" / "next"
    if node is None or not (FRONTEND / ".next" / "BUILD_ID").is_file():
        print("Install Node.js and run `npm run check --prefix frontend` first.")
        return 1
    api_port, screen_port, sign_in_port = free_port(), free_port(), free_port()
    screens = f"http://127.0.0.1:{screen_port}"
    servers: list[subprocess.Popen[bytes]] = []
    # On Windows a server that was just stopped can hold a file for another moment.
    with (
        temporary_database() as engine,
        TemporaryDirectory(ignore_cleanup_errors=True) as folder,
        fake_github(Path(folder) / "github") as github,
    ):
        with engine.begin() as connection:
            migrate(connection)
        shop = github.add("acme/shop", 4711, {"session.py": b"SESSION_MINUTES = 60\n"})
        environment = {
            # The settings of the person who runs this must not reach a paid service.
            **{name: x for name, x in os.environ.items() if not name.startswith("SPECDIFF_")},
            "SPECDIFF_ENVIRONMENT": "local",
            "SPECDIFF_LOG_LEVEL": "WARNING",
            "SPECDIFF_DATABASE_URL": engine.url.render_as_string(hide_password=False),
            "SPECDIFF_STORAGE_DIR": str(Path(folder) / "storage"),
            "SPECDIFF_CLASSIFIER": "simulated",
            "SPECDIFF_CHECKER": "simulated",
            "SPECDIFF_GITHUB_API_URL": github.client.api,
            "SPECDIFF_GITHUB_URL": github.client.web,
            "SHOP": str(shop.path),  # So that a step can add a commit.
            "NEXT_TELEMETRY_DISABLED": "1",
            "SCREENS_URL": screens,
            # The built screens know only the usual address of the API, where the SpecDiff of the
            # person who runs this may be. So the test sends every call to this address instead.
            "API_URL": f"http://127.0.0.1:{api_port}",
            "SPECS": str(LEDGERLITE / "specs"),
        }
        github.people = {"Ada": 1, "Bob": 2}
        code = b"# Sessions expire after this time of inactivity.\nSESSION_MINUTES = 60\n"
        github.add_private("acme/vault", 4712, {"session.py": code})
        files = {
            path.relative_to(LEDGERLITE / "repo").as_posix(): path.read_bytes()
            for path in (LEDGERLITE / "repo").rglob("*")
            if path.is_file() and "__pycache__" not in path.parts
        }
        product = github.add_private("acme/ledgerlite", 4713, files)
        github.permissions["issues"] = "write"
        key = Path(folder) / "app.pem"
        key.write_bytes(APP_KEY.private_bytes(Encoding.PEM, PrivateFormat.PKCS8, NoEncryption()))
        # The same documents, but people must sign in.
        with_sign_in = environment | {
            "SPECDIFF_ENVIRONMENT": "production",
            "SPECDIFF_GITHUB_URL": github.client.api,
            "SPECDIFF_SIGN_IN_CLIENT_ID": CLIENT_ID,
            "SPECDIFF_SIGN_IN_CLIENT_SECRET": CLIENT_SECRET,
            "SPECDIFF_PUBLIC_URL": screens,
            "SPECDIFF_FIRST_ADMIN": "Ada",
            "SPECDIFF_GITHUB_APP_ID": APP_ID,
            "SPECDIFF_GITHUB_PRIVATE_KEY_PATH": str(key),
            "SPECDIFF_CREATE_ISSUES": "true",
            "SPECDIFF_GITHUB_WEBHOOK_SECRET": WEBHOOK_SECRET,
        }
        environment |= {
            "SIGN_IN_API_URL": f"http://127.0.0.1:{sign_in_port}",
            "WEBHOOK_SECRET": WEBHOOK_SECRET,
            "COMMIT": product.git("rev-parse", "HEAD"),
        }
        if options == ["--watch"]:
            environment["WATCH"] = "1"
        if record:
            environment["RECORD"] = str(Path(options[1]).resolve())
        add = [str(ROOT / "scripts" / "add_repository.py"), str(commit_example(Path(folder)))]
        api = ["-m", "uvicorn", "--factory", "specdiff.main:create_app", "--log-level", "warning"]
        screen = [str(next_command), "start", "--hostname", "127.0.0.1", "--port", str(screen_port)]
        try:
            subprocess.run([sys.executable, *add], env=environment, check=True)  # noqa: S603
            for command, directory, url, settings in (
                (
                    [sys.executable, *api, "--port", str(api_port)],
                    BACKEND,
                    f"http://127.0.0.1:{api_port}/healthz",
                    environment,
                ),
                (
                    [sys.executable, *api, "--port", str(sign_in_port)],
                    BACKEND,
                    f"http://127.0.0.1:{sign_in_port}/healthz",
                    with_sign_in,
                ),
                ([node, *screen], FRONTEND, screens, environment),
            ):
                server = subprocess.Popen(command, cwd=directory, env=settings)  # noqa: S603
                servers.append(server)
                wait_for(url, server)
            worker = [sys.executable, "-m", "specdiff.worker"]
            # One worker for both, with the rights of the one that people sign in to.
            servers.append(start_worker(worker, with_sign_in))
            steps = "tests/demo.test.ts" if options else "tests/screens.test.ts"
            tests = [node, "--test", "--test-reporter=spec", steps]
            result = subprocess.run(tests, cwd=FRONTEND, env=environment, check=False).returncode  # noqa: S603
            created = len(github.issues.get("acme/ledgerlite", []))
            if options and created != 1:
                print(f"The made-up GitHub has {created} issues instead of 1.")
                return 1
            return result
        finally:
            for server in servers:
                stop(server)
                server.wait(timeout=20)


if __name__ == "__main__":
    raise SystemExit(main())

"""Start SpecDiff locally: database, migrations, API and frontend. Ctrl+C stops the last two.

The screens update by themselves. After changing backend code, stop this and start it again.

Usage: uv run --project backend python scripts/dev.py
"""

import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BACKEND = ROOT / "backend"
FRONTEND = ROOT / "frontend"
LOCAL_SETTINGS = {
    "SPECDIFF_ENVIRONMENT": "local",
    "SPECDIFF_DATABASE_URL": "postgresql+psycopg://specdiff:local-dev-only@127.0.0.1:5432/specdiff",
    "SPECDIFF_STORAGE_DIR": str(ROOT / "storage"),
    "NEXT_TELEMETRY_DISABLED": "1",
}


def stop(server: subprocess.Popen[bytes]) -> None:
    """Both servers start children. Windows would leave those running and holding their ports."""
    if os.name == "nt":
        command = ["taskkill", "/T", "/F", "/PID", str(server.pid)]
        subprocess.run(command, capture_output=True, check=False)  # noqa: S603
    else:
        server.terminate()


def main() -> int:
    docker, node = shutil.which("docker"), shutil.which("node")
    next_command = FRONTEND / "node_modules" / "next" / "dist" / "bin" / "next"
    if docker is None or node is None:
        print("Docker and Node.js must be installed. See README.md.")
        return 1
    if not next_command.exists():
        print("Run `npm ci --prefix frontend` first.")
        return 1

    environment = LOCAL_SETTINGS | dict(os.environ)
    for command, directory in (
        ([docker, "compose", "up", "-d", "--wait"], ROOT),
        ([sys.executable, "-m", "alembic", "upgrade", "head"], BACKEND),
    ):
        if subprocess.run(command, cwd=directory, env=environment, check=False).returncode:  # noqa: S603
            return 1

    # No --reload: on Windows it can wait forever while the old code keeps answering.
    api = [sys.executable, "-m", "uvicorn", "--factory", "specdiff.main:create_app"]
    # Only the API reads .env, because only the API needs secrets. Variables set outside it win.
    if (ROOT / ".env").exists():
        api += ["--env-file", str(ROOT / ".env")]
    screen = [node, str(next_command), "dev", "--hostname", "127.0.0.1"]
    servers = [
        subprocess.Popen(api, cwd=BACKEND, env=environment),  # noqa: S603
        subprocess.Popen(screen, cwd=FRONTEND, env=environment),  # noqa: S603
    ]
    print("\nOpen http://127.0.0.1:3000 when both servers are ready. Press Ctrl+C to stop.\n")
    try:
        while all(server.poll() is None for server in servers):
            time.sleep(0.5)
    except KeyboardInterrupt:
        return 0
    finally:
        for server in servers:
            stop(server)
    print("One of the servers stopped, so the other was stopped too.")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())

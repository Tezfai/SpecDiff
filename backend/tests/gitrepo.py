"""Build small Git repositories for tests, ignoring the developer's own Git settings."""

import os
import subprocess
from pathlib import Path


class GitRepo:
    def __init__(self, path: Path) -> None:
        self.path = path
        path.mkdir(parents=True, exist_ok=True)
        self.git("init", "--quiet", "--initial-branch=main")

    def git(self, *arguments: str, data: bytes | None = None) -> str:
        environment = {key: value for key, value in os.environ.items() if key[:4] != "GIT_"}
        environment |= {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
        identity = ["-c", "user.name=Test", "-c", "user.email=test@example.invalid"]
        result = subprocess.run(  # noqa: S603 - fixed program, test arguments
            ["git", *identity, *arguments],  # noqa: S607
            cwd=self.path,
            env=environment,
            input=data,
            capture_output=True,
            check=True,
        )
        return result.stdout.decode().strip()

    def commit(self, files: dict[str, bytes] | None = None) -> str:
        """Write and commit files, and return the commit SHA."""
        for name, data in (files or {}).items():
            target = self.path / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
            self.git("add", "--", name)
        self.git("commit", "--quiet", "--allow-empty", "--message", "test")
        return self.git("rev-parse", "HEAD")

    def add_entry(self, mode: str, path: str, data: bytes = b"target") -> None:
        """Stage an entry the file system may not support, such as a symbolic link."""
        if mode == "160000":
            object_id = "1" * 40
        else:
            object_id = self.git("hash-object", "-w", "--stdin", data=data)
        self.git("update-index", "--add", "--cacheinfo", f"{mode},{object_id},{path}")

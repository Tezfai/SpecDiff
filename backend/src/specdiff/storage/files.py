"""Original files, stored once per tenant under the SHA-256 of their contents."""

import hashlib
import os
import re
import tempfile
import time
from pathlib import Path
from uuid import UUID

PUBLISH_ATTEMPTS = 7  # Waits about 0.6 seconds in total before giving up.


class CorruptFileError(Exception):
    """The stored bytes no longer match their name."""


class FileStore:
    """Local folder storage: <root>/<tenant>/<first two characters>/<sha256>.

    Tenants never share files, even identical ones: a shared file would reveal that someone else has
    the same document.
    """

    def __init__(self, root: Path) -> None:
        self.root = root

    def write(self, tenant_id: UUID, data: bytes) -> str:
        """Store the bytes and return their SHA-256. Writing the same bytes again is harmless."""
        sha256 = hashlib.sha256(data).hexdigest()
        path = self._path(tenant_id, sha256)
        if self._holds(path, data):
            return sha256

        path.parent.mkdir(parents=True, exist_ok=True)
        # Write elsewhere, then rename: a reader never sees a half-written file.
        descriptor, temporary = tempfile.mkstemp(dir=path.parent, prefix=".partial-")
        try:
            with os.fdopen(descriptor, "wb") as file:
                file.write(data)
                file.flush()
                os.fsync(file.fileno())
            self._publish(Path(temporary), path, data)
        finally:
            Path(temporary).unlink(missing_ok=True)
        return sha256

    def read(self, tenant_id: UUID, sha256: str) -> bytes:
        data = self._path(tenant_id, sha256).read_bytes()
        if hashlib.sha256(data).hexdigest() != sha256:
            raise CorruptFileError(f"stored file {sha256} does not match its hash")
        return data

    def delete(self, tenant_id: UUID, sha256: str) -> None:
        """Deleting a file that is gone already is harmless. Windows refuses while it is open."""
        self._path(tenant_id, sha256).unlink(missing_ok=True)

    def _publish(self, temporary: Path, path: Path, data: bytes) -> None:
        for attempt in range(PUBLISH_ATTEMPTS):
            try:
                temporary.replace(path)
                return
            except PermissionError:
                # Windows refuses briefly while an equal upload has the same file open.
                if self._holds(path, data):
                    return
                if attempt == PUBLISH_ATTEMPTS - 1:
                    raise
                time.sleep(0.01 * 2**attempt)

    def _path(self, tenant_id: UUID, sha256: str) -> Path:
        if not re.fullmatch(r"[0-9a-f]{64}", sha256):
            raise ValueError("file names must be a lowercase SHA-256")
        return self.root / str(tenant_id) / sha256[:2] / sha256

    @staticmethod
    def _holds(path: Path, data: bytes) -> bool:
        try:
            return path.read_bytes() == data
        except (FileNotFoundError, PermissionError):
            return False

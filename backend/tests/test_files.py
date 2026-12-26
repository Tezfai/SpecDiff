import hashlib
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from specdiff.storage.files import CorruptFileError, FileStore

DATA = b"original \r\n bytes \xff"
SHA256 = hashlib.sha256(DATA).hexdigest()


def stored_files(root: Path) -> list[Path]:
    return [path for path in root.rglob("*") if path.is_file()]


def test_bytes_round_trip_and_are_stored_once(tmp_path: Path) -> None:
    store, tenant = FileStore(tmp_path), uuid.uuid4()
    assert store.write(tenant, DATA) == store.write(tenant, DATA) == SHA256
    assert store.read(tenant, SHA256) == DATA
    assert len(stored_files(tmp_path)) == 1


def test_tenants_never_share_files(tmp_path: Path) -> None:
    store, first, second = FileStore(tmp_path), uuid.uuid4(), uuid.uuid4()
    store.write(first, DATA)
    with pytest.raises(FileNotFoundError):
        store.read(second, SHA256)
    store.write(second, DATA)
    assert len(stored_files(tmp_path)) == 2


def test_damage_is_detected_and_repaired_by_writing_again(tmp_path: Path) -> None:
    store, tenant = FileStore(tmp_path), uuid.uuid4()
    store.write(tenant, DATA)
    stored_files(tmp_path)[0].write_bytes(b"damaged")
    with pytest.raises(CorruptFileError):
        store.read(tenant, SHA256)
    store.write(tenant, DATA)
    assert store.read(tenant, SHA256) == DATA


@pytest.mark.parametrize("name", ["../../secret", "", "A" * 64, "0" * 63, "0" * 64 + "\n"])
def test_only_hashes_are_accepted_as_names(tmp_path: Path, name: str) -> None:
    with pytest.raises(ValueError, match="SHA-256"):
        FileStore(tmp_path).read(uuid.uuid4(), name)


def test_a_file_that_stays_locked_is_an_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def deny(*_: object) -> None:
        raise PermissionError("locked")

    monkeypatch.setattr(Path, "replace", deny)
    with pytest.raises(PermissionError):
        FileStore(tmp_path).write(uuid.uuid4(), DATA)
    assert stored_files(tmp_path) == []


def test_simultaneous_writes_leave_one_complete_file(tmp_path: Path) -> None:
    store, tenant, data = FileStore(tmp_path), uuid.uuid4(), DATA * 20_000
    with ThreadPoolExecutor(8) as pool:
        names = set(pool.map(lambda _: store.write(tenant, data), range(40)))
    assert store.read(tenant, names.pop()) == data
    assert not names
    assert len(stored_files(tmp_path)) == 1, "no temporary files are left behind"

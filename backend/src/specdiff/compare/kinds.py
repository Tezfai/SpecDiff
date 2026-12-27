"""What a file does for a requirement: build it, test it, describe it or set its values.

`suggest_kind` reads only the path, by the usual names. It is a suggestion until a person confirms
it: a file can be in an unusual place, and one file can do two things.
"""

import re
from pathlib import PurePosixPath
from typing import Literal

Kind = Literal["implements", "tests", "documents", "configures"]

_DOCUMENTS = {".adoc", ".docx", ".markdown", ".md", ".pdf", ".rst", ".txt"}
_SETTINGS = {".cfg", ".conf", ".env", ".ini", ".json", ".properties", ".tf", ".toml", ".xml"} | {
    ".yaml",
    ".yml",
}
_CODE = {".c", ".cc", ".cpp", ".cs", ".css", ".go", ".h", ".html", ".java", ".js", ".jsx"} | {
    ".kt",
    ".php",
    ".ps1",
    ".py",
    ".rb",
    ".rs",
    ".sh",
    ".sql",
    ".swift",
    ".ts",
    ".tsx",
}
_SETTINGS_NAMES = re.compile(
    r"dockerfile|makefile|cmakelists\.txt|\.env(\..+)?|(dev-)?requirements([-.].*)?\.txt",
    re.IGNORECASE,
)
_TEST_FOLDERS = {"test", "tests", "__tests__"}
# test_login.py, login_test.go, login.test.ts and login.spec.ts, but not latest.py.
_TEST_NAMES = re.compile(r"(test_.*|.*[_.-](test|tests|spec)|conftest)", re.IGNORECASE)
_TEST_CLASSES = re.compile(r".*[a-z0-9](Test|Tests)")  # LoginTest.java, but not Contest.java.


def suggest_kind(path: str) -> Kind | None:
    """None if the path says nothing."""
    file = PurePosixPath(path)
    suffix = file.suffix.lower()
    if _SETTINGS_NAMES.fullmatch(file.name):
        return "configures"
    if suffix in _DOCUMENTS:  # Also in a folder of tests, where it describes them.
        return "documents"
    if (
        any(folder.lower() in _TEST_FOLDERS for folder in file.parts[:-1])
        or _TEST_NAMES.fullmatch(file.stem)
        or _TEST_CLASSES.fullmatch(file.stem)
    ):
        return "tests"
    if suffix in _SETTINGS:
        return "configures"
    return "implements" if suffix in _CODE else None

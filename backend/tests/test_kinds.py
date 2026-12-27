"""What a path says about a file."""

import json
from pathlib import Path

import pytest

from specdiff.compare.kinds import suggest_kind

LEDGERLITE = Path(__file__).resolve().parents[2] / "examples" / "ledgerlite"


@pytest.mark.parametrize(
    ("path", "kind"),
    [
        ("app/auth/session.py", "implements"),
        ("src/main/java/Login.java", "implements"),
        ("app/latest.py", "implements"),
        ("src/Contest.java", "implements"),
        ("db/schema.SQL", "implements"),
        ("tests/helpers.py", "tests"),
        ("src/test/java/Login.java", "tests"),
        ("app/test_login.py", "tests"),
        ("pkg/login_test.go", "tests"),
        ("web/login.test.tsx", "tests"),
        ("web/login.spec.ts", "tests"),
        ("src/LoginTest.java", "tests"),
        ("tests/data/limits.yaml", "tests"),
        ("README.md", "documents"),
        ("tests/README.md", "documents"),
        ("docs/limits.rst", "documents"),
        ("config/security.yaml", "configures"),
        ("requirements-dev.txt", "configures"),
        ("Dockerfile", "configures"),
        (".env.example", "configures"),
        ("infra/main.tf", "configures"),
        ("LICENSE", None),
        ("assets/logo.bin", None),
    ],
)
def test_the_usual_names_are_known(path: str, kind: str | None) -> None:
    assert suggest_kind(path) == kind


def test_the_suggestions_agree_with_the_answer_key() -> None:
    key = json.loads((LEDGERLITE / "expected.json").read_text(encoding="utf-8"))
    labels = {
        (place["path"], place["relationship"])
        for case in key["cases"]
        for places in case.values()
        if isinstance(places, list)
        for place in places
        if isinstance(place, dict) and "relationship" in place
    }
    assert len(labels) >= 4
    for path, label in labels:
        # The key was written without a word for settings and counts them as code.
        expected = "configures" if path.startswith("config/") else label
        assert suggest_kind(path) == expected, path

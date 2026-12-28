"""The threat model names a test for each defense. A renamed test must not leave a claim behind."""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
_LINE = re.compile(r"^- `([\w.]+)`: (.+(?:\n  .+)*)", re.MULTILINE)


def test_every_named_test_exists() -> None:
    text = (ROOT / "docs" / "threat-model.md").read_text(encoding="utf-8")
    missing = []
    named = _LINE.findall(text)
    for file, tests in named:
        folder = ROOT / ("backend/tests" if file.endswith(".py") else "frontend/tests")
        code = (folder / file).read_text(encoding="utf-8")
        for name in re.findall(r"`([^`]+)`", tests):
            start = f"def {name}(" if file.endswith(".py") else f'test("{name}"'
            if start not in code:
                missing.append(f"{file}: {name}")
    assert missing == []
    assert len(named) == text.count("\n- `")  # None was written in a way that is not checked.


def test_every_threat_has_a_test() -> None:
    text = (ROOT / "docs" / "threat-model.md").read_text(encoding="utf-8")
    threats = text.split("## Threats and defenses")[1].split("\n## ")[0].split("\n### ")[1:]
    assert len(threats) == 10
    assert [part.splitlines()[0] for part in threats if not _LINE.search(part)] == []

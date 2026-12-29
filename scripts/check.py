"""Run every repository check in parallel. Needs `uv sync` and `npm ci --prefix frontend` first.

Usage: uv run --project backend python scripts/check.py
"""

import io
import os
import shutil
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BACKEND = ROOT / "backend"
SAMPLE_REPOSITORY = ROOT / "examples" / "ledgerlite" / "repo"

# These start Git or other programs many times.
SLOW_TESTS = tuple(
    f"tests/test_{name}.py"
    for name in (
        "check_jobs",
        "issues",
        "following",
        "repository",
        "snapshots",
        "isolation",
        "links",
        "meaning",
        "reviews",
        "jobs",
    )
)
# More programs than this at the same time ran out of memory on a computer with 16 GB.
AT_THE_SAME_TIME = 6
# In this order, the longest first.
BACKEND_CHECKS = {
    # Every test file that is not named above.
    "tests": ["-m", "pytest", "-q", *(f"--ignore={file}" for file in SLOW_TESTS)],
    **{file: ["-m", "pytest", "-q", file] for file in SLOW_TESTS},
    # The results on the metrics screen must be what the code does now.
    "published results": ["../evals/publish.py", "--check"],
    "types": ["-m", "mypy"],
    "lint": ["-m", "ruff", "check", "--no-cache", ".", "../scripts", "../evals"],
    "format": ["-m", "ruff", "format", "--check", "--no-cache", ".", "../scripts", "../evals"],
}
# The public version of SpecDiff does not have these scripts, or what they check.
PRIVATE_CHECKS = {
    "skills": ["../scripts/sync_skills.py", "--check"],
    "public version": ["../scripts/public_version.py", "--check"],
}
BACKEND_CHECKS |= {
    name: args for name, args in PRIVATE_CHECKS.items() if (BACKEND / args[0]).is_file()
}
CHECKS = {
    # Lint, types and a production build.
    "frontend": (ROOT / "frontend", [shutil.which("npm") or "npm", "run", "check"]),
    **{name: (BACKEND, [sys.executable, *args]) for name, args in BACKEND_CHECKS.items()},
    # The sample repository must work on its own terms, and running it must leave no files in it.
    "sample repository": (
        SAMPLE_REPOSITORY,
        [sys.executable, "-B", "-m", "pytest", "-q", "-p", "no:cacheprovider"],
    ),
}
# These run last and alone: they use the build of "frontend", and a busy computer is slow.
SCREENS = (ROOT, [sys.executable, "scripts/check_screens.py"])
DEMO = (ROOT, [*SCREENS[1], "--demo"])


def run(check: tuple[Path, list[str]]) -> tuple[bool, str]:
    directory, command = check
    started = time.monotonic()
    try:
        result = subprocess.run(  # noqa: S603 - fixed commands from CHECKS
            command,
            cwd=directory,
            env=os.environ | {"NEXT_TELEMETRY_DISABLED": "1"},
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
    except FileNotFoundError:
        return False, f"{command[0]} is not installed. See README.md."
    output = (result.stdout + result.stderr).strip()
    return result.returncode == 0, f"{output}\n({time.monotonic() - started:.0f} s)".strip()


def annotation(name: str, output: str) -> str:
    """An error note for GitHub. Unlike the log, it can be read without signing in."""
    text = "\n".join(output.splitlines()[-40:])[-4_000:]
    for character, code in (("%", "%25"), ("\r", "%0D"), ("\n", "%0A")):
        text = text.replace(character, code)
    return f"::error title={name} failed::{text}"


def main() -> int:
    if isinstance(sys.stdout, io.TextIOWrapper):  # Windows may not print every character.
        sys.stdout.reconfigure(errors="replace")
    with ThreadPoolExecutor(AT_THE_SAME_TIME) as pool:
        results = dict(zip(CHECKS, pool.map(run, CHECKS.values()), strict=True))
    built = results["frontend"][0]
    for name, visit in (("screens", SCREENS), ("demo", DEMO)):
        results[name] = run(visit) if built else (False, "There is no build to look at.")

    for name, (passed, output) in results.items():
        print(f"[{'PASS' if passed else 'FAIL'}] {name}\n{output}\n")
        if not passed and os.environ.get("GITHUB_ACTIONS") == "true":
            print(annotation(name, output))
    return 0 if all(passed for passed, _ in results.values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())

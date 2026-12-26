"""Run every repository check in parallel. Needs `uv sync` and `npm ci --prefix frontend` first.

Usage: uv run --project backend python scripts/check.py
"""

import io
import os
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BACKEND = ROOT / "backend"
SAMPLE_REPOSITORY = ROOT / "examples" / "ledgerlite" / "repo"

# They start Git many times.
SLOW_TESTS = tuple(
    f"tests/test_{name}.py" for name in ("repository", "snapshots", "links", "meaning", "reviews")
)
BACKEND_CHECKS = {
    "lint": ["-m", "ruff", "check", "--no-cache", ".", "../scripts", "../evals"],
    "format": ["-m", "ruff", "format", "--check", "--no-cache", ".", "../scripts", "../evals"],
    "types": ["-m", "mypy"],
    # These parts run at the same time. The first one has every file that is not named here.
    "tests": ["-m", "pytest", "-q", *(f"--ignore={file}" for file in SLOW_TESTS)],
    **{file: ["-m", "pytest", "-q", file] for file in SLOW_TESTS},
    # The results on the metrics screen must be what the code does now.
    "published results": ["../evals/publish.py", "--check"],
}
# The public version of SpecDiff does not have these scripts, or what they check.
PRIVATE_CHECKS = {
    "skills": ["../scripts/sync_skills.py", "--check"],
    "public version": ["../scripts/public_version.py", "--check"],
}
BACKEND_CHECKS |= {
    name: args for name, args in PRIVATE_CHECKS.items() if (BACKEND / args[0]).is_file()
}
CHECKS = {name: (BACKEND, [sys.executable, *args]) for name, args in BACKEND_CHECKS.items()} | {
    # The sample repository must work on its own terms, and running it must leave no files in it.
    "sample repository": (
        SAMPLE_REPOSITORY,
        [sys.executable, "-B", "-m", "pytest", "-q", "-p", "no:cacheprovider"],
    ),
    # Lint, types and a production build.
    "frontend": (ROOT / "frontend", [shutil.which("npm") or "npm", "run", "check"]),
}
# Runs last and alone: it uses the build of "frontend", and a busy computer would slow it down.
SCREENS = (ROOT, [sys.executable, "scripts/check_screens.py"])


def run(check: tuple[Path, list[str]]) -> tuple[bool, str]:
    directory, command = check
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
    return result.returncode == 0, (result.stdout + result.stderr).strip()


def annotation(name: str, output: str) -> str:
    """An error note for GitHub. Unlike the log, it can be read without signing in."""
    text = "\n".join(output.splitlines()[-40:])[-4_000:]
    for character, code in (("%", "%25"), ("\r", "%0D"), ("\n", "%0A")):
        text = text.replace(character, code)
    return f"::error title={name} failed::{text}"


def main() -> int:
    if isinstance(sys.stdout, io.TextIOWrapper):  # Windows may not print every character.
        sys.stdout.reconfigure(errors="replace")
    with ThreadPoolExecutor() as pool:
        results = dict(zip(CHECKS, pool.map(run, CHECKS.values()), strict=True))
    built = results["frontend"][0]
    results["screens"] = run(SCREENS) if built else (False, "There is no build to look at.")

    for name, (passed, output) in results.items():
        print(f"[{'PASS' if passed else 'FAIL'}] {name}\n{output}\n")
        if not passed and os.environ.get("GITHUB_ACTIONS") == "true":
            print(annotation(name, output))
    return 0 if all(passed for passed, _ in results.values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())

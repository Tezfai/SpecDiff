"""Ask public lists whether a package that SpecDiff uses has a known security problem.

Usage: python scripts/check_packages.py

It sends only the names and versions of packages, which are public, to osv.dev and npm's registry.
It is not part of check.py, because the answer can change without any change here. GitHub runs it
once a week (.github/workflows/packages.yml).
"""

import json
import shutil
import subprocess
import sys
import tomllib
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OSV = "https://api.osv.dev/v1/querybatch"


def python_packages() -> list[tuple[str, str]]:
    lock = tomllib.loads((ROOT / "backend" / "uv.lock").read_text(encoding="utf-8"))
    return [(x["name"], x["version"]) for x in lock["package"] if "registry" in x["source"]]


def python_problems(packages: list[tuple[str, str]]) -> list[str]:
    queries = [
        {"package": {"name": name, "ecosystem": "PyPI"}, "version": version}
        for name, version in packages
    ]
    request = urllib.request.Request(
        OSV, json.dumps({"queries": queries}).encode(), {"Content-Type": "application/json"}
    )
    with urllib.request.urlopen(request, timeout=60) as answer:  # noqa: S310 - a fixed address
        results = json.load(answer)["results"]
    return [
        f"{name} {version}: {problem['id']} (https://osv.dev/{problem['id']})"
        for (name, version), result in zip(packages, results, strict=True)
        for problem in result.get("vulns", ())
    ]


def main() -> int:
    packages = python_packages()
    problems = python_problems(packages)
    print(f"Python: {len(packages)} packages, {len(problems)} known problems.")
    print("\n".join(problems))
    npm = shutil.which("npm")
    if npm is None:
        raise SystemExit("npm was not found.")
    audit = subprocess.run([npm, "audit"], cwd=ROOT / "frontend", check=False)  # noqa: S603
    return 1 if problems or audit.returncode else 0


if __name__ == "__main__":
    sys.exit(main())

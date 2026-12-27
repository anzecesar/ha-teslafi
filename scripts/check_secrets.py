#!/usr/bin/env python3
"""Block commits that stage a .env file, or any value from the local .env."""

from __future__ import annotations

from pathlib import Path
import subprocess
import sys

MIN_SECRET_LENGTH = 8


def git(*args: str) -> bytes:
    """Run git and return its output."""
    return subprocess.run(["git", *args], check=True, capture_output=True).stdout


def read_env(path: Path) -> dict[str, str]:
    """Parse a simple KEY=value file."""
    env = {}
    if path.exists():
        for line in path.read_text().splitlines():
            key, sep, value = line.strip().partition("=")
            if key.strip() and sep and not key.startswith("#"):
                env[key.split()[-1]] = value.strip().strip("\"'")
    return env


def main() -> int:
    """Check the staged content, not the working tree."""
    root = Path(git("rev-parse", "--show-toplevel").decode().strip())
    secrets = {
        key: value.encode()
        for key, value in read_env(root / ".env").items()
        if len(value) >= MIN_SECRET_LENGTH
    }
    problems = []
    staged = git("diff", "--cached", "--name-only", "--diff-filter=d", "-z")
    for name in filter(None, staged.decode().split("\0")):
        base = Path(name).name
        if base == ".env" or (base.startswith(".env.") and base != ".env.example"):
            problems.append(f"{name}: .env files must not be committed")
            continue
        content = git("show", f":{name}")
        problems += [
            f"{name}: contains the value of {key} from .env"
            for key, value in secrets.items()
            if value in content
        ]
    for problem in problems:
        print(problem, file=sys.stderr)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())

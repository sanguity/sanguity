"""The updater (#1598), for a release install's optional one-click updates.

This first part only says its version and checks that Docker's command line and Compose are there. Its request
reading, heartbeat and runner come in later slices. No network module: the standard library only.
"""
import os
import shutil
import subprocess
import sys

USAGE = "usage: updater.py version | tools"


def version() -> str:
    return os.environ.get("SANGUITY_IMAGE_VERSION", "")


def tools(run=subprocess.run) -> list[str]:
    """What is missing or broken among Docker's command line and Compose (client only, no daemon); [] when fine."""
    if shutil.which("docker") is None:
        return ["Docker's command line isn't installed (docker-cli)."]
    problems = []
    for argv in (["docker", "--version"], ["docker", "compose", "version"]):
        try:
            done = run(argv, capture_output=True, timeout=30, check=False)
            ok = done.returncode == 0
        except (OSError, subprocess.TimeoutExpired):
            ok = False
        if not ok:
            problems.append(f"{' '.join(argv)} failed.")
    return problems


def main(argv: list[str]) -> int:
    if argv == ["version"]:
        v = version()
        if not v:
            return 1
        print(v)
        return 0
    if argv == ["tools"]:
        problems = tools()
        for p in problems:
            print(p, file=sys.stderr)
        return 1 if problems else 0
    print(USAGE, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

#!/usr/bin/env python3
"""What the phone app's engine (server/phone*.py, in phone mode) answers, so a second writer can be held to it."""
import sys

if __name__ == "__main__":
    print("Not recording: not written yet.", file=sys.stderr)
    sys.exit(2)

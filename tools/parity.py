#!/usr/bin/env python3
"""Python and Rust on the same input, there and back. Not written yet: the signatures, which answer wrongly."""
import sys

PEPPER, CURRENT = bytes(32), bytes(32)
PASSWORDS = ()
COVERS = {}
CALLS = 20000


def public_functions(root=None):
    return set()


def generate(seed, count=CALLS):
    return []


def build():
    return None


def python_answers(calls):
    return []


def rust_answers(exe, calls):
    return []


def run_rust(exe, args=(), stdin=""):
    return []


def differences(calls, python, rust):
    return {}


def said(found):
    return ""


def contents(reseal):
    return {}


def wordlist(folder):
    return None


def write_sealed(folder):
    return None


def read_sealed(folder):
    return {}


def read_resealed(folder, name):
    return None


def check_passwords(folder):
    return []


def main(args):
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

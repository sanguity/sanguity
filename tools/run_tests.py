#!/usr/bin/env python3
"""Runs any of the repository's test files, Python or Rust, from the repository's root.

  python3 tools/run_tests.py FILE...

A .py file runs with this Python: all that's checked is that it's in the repository and ends in .py, not that it holds
tests. crates/<dir>/tests/<name>.rs runs as `cargo test` for that one file, from crates/ so its toolchain file applies;
cargo is $CARGO, else the one on PATH, else ~/.cargo/bin/cargo.

Every path is looked at first, and nothing runs if one is missing, outside the repository, written with .. or of
another kind, if there is no cargo for a Rust file, or if its crate's Cargo.toml has no [package], has a [workspace]
of its own or gives the test's name to another file. Then each runs, those after a failure too. A Rust file passes
only if cargo's `test result:` lines count at least one test passed or failed; with none, whatever cargo's exit code
(it didn't build, or every test is ignored or configured out), it fails, with the line `ran no test: FILE`, which
proofmark reads. A test that kills its process also reads as that, and one that leaves a child process holding its
output keeps this waiting until the child ends. If this Python can't read the Cargo.toml, a pass from cargo doesn't
count: which file it ran isn't known.

Exit 0 only if all of them passed, 1 if a test failed, 2 if a file couldn't be run. Only the standard library."""
import os, re, shutil, subprocess, sys, tomllib

RUST_TEST = re.compile(r"crates/([A-Za-z0-9_][A-Za-z0-9_-]*)/tests/([A-Za-z0-9_][A-Za-z0-9_-]*)\.rs")
RESULT = re.compile(rb"test result: \w+\. (\d+) passed; (\d+) failed;")
COLOUR = re.compile(rb"\x1b\[[0-9;]*m")


class CantRun(Exception):
    pass


def find_cargo():
    asked = os.environ.get("CARGO")
    if asked:   # one asked for by name isn't swapped for another
        found = shutil.which(asked)
        if not found:
            raise CantRun(f"cargo not found: CARGO is {asked}, which isn't a program here")
    else:
        found = shutil.which("cargo") or shutil.which(os.path.expanduser("~/.cargo/bin/cargo"))
        if not found:
            raise CantRun("cargo not found: not in CARGO, on PATH or at ~/.cargo/bin/cargo")
    return os.path.abspath(found)   # it's started from crates/


def check_manifest(path, folder, name):
    """Raises CantRun if the Cargo.toml in folder would have `cargo test --test <name>` run another file than
    tests/<name>.rs: it has no [package] or a [workspace] of its own (a member's test may run), or gives the name to
    another file. False if this Python can't read it (cargo knows newer TOML), else True; one that isn't there, or
    whose entries make no sense, is cargo's to refuse."""
    try:
        with open(os.path.join(folder, "Cargo.toml"), "rb") as f:
            manifest = tomllib.load(f)
    except FileNotFoundError:
        return True
    except (OSError, ValueError):
        return False
    if not isinstance(manifest.get("package"), dict):
        raise CantRun(f"can't run {path}: its Cargo.toml has no [package]")
    if "workspace" in manifest:
        raise CantRun(f"can't run {path}: its Cargo.toml has a [workspace] of its own")
    entries = manifest.get("test")
    for entry in entries if isinstance(entries, list) else []:
        if isinstance(entry, dict) and entry.get("name") == name and isinstance(entry.get("path"), str) \
                and os.path.normpath(os.path.join(folder, entry["path"])) != os.path.join(folder, "tests", name + ".rs"):
            raise CantRun(f"can't run {path}: its Cargo.toml gives the name {name} to {entry['path']}")
    return True


def command(path, root):
    """(arguments, folder, whether what a pass means is known) for the test file at path; raises CantRun for one it
    can't run"""
    if ".." in path.split("/"):
        raise CantRun(f"can't run {path}: name it without ..")
    full = os.path.normpath(os.path.join(root, path))
    name = os.path.relpath(full, root)
    # where it really is: a link out of the repository is outside it
    if os.path.commonpath([root, os.path.realpath(full)]) != root or name.startswith(".." + os.sep):
        raise CantRun(f"can't run {path}: outside the repository")
    if not os.path.isfile(full):
        raise CantRun(f"can't run {path}: no such file")
    if name.endswith(".py") and not name.startswith("-"):   # (python would read -h.py as an option)
        return [sys.executable, name], root, True
    rust = RUST_TEST.fullmatch(name)
    if rust:
        crates = os.path.join(root, "crates")
        known = check_manifest(path, os.path.join(crates, rust[1]), rust[2])
        return [find_cargo(), "test", "--locked", "--manifest-path", f"{rust[1]}/Cargo.toml", "--test", rust[2]], \
            crates, known
    raise CantRun(f"can't run {path}: not a .py file or crates/<dir>/tests/<name>.rs")


def say(text):
    print(text, file=sys.stderr, flush=True)


def run_cargo(args, folder):
    """(exit code, whether any test passed or failed), cargo's output shown line by line as it comes"""
    tests = 0
    with subprocess.Popen(args, cwd=folder, stdout=subprocess.PIPE) as p:   # stderr, where cargo's own words go, is ours
        for line in p.stdout:
            sys.stdout.buffer.write(line)
            sys.stdout.buffer.flush()
            result = RESULT.match(COLOUR.sub(b"", line))
            if result:
                tests += int(result[1]) + int(result[2])
    return p.returncode, tests > 0


def main(paths):
    if not paths:
        say("no test file given: python3 tools/run_tests.py FILE...")
        return 2
    root = os.path.realpath(os.getcwd())
    commands, refused = [], False
    for path in paths:
        try:
            commands.append((path, *command(path, root)))
        except CantRun as e:
            say(str(e))
            refused = True
    if refused:
        say("nothing was run")
        return 2
    result, bad = 0, []
    for path, args, folder, known in commands:
        say(f"== {path}")
        try:
            if path.endswith(".rs"):
                code, tested = run_cargo(args, folder)
            else:
                code, tested = subprocess.run(args, cwd=folder).returncode, True
        except OSError as e:
            say(f"can't run {path}: {e}")
            result = 2
            continue
        if not tested:
            say(f"\nran no test: {path}")   # at the start of a line, even after output that didn't end its own
        if code != 0 or not tested:
            bad.append(path)
            result = max(result, 1)
        elif not known:
            say(f"can't tell which file cargo ran for {path}: {path.split('/tests/')[0]}/Cargo.toml can't be read here")
            result = 2
    for path in bad:
        say(f"failed: {path}")
    return result


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

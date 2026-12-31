#!/usr/bin/env python3
"""Runs any of the repository's test files, Python or Rust, from the repository's root.

  python3 tools/run_tests.py FILE...

A .py file runs with this Python: all that's checked is that it's in the repository and ends in .py, not that it holds
tests. crates/<dir>/tests/<name>.rs runs as `cargo test` for that one file, from crates/ so its toolchain file applies;
cargo is $CARGO, else the one on PATH, else ~/.cargo/bin/cargo.

crates/<dir>/tests/unit/<name>.rs is a module of the crate's library, named by a file in its src/ with
`#[path = "../tests/unit/<name>.rs"]`; one that no file there names is refused. It runs as `cargo test --lib`, narrowed
to its module where src/ shows surely where that is, else the whole library, and passes only if a test of that module
ran (in the whole library: a test of the module's name and a function's name in the file). Two such files of one crate
may run the library twice.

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
UNIT_TEST = re.compile(r"crates/([A-Za-z0-9_][A-Za-z0-9_-]*)/tests/unit/([A-Za-z0-9_][A-Za-z0-9_-]*)\.rs")
# A #[path] attribute, and the `mod` line it belongs to: the attribute's indent, its value, the module's name
NAMED = re.compile(r'''^([ \t]*)(?:#\[[^\]\n]*\][ \t]*)*#\[path[ \t]*=[ \t]*"([^"\n]*)"\]'''
                   r'''(?:[ \t]*(?://[^\n]*)?\n|[ \t]*#\[[^\]\n]*\])*'''
                   r'''[ \t]*(?:pub(?:\([^)\n]*\))?[ \t]+)?mod[ \t]+(\w+)[ \t]*;''', re.M)
RAN = re.compile(rb"test (\S+)(?: - should panic)? \.\.\. (?:ok|FAILED)\b")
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


def read(path):
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read()
    except OSError as e:
        raise CantRun(f"can't run: {e}") from e


def module_of(src, file):
    """The module path, as a list, of the file (relative to src/) in the library whose root is lib.rs; None unless
    each step of it is declared by a plain `mod` line of its own, with no #[path], in the file above it"""
    parts = file[:-len(".rs")].split("/")
    if parts == ["lib"]:
        return []
    if parts[-1] == "mod":
        parts.pop()
    for i, part in enumerate(parts):
        above = "/".join(parts[:i])
        parents = [above + "/mod.rs", above + ".rs"] if above else ["lib.rs"]
        declared = re.compile(rf"((?:^(?:#\[|//)[^\n]*\n)*)^(?:pub(?:\([^)\n]*\))? )?mod {re.escape(part)};", re.M)
        found = [m for p in parents if os.path.isfile(os.path.join(src, p))
                 for m in declared.finditer(read(os.path.join(src, p)))]
        if not found or any("#[path" in m[1] for m in found):
            return None
    return parts


def unit_module(path, folder, full, name):
    """(start of its tests' names, or None where that isn't sure; test of whether a test's name is one of the file's)
    for the unit test file at full, in the crate at folder; raises CantRun if no file in src/ names it"""
    src = os.path.join(folder, "src")
    found = []   # (module path or None, module name) of each naming
    for at, _, files in os.walk(src):
        for file in sorted(f for f in files if f.endswith(".rs")):
            for indent, value, mod in NAMED.findall(read(os.path.join(at, file))):
                if indent:   # inside another module, where the value is read from another folder
                    if value.endswith(f"tests/unit/{name}.rs"):
                        found.append((None, mod))
                elif os.path.normpath(os.path.join(at, value)) == full:
                    above = module_of(src, os.path.relpath(os.path.join(at, file), src))
                    found.append((None if above is None else [*above, mod], mod))
    if not found:
        raise CantRun(f"can't run {path}: no file in its crate's src/ names it with #[path]")
    if len(found) == 1 and found[0][0] is not None:
        prefix = "".join(part + "::" for part in found[0][0])
        return prefix, lambda test: test.startswith(prefix)
    mods = {mod for _, mod in found}
    functions = set(re.findall(r"\bfn[ \t]+(\w+)", read(full)))
    return None, lambda test: not mods.isdisjoint(test.split("::")[:-1]) and test.split("::")[-1] in functions


def command(path, root):
    """(arguments, folder, whether what a pass means is known, test of a test's name or None) for the test file at
    path; raises CantRun for one it can't run"""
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
        return [sys.executable, name], root, True, None
    rust = RUST_TEST.fullmatch(name)
    if rust:
        crates = os.path.join(root, "crates")
        known = check_manifest(path, os.path.join(crates, rust[1]), rust[2])
        return [find_cargo(), "test", "--locked", "--manifest-path", f"{rust[1]}/Cargo.toml", "--test", rust[2]], \
            crates, known, None
    unit = UNIT_TEST.fullmatch(name)
    if unit:
        crates = os.path.join(root, "crates")
        folder = os.path.join(crates, unit[1])
        known = check_manifest(path, folder, "")   # no [[test]] entry bears on the library
        prefix, mine = unit_module(path, folder, full, unit[2])
        args = [find_cargo(), "test", "--locked", "--manifest-path", f"{unit[1]}/Cargo.toml", "--lib"]
        return args + ([prefix] if prefix else []), crates, known, mine
    raise CantRun(f"can't run {path}: not a .py file or crates/<dir>/tests/[unit/]<name>.rs")


def say(text):
    print(text, file=sys.stderr, flush=True)


def run_cargo(args, folder, mine):
    """(exit code, whether any test passed or failed, and one that mine accepts where it's given), cargo's output shown
    line by line as it comes"""
    tests, seen = 0, mine is None
    with subprocess.Popen(args, cwd=folder, stdout=subprocess.PIPE) as p:   # stderr, where cargo's own words go, is ours
        for line in p.stdout:
            sys.stdout.buffer.write(line)
            sys.stdout.buffer.flush()
            plain = COLOUR.sub(b"", line)
            ran = RAN.match(plain)
            if ran and not seen:
                seen = mine(ran[1].decode("utf-8", "replace"))
            result = RESULT.match(plain)
            if result:
                tests += int(result[1]) + int(result[2])
    return p.returncode, tests > 0 and seen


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
    for path, args, folder, known, mine in commands:
        say(f"== {path}")
        try:
            if path.endswith(".rs"):
                code, tested = run_cargo(args, folder, mine)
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

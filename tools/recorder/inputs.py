"""Why a start-up case's before.input.sha256 differs between two recordings: the members of the two kept folders that
differ (README.md, "The folders, for the other side"). Says nothing where the digests agree, and always exits 0 but on
a wrong command: compare.py says whether the recordings differ.

    python3 -I -B inputs.py A B"""
import argparse, hashlib, json, os, sys, tarfile


def _digest(recording, case):
    with open(os.path.join(recording, "startup", case, "startup.json"), encoding="ascii") as f:
        return json.load(f)["before"]["input"]["sha256"]


def _members(recording, case):
    """{name: "<size> bytes, mode <mode>, sha256 <of its content>"}"""
    out = {}
    with tarfile.open(os.path.join(recording + ".inputs", case + ".tar.gz")) as tar:
        for info in tar:
            body = tar.extractfile(info).read() if info.isfile() else b""
            out[info.name] = f"{info.size} bytes, mode {info.mode:o}, sha256 {hashlib.sha256(body).hexdigest()}"
    return out


def differing(a, b):
    """The lines to print."""
    folder = os.path.join(a, "startup")
    for case in sorted(os.listdir(folder)) if os.path.isdir(folder) else ():
        try:
            if _digest(a, case) == _digest(b, case):
                continue
            yield f"startup/{case}: before.input.sha256 differs"
            one, two = _members(a, case), _members(b, case)
        except Exception as e:   # a case that failed has no digest, or a side kept no folder: the others are still said
            yield f"startup/{case}: its folders can't be read ({type(e).__name__})"
            continue
        names = [name for name in sorted({*one, *two}) if one.get(name) != two.get(name)]
        if not names:
            yield "  same members: the archives differ in their headers or their order"
        for name in names:
            for side, members in (("A", one), ("B", two)):
                yield f"  {name} in {side}: {members.get(name, 'not there')}"


def main(argv=None):
    parser = argparse.ArgumentParser(description="Which members of two recordings' start-up folders differ.")
    parser.add_argument("a", metavar="A")
    parser.add_argument("b", metavar="B")
    args = parser.parse_args(argv)
    for line in differing(args.a, args.b):
        print(line.encode("ascii", "backslashreplace").decode("ascii"))
    return 0


if __name__ == "__main__":
    sys.exit(main())

#!/usr/bin/env python3
"""CHANGELOG.md (Keep a Changelog), its fragments in changelog.d/, and the GitHub release's notes, for the release
workflow and CI.

  python3 .github/scripts/changelog.py check          the format: [Unreleased] first and empty, then releases newest
                                                      first, each "## [X.Y.Z] - YYYY-MM-DD" with Upgrade notes;
                                                      every fragment (below); and every release's notes fit on its
                                                      GitHub release
  python3 .github/scripts/changelog.py check --release
                                                      the same, and no fragment left: the tag's check (release.yml)
  python3 .github/scripts/changelog.py unreleased     the next release's section, as the fragments make it
  python3 .github/scripts/changelog.py fold 1.2.0 [--date YYYY-MM-DD]
                                                      the release's step: the fragments become "## [1.2.0] - date"
                                                      (today's UTC date by default) under an empty [Unreleased], the
                                                      link references at the foot follow, and the fragments go
  python3 .github/scripts/changelog.py notes 1.2.0    that release's section of CHANGELOG.md
  python3 .github/scripts/changelog.py release 1.2.0 [--repo OWNER/NAME] [--tag v1.2.0]
                                                      the GitHub release's notes (#1179), which release.yml uses
  python3 .github/scripts/changelog.py digests --app sha256:… --updater sha256:…
                                                      the release's notes from stdin, with both images' digests as
                                                      their last line (#1598)
  python3 .github/scripts/changelog.py title 1.2.0  the GitHub release's title (#1196): "Sanguity 1.2.0 (beta)" with
                                                      the app's stage (STAGE, server/general.py); a prerelease's, its version

A release's notes: with an overview, docs/release-notes/X.Y.Z.md (the app as a whole, for a release whose changelog
is too long for a release page, as 0.2.0's is), the overview, then its section's ### Upgrade notes, then a link to
CHANGELOG.md for every change; without one, its section as it is, then the link. Either way GitHub's limit for a
release's body (125,000 characters) is checked, and the Upgrade notes must be there. Links relative to the repo
(README.md#…, /deploy/) are made the tag's own, as a release page has no folder of its own to resolve them in. A
prerelease (1.2.0-rc.1) without a section or an overview of its own uses its release's (1.2.0). An overview for a
version not in the changelog yet is checked with the fragments' section as its section, so it's ready before the cut.

A fragment (suggestion box #77) is changelog.d/<n>.<section>.md: <n> the issue's or pull request's number (a second of
the same section for the same number <n>-2), <section> one of added, changed, removed, fixed, security, upgrade, and
its text exactly what goes under that heading: list items as CHANGELOG.md has them, an upgrade fragment the Upgrade
notes' text. No heading, no blank line between two items of a list. Every pull request adds one, never a line under
[Unreleased], so no two pull requests edit the same lines; changelog.d/README.md says so for contributors.

Standard library only.
"""
import datetime, json, os, re, sys

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), os.pardir, os.pardir)
PATH = os.path.join(ROOT, "CHANGELOG.md")
OVERVIEWS = os.path.join(ROOT, "docs", "release-notes")
FRAGMENTS = os.path.join(ROOT, "changelog.d")
POLICY = os.path.join(ROOT, "docker", "update.json")
# a fragment's section, its heading in CHANGELOG.md, in the changelog's order
KINDS = {"added": "Added", "changed": "Changed", "removed": "Removed", "fixed": "Fixed", "security": "Security",
         "upgrade": "Upgrade notes"}
FRAGMENT = re.compile(r"^(?P<n>\d+)(?:-(?P<nth>\d+))?\.(?P<kind>[^.]+)\.md$")
FRAGMENT_SHAPE = re.compile(r"^\d+(?:-\d+)?\.[^.]+\.md$")
NOTHING = "Nothing to do."
HEADING = re.compile(r"^## \[(?P<v>[^\]]+)\](?: - (?P<date>\d{4}-\d{2}-\d{2}))?\s*$")
VERSION = re.compile(r"^(\d+)\.(\d+)\.(\d+)(?:-([0-9A-Za-z.-]+))?$")
LIMIT = 125_000   # GitHub's most for a release's body, in characters
UPGRADE = "### Upgrade notes"
DIGEST = re.compile(r"^sha256:[0-9a-f]{64}$")
DIGESTS_LINE = "Image digests (one-click update): app {app}  updater {updater}"
DIGESTS_ROOM = 256   # kept free in LIMIT for DIGESTS_LINE, which release.yml adds once the images are pushed
REPO = "sanguity/sanguity"
LOCAL_LINK = re.compile(r"\]\((?!https?:|mailto:|#)/?([^)\s]+)\)")
GENERAL = os.path.join(ROOT, "server", "general.py")


def stage():
    """The app's stage (#1196): STAGE in server/general.py, read without importing the server; "" for none."""
    with open(GENERAL, encoding="utf-8") as f:
        m = re.search(r'^STAGE = "([^"]*)"', f.read(), re.M)
    if not m:
        sys.exit("server/general.py has no STAGE = \"...\"")
    return m.group(1)


def title(version):
    """The GitHub release's title: "Sanguity 0.2.0 (beta)"; a prerelease (0.2.0-rc.1) keeps its own, without the stage."""
    s = "" if "-" in version else stage()
    return f"Sanguity {version}" + (f" ({s})" if s else "")


def sections():
    """[(version, date, body)] in file order; body without the heading or the link references at the end."""
    out, cur = [], None
    with open(PATH, encoding="utf-8") as f:
        text = f.read()
    for line in text.splitlines():
        m = HEADING.match(line)
        if m:
            cur = [m.group("v"), m.group("date"), []]
            out.append(cur)
        elif cur is not None and not re.match(r"^\[[^\]]+\]: \S+$", line):
            cur[2].append(line)
    return [(v, d, "\n".join(b).strip()) for v, d, b in out]


def key(v):
    major, minor, patch, pre = VERSION.match(v).groups()
    return (int(major), int(minor), int(patch), pre is None, pre or "")


def upgrade_notes(body):
    """A section's ### Upgrade notes, up to the next ### or ## heading, without its own heading; None without one."""
    m = re.search(r"^### Upgrade notes[ \t]*\n(.*?)(?=^##+ |\Z)", body, re.S | re.M)
    return m.group(1).strip() if m else None


def overview(version):
    """docs/release-notes/<version>.md, or the release's for a prerelease without its own; None without either."""
    for v in (version, version.split("-", 1)[0]):
        p = os.path.join(OVERVIEWS, v + ".md")
        if os.path.isfile(p):
            with open(p, encoding="utf-8") as f:
                return f.read().strip()
    return None


def section(version, unreleased=False):
    """The version's section's body, or its release's for a prerelease without one (with unreleased: the fragments'
    section when neither is there yet); None without."""
    s = {v: body for v, _, body in sections() if v != "Unreleased"}
    for v in (version, version.split("-", 1)[0]):
        if s.get(v):
            return s[v]
    return (unreleased_body() or None) if unreleased else None


def fragments():
    """([(sort key, kind, name, text)] of the well-named fragments, [what's wrong]) of changelog.d/ (its README.md
    aside)."""
    found, errors = [], []
    names = sorted(os.listdir(FRAGMENTS)) if os.path.isdir(FRAGMENTS) else []
    for name in names:
        if name == "README.md":
            continue
        where = f"changelog.d/{name}"
        m = FRAGMENT.match(name)
        if not m or not FRAGMENT_SHAPE.match(name):
            errors.append(f"{where} isn't named <number>.<section>.md (a second one: <number>-2.<section>.md), "
                          f"with a section of {', '.join(KINDS)}")
            continue
        if m.group("kind") not in KINDS:
            errors.append(f"{where}: \"{m.group('kind')}\" isn't a section: one of {', '.join(KINDS)}")
            continue
        path = os.path.join(FRAGMENTS, name)
        if not os.path.isfile(path):
            errors.append(f"{where} isn't a file")
            continue
        with open(path, encoding="utf-8") as f:
            text = f.read().strip("\n")
        if not text.strip():
            errors.append(f"{where} is empty: write the entry, as it goes under ### {KINDS[m.group('kind')]}")
            continue
        lines = text.splitlines()
        heads = [i + 1 for i, line in enumerate(lines) if re.match(r"#{1,6}(\s|$)", line)]
        if heads:
            errors.append(f"{where}: line {heads[0]} is a heading: a fragment is only what goes under its section's "
                          "heading, which the release writes")
            continue
        loose = loose_lists(lines)
        if loose:
            errors += [f"{where}: {e}" for e in loose]
            continue
        found.append(((int(m.group("n")), int(m.group("nth") or 1)), m.group("kind"), name, text.rstrip()))
    return found, errors


def unreleased_body():
    """The next release's section as the fragments make it: the sections in the changelog's order, each one's entries
    in number order, and "Nothing to do." as the Upgrade notes without an upgrade fragment; "" without fragments."""
    found = fragments()[0]
    if not found:
        return ""
    parts = []
    for kind, heading in KINDS.items():
        texts = [text for _, k, _, text in sorted(found) if k == kind]
        if kind == "upgrade" and not texts:
            texts = [NOTHING]
        if texts:
            body = texts[0]
            for t in texts[1:]:   # list items follow on; a paragraph gets its blank line
                body += ("\n" if t.startswith("- ") and body.splitlines()[-1].startswith(("- ", " ")) else "\n\n") + t
            parts.append(f"### {heading}\n{body}")
    return "\n\n".join(parts)


def unreleased():
    """The [Unreleased] section as the fragments make it (the `unreleased` command)."""
    return unreleased_body()


def release_notes(version, repo=REPO, tag=None, unreleased=False):
    """(the GitHub release's notes, []) or (None, [what's wrong])."""
    tag = tag or "v" + version
    body = section(version, unreleased)
    if body is None:
        return None, [f"CHANGELOG.md has no notes for {version}: fold the fragments into its section "
                      f"(python3 .github/scripts/changelog.py fold {version}) before tagging"]
    notes = upgrade_notes(body)
    if not notes:
        return None, [f"{version}'s section has no {UPGRADE} (write \"Nothing to do.\" when there is nothing)"]
    over = overview(version)
    blob = f"https://github.com/{repo}/blob/{tag}/"
    parts = [over, "## Upgrade notes\n\n" + notes] if over else [body]
    parts.append("---\n"
                 f"Every change: [CHANGELOG.md]({blob}CHANGELOG.md). "
                 f"**Image:** `ghcr.io/{repo}:{version}` (linux/amd64, linux/arm64, linux/arm/v7). "
                 f"One-click updates: the optional `ghcr.io/{repo}-updater:{version}` ([README]({blob}README.md#one-click-updates-optional)). "
                 f"Upgrading: [README]({blob}README.md#upgrading-to-a-release).")
    text = LOCAL_LINK.sub(lambda m: f"]({blob}{m.group(1)})", "\n\n".join(parts)) + "\n"
    if len(text) > LIMIT - DIGESTS_ROOM:
        where = f"docs/release-notes/{version.split('-', 1)[0]}.md" if over else f"its section (give it an overview, docs/release-notes/{version}.md)"
        return None, [f"{version}'s release notes are {len(text):,} characters, more than a GitHub release takes "
                      f"({LIMIT:,}, with room kept for the images' digests): shorten {where}"]
    return text, []


def with_digests(body, app, updater):
    """(#1598) The notes with both images' digests as their last line, replacing any earlier such line.
    (text, []) or (None, [why])."""
    for name, d in (("app", app), ("updater", updater)):
        if not DIGEST.match(d or ""):
            return None, [f"the {name} digest {d!r} is not sha256: and 64 lower-case hex digits"]
    prefix = DIGESTS_LINE.split("{", 1)[0]
    kept = [l for l in body.split("\n") if not l.startswith(prefix)]
    text = "\n".join(kept).rstrip() + "\n\n" + DIGESTS_LINE.format(app=app, updater=updater) + "\n"
    if len(text) > LIMIT:
        return None, [f"with the digests line the notes are {len(text):,} characters, more than a GitHub release "
                      f"takes ({LIMIT:,})"]
    return text, []


def digests(args):
    if len(args) != 4 or sorted(args[::2]) != ["--app", "--updater"]:
        sys.exit(__doc__)
    given = dict(zip(args[::2], args[1::2]))
    text, errors = with_digests(sys.stdin.read(), given["--app"], given["--updater"])
    if errors:
        print("\n".join(errors), file=sys.stderr)
        return 1
    sys.stdout.write(text)
    return 0


def loose_lists(lines=None):
    """A blank line between two items of one list makes the whole list loose: every item rendered as a spaced-out
    paragraph, in the changelog and on a release page (#1204). Of CHANGELOG.md, or of the lines given (a fragment's)."""
    if lines is None:
        with open(PATH, encoding="utf-8") as f:
            lines = f.read().splitlines()
    return [f"line {i + 1}: a blank line between two items of a list spaces out the whole list; remove it"
            for i in range(1, len(lines) - 1)
            if not lines[i].strip() and re.match(r"(- |  +\S)", lines[i - 1]) and lines[i + 1].startswith("- ")]


def check(*args):
    """The format (see the top); with --release (the tag's check), also that no fragment is left to fold."""
    if any(a != "--release" for a in args):
        sys.exit(__doc__)
    errors, s = [], sections()
    if not s or s[0][0] != "Unreleased":
        errors.append("the first section must be ## [Unreleased]")
    elif s[0][2]:
        errors.append("lines under ## [Unreleased]: add a fragment in changelog.d/ instead (changelog.d/README.md "
                      "says how); [Unreleased] stays empty until a release folds the fragments in")
    found, bad = fragments()
    errors += bad
    if "--release" in args and (found or bad):
        n = len(found) + len(bad)
        errors.append(f"changelog.d/ still has {n} fragment{'s' if n != 1 else ''}: fold them into the release's "
                      "section (python3 .github/scripts/changelog.py fold X.Y.Z), or its notes would leave them out")
    released = s[1:] if s and s[0][0] == "Unreleased" else s
    for v, d, body in released:
        if not VERSION.match(v):
            errors.append(f"[{v}] isn't a version (MAJOR.MINOR.PATCH, optionally -PRERELEASE)")
            continue
        if not d:
            errors.append(f"[{v}] has no date: ## [{v}] - YYYY-MM-DD")
        if UPGRADE not in body:
            errors.append(f"[{v}] has no {UPGRADE} (write \"Nothing to do.\" when there is nothing)")
        else:
            errors += release_notes(v)[1]
    versions = [v for v, _, _ in released if VERSION.match(v)]
    if versions != sorted(versions, key=key, reverse=True):
        errors.append("releases must be newest first")
    if len(set(versions)) != len(versions):
        errors.append("a version appears twice")
    # an overview for a release not cut yet: [Unreleased] stands in for its section
    for name in sorted(os.listdir(OVERVIEWS)) if os.path.isdir(OVERVIEWS) else []:
        v = name[:-3] if name.endswith(".md") else name
        if not VERSION.match(v):
            errors.append(f"docs/release-notes/{name} isn't named for a version (X.Y.Z.md)")
        elif v not in versions:
            errors += release_notes(v, unreleased=True)[1]
    errors += loose_lists()
    for e in errors:
        print(e if e.startswith("changelog.d/") else f"CHANGELOG.md: {e}", file=sys.stderr)
    return 1 if errors else 0


def notes(version):
    for v, _, body in sections():
        if v == version:
            if not body:
                break
            print(body)
            return 0
    print(f"CHANGELOG.md has no notes for {version}: fold the fragments into its section (python3 "
          f".github/scripts/changelog.py fold {version}) before tagging", file=sys.stderr)
    return 1


def fold(args):
    """The release's step: the fragments become "## [X.Y.Z] - date" under an empty [Unreleased], the link references
    at the foot follow ([Unreleased] compares from the new tag to dev, the new version from the previous one), and the
    fragments are deleted. Refuses, changing nothing, a version already there, no fragments, or a wrong one, or until
    docker/update.json's release is the version (its manual_steps read against the Upgrade notes, #1598)."""
    def refuse(why):
        print(f"changelog.py fold: {why}", file=sys.stderr)
        return 1
    if not args or (len(args) not in (1, 3)) or (len(args) == 3 and args[1] != "--date"):
        sys.exit(__doc__)
    version = args[0]
    date = args[2] if len(args) == 3 else datetime.datetime.now(datetime.timezone.utc).date().isoformat()
    if not VERSION.match(version) or "-" in version:
        return refuse(f"{version} isn't a release's version (MAJOR.MINOR.PATCH; a prerelease is tagged on its "
                      "release's section, without a fold of its own)")
    try:
        datetime.date.fromisoformat(date)
    except ValueError:
        return refuse(f"{date} isn't a date (YYYY-MM-DD)")
    s = sections()
    if not s or s[0][0] != "Unreleased":
        return refuse("CHANGELOG.md's first section must be ## [Unreleased]")
    if s[0][2]:
        return refuse("there are lines under ## [Unreleased]: move them into fragments in changelog.d/ first")
    released = [v for v, _, _ in s[1:] if VERSION.match(v)]
    if version in released:
        return refuse(f"{version} is already in CHANGELOG.md")
    found, bad = fragments()
    if bad:
        for e in bad:
            print(e, file=sys.stderr)
        return refuse("fix the fragments above first")
    if not found:
        return refuse("no fragments in changelog.d/: nothing to release")
    try:
        with open(POLICY, encoding="utf-8") as f:
            policy = json.load(f)
        if not isinstance(policy, dict):
            raise ValueError("not an object")
    except (OSError, ValueError) as e:
        return refuse(f"docker/update.json can't be read ({e}): it holds the release, one_click_from and manual_steps")
    if policy.get("release") != version:
        notes = [text for _, kind, _, text in found if kind == "upgrade"]
        return refuse(f"docker/update.json says release {policy.get('release')}: read this release's Upgrade notes "
                      "(below), set manual_steps to true if any asks a release install to do something by hand "
                      f"(else false), and release to {version}; then fold again\n\n"
                      + ("\n\n".join(notes) if notes else "Nothing to do."))
    previous = max(released, key=key) if released else None
    with open(PATH, encoding="utf-8") as f:
        text = f.read()
    text = re.sub(r"^## \[Unreleased\][ \t]*\n+", lambda m: f"## [Unreleased]\n\n## [{version}] - {date}\n\n"
                  f"{unreleased_body()}\n\n", text, count=1, flags=re.M)
    compare = f"https://github.com/{REPO}/compare/"
    refs = f"[Unreleased]: {compare}v{version}...dev\n" + (
        f"[{version}]: {compare}v{previous}...v{version}\n" if previous else
        f"[{version}]: https://github.com/{REPO}/releases/tag/v{version}\n")
    if re.search(r"^\[Unreleased\]: \S+\n?", text, re.M):
        text = re.sub(r"^\[Unreleased\]: \S+\n?", lambda m: refs, text, count=1, flags=re.M)
    else:
        text = text.rstrip("\n") + "\n\n" + refs
    with open(PATH, "w", encoding="utf-8") as f:
        f.write(text)
    for _, _, name, _ in found:
        os.remove(os.path.join(FRAGMENTS, name))
    return 0


def release(args):
    version, repo, tag = args[0], REPO, None
    rest = args[1:]
    while rest:
        flag, value, rest = rest[0], rest[1] if len(rest) > 1 else None, rest[2:]
        if flag == "--repo" and value:
            repo = value
        elif flag == "--tag" and value:
            tag = value
        else:
            sys.exit(__doc__)
    text, errors = release_notes(version, repo, tag)
    for e in errors:
        print(f"CHANGELOG.md: {e}", file=sys.stderr)
    if text is None:
        return 1
    sys.stdout.write(text)
    return 0


def main(argv):
    cmd, rest = (argv[0] if argv else None), argv[1:]
    if cmd == "check":
        return check(*rest)
    if cmd == "unreleased" and not rest:
        body = unreleased()
        if body:
            print(body)
        return 0
    if cmd == "fold":
        return fold(rest)
    if cmd == "notes" and len(rest) == 1:
        return notes(rest[0])
    if cmd == "title" and len(rest) == 1:
        print(title(rest[0]))
        return 0
    if cmd == "digests":
        return digests(rest)
    if cmd == "release" and rest:
        return release(rest)
    sys.exit(__doc__)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

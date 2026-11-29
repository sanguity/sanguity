#!/usr/bin/env python3
"""CHANGELOG.md (Keep a Changelog) and the GitHub release's notes, for the release workflow and CI.

  python3 .github/scripts/changelog.py check          the format: [Unreleased] first, then releases newest
                                                      first, each "## [X.Y.Z] - YYYY-MM-DD" with Upgrade notes;
                                                      and every release's notes (below) fit on its GitHub release
  python3 .github/scripts/changelog.py notes 1.2.0    that release's section of CHANGELOG.md
  python3 .github/scripts/changelog.py release 1.2.0 [--repo OWNER/NAME] [--tag v1.2.0]
                                                      the GitHub release's notes (#1179), which release.yml uses
  python3 .github/scripts/changelog.py title 1.2.0  the GitHub release's title (#1196): "Sanguity 1.2.0 (beta)" with
                                                      the app's stage (STAGE, server/general.py); a prerelease's, its version

A release's notes: with an overview, docs/release-notes/X.Y.Z.md (the app as a whole, for a release whose changelog
is too long for a release page, as 0.2.0's is), the overview, then its section's ### Upgrade notes, then a link to
CHANGELOG.md for every change; without one, its section as it is, then the link. Either way GitHub's limit for a
release's body (125,000 characters) is checked, and the Upgrade notes must be there. Links relative to the repo
(README.md#…, /deploy/) are made the tag's own, as a release page has no folder of its own to resolve them in. A
prerelease (1.2.0-rc.1) without a section or an overview of its own uses its release's (1.2.0). An overview for a
version not in the changelog yet is checked with [Unreleased] as its section, so it's ready before the heading's cut.

Standard library only.
"""
import os, re, sys

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), os.pardir, os.pardir)
PATH = os.path.join(ROOT, "CHANGELOG.md")
OVERVIEWS = os.path.join(ROOT, "docs", "release-notes")
HEADING = re.compile(r"^## \[(?P<v>[^\]]+)\](?: - (?P<date>\d{4}-\d{2}-\d{2}))?\s*$")
VERSION = re.compile(r"^(\d+)\.(\d+)\.(\d+)(?:-([0-9A-Za-z.-]+))?$")
LIMIT = 125_000   # GitHub's most for a release's body, in characters
UPGRADE = "### Upgrade notes"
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
    """The version's section's body, or its release's for a prerelease without one (with unreleased: [Unreleased]'s
    when neither is there yet); None without."""
    s = {v: body for v, _, body in sections()}
    for v in (version, version.split("-", 1)[0]) + (("Unreleased",) if unreleased else ()):
        if s.get(v):
            return s[v]
    return None


def release_notes(version, repo=REPO, tag=None, unreleased=False):
    """(the GitHub release's notes, []) or (None, [what's wrong])."""
    tag = tag or "v" + version
    body = section(version, unreleased)
    if body is None:
        return None, [f"CHANGELOG.md has no notes for {version}: add a \"## [{version}] - YYYY-MM-DD\" section (move "
                      "what's under [Unreleased] into it) before tagging"]
    notes = upgrade_notes(body)
    if not notes:
        return None, [f"{version}'s section has no {UPGRADE} (write \"Nothing to do.\" when there is nothing)"]
    over = overview(version)
    blob = f"https://github.com/{repo}/blob/{tag}/"
    parts = [over, "## Upgrade notes\n\n" + notes] if over else [body]
    parts.append("---\n"
                 f"Every change: [CHANGELOG.md]({blob}CHANGELOG.md). "
                 f"**Image:** `ghcr.io/{repo}:{version}` (linux/amd64, linux/arm64, linux/arm/v7). "
                 f"Upgrading: [README]({blob}README.md#upgrading-to-a-release).")
    text = LOCAL_LINK.sub(lambda m: f"]({blob}{m.group(1)})", "\n\n".join(parts)) + "\n"
    if len(text) > LIMIT:
        where = f"docs/release-notes/{version.split('-', 1)[0]}.md" if over else f"its section (give it an overview, docs/release-notes/{version}.md)"
        return None, [f"{version}'s release notes are {len(text):,} characters, more than a GitHub release takes "
                      f"({LIMIT:,}): shorten {where}"]
    return text, []


def check():
    errors, s = [], sections()
    if not s or s[0][0] != "Unreleased":
        errors.append("the first section must be ## [Unreleased]")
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
    for e in errors:
        print(f"CHANGELOG.md: {e}", file=sys.stderr)
    return 1 if errors else 0


def notes(version):
    for v, _, body in sections():
        if v == version:
            if not body:
                break
            print(body)
            return 0
    print(f"CHANGELOG.md has no notes for {version}: add a \"## [{version}] - YYYY-MM-DD\" section (move what's under "
          "[Unreleased] into it) before tagging", file=sys.stderr)
    return 1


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


if __name__ == "__main__":
    if sys.argv[1:2] == ["check"]:
        sys.exit(check())
    if sys.argv[1:2] == ["notes"] and len(sys.argv) == 3:
        sys.exit(notes(sys.argv[2]))
    if sys.argv[1:2] == ["title"] and len(sys.argv) == 3:
        print(title(sys.argv[2]))
        sys.exit(0)
    if sys.argv[1:2] == ["release"] and len(sys.argv) >= 3:
        sys.exit(release(sys.argv[2:]))
    sys.exit(__doc__)

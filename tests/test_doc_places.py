#!/usr/bin/env python3
"""The places of the app the docs and the deploy templates send people to (#1173): every "Settings → Install →
General → Host" (or "Profile → Sharing → People", or a template's "Settings, Install, General, Host") names places
that exist, each in the one before it, as www/js/groups.js lists them: a part (You, Install; About, Dashboard and labs,
Sharing), a group's title, then one of its parts' titles (a palette entry's, or its card's heading on the page). A
section renamed or moved (Needs a restart, General → About, Settings → Dashboard) fails here until each mention of it
follows. Words after a place's name ("General says so once", "Install's sections") are prose, and pass.

And (#1343) the tests the security review names: each row of its "Reachable without an account" and "Settings that
change who can reach what" names a test file that exists, and each test it names is one.

  python3 tests/test_doc_places.py
"""
import glob, os, re, tempfile, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
def read(p):
    with open(os.path.join(ROOT, p), encoding="utf-8") as f:
        return f.read()
def changelog_upgrade_notes(root=ROOT):
    """CHANGELOG.md's "### Upgrade notes" sections (they go out on the release page, #1222), and the next release's not
    folded in yet, changelog.d/<n>.upgrade.md (suggestion box #77): what each release's entries said about places in
    their day isn't checked, these are."""
    with open(os.path.join(root, "CHANGELOG.md"), encoding="utf-8") as f:
        notes = re.findall(r"^### Upgrade notes\n(.*?)(?=^## |\Z)", f.read(), re.M | re.S)
    for p in sorted(glob.glob("changelog.d/*.upgrade.md", root_dir=root)):
        with open(os.path.join(root, p), encoding="utf-8") as f:
            notes.append(f.read())
    return "\n".join(notes)
DOCS = ["README.md", "CONTRIBUTING.md", "SECURITY.md", ".env.example", "compose.yaml", "compose.release.yaml",
        "docker/allinone.py",
        *glob.glob("docs/**/*.md", root_dir=ROOT, recursive=True),
        *(p for p in glob.glob("deploy/**/*", root_dir=ROOT, recursive=True) if re.search(r"\.(md|ya?ml|xml|py)$", p))]
ARROW = re.compile(r"\b(Settings|Profile)((?: → [^→\n]+?)+?)(?=$| → $|[.;:,)(\]`*\"<>{}|])", re.M)
COMMA = re.compile(r"\bSettings((?:, [A-Z][\w -]*)+)")   # the TrueNAS and Unraid fields' own way: "Settings, Install, General, Host"
# places a slice names before the slice that builds them has landed: each must not exist yet (so its entry goes once
# it does), and is taken as existing meanwhile (owner OK 2026-12-18)
TO_COME = {}


def places():
    """{page title: {"parts": {part: [group titles]}, "groups": {title: {its parts' titles}}}} from groups.js and the
    pages' card headings."""
    js, sections = read("www/js/groups.js"), read("server/settings.py")
    out = {}
    for name, page, title, body in re.findall(r'\n  (\w+): \{page: "([\w.]+)", title: "([^"]+)".*?groups: \[(.*?)\n  \]\}', js, re.S):
        html = read(os.path.join("www", page))
        p = out[title] = {"parts": {}, "groups": {}}
        for g in re.split(r'\n    \{id: ', body)[1:]:
            t = re.match(r'"[\w-]+", title: "([^"]+)"', g)
            if not t:
                continue
            own = {f for f in re.findall(r'\[\["([^"]+)", "|\], \["([^"]+)", "|\n\s+\["([^"]+)", "', g) for f in f if f}
            has = re.search(r'has: \[([^\]]*)\]', g)
            for cid in re.findall(r'"([\w-]+)"', has.group(1) if has else ""):
                h = re.search(r'id="' + re.escape(cid) + r'"[^>]*>\s*<h2[^>]*>([^<]+)</h2>', html)
                if h:
                    own.add(h.group(1).strip())
                own.update(re.findall(r'^section\("' + re.escape(cid.removeprefix("sec-")) + r'", "([^"]+)"', sections, re.M))   # (drawn from the server's list)
            title_g = t.group(1)
            p["groups"][title_g] = own
            part = re.search(r'part: "([^"]+)"', g.split("finds:")[0])
            if part:
                p["parts"].setdefault(part.group(1), []).append(title_g)
    return out


def named(text, names):
    """The name text starts with, of names (the longest), else None: a name alone, or followed by prose."""
    for n in sorted(names, key=len, reverse=True):
        base = re.sub(r" \(.*\)$", "", n)   # "Connected sources (experimental)" is "Connected sources" too
        for m in (n, base):
            if text == m or text.startswith(m) and re.match(r"(?:'s|’s|'|’|\s+[a-z])", text[len(m):]):
                return n
    return None


def wrong(P, path, flat):
    """Each chain of places in flat (a file's text on one line) that doesn't exist, as "path: Settings → …"."""
    bad = []
    chains = [(m.group(1), [s.strip().strip("[*`") for s in m.group(2).split(" → ")[1:]]) for m in ARROW.finditer(flat)]
    if path.startswith("deploy/"):
        chains += [("Settings", [s.strip() for s in m.group(1).split(", ")[1:]]) for m in COMMA.finditer(flat)]
    for page, steps in chains:
        where, said = P[page], page
        steps = [re.split(r"[\]\[(]", st)[0].strip() for st in steps]
        if not steps or not steps[0]:
            continue
        # a part (You, Install), then one of its groups; or one of the page's groups at once (the longer name wins:
        # "About this person" is a group, not the part About with words after it)
        part, g = named(steps[0], where["parts"]), named(steps[0], where["groups"])
        i, choices = 0, where["groups"]
        if part and len(part) >= len(g or ""):
            said += " → " + part
            if steps[0] != part:
                continue   # words after it: "Install's sections"
            i, choices = 1, where["parts"][part]
        if i >= len(steps) or not steps[i]:
            continue
        g = named(steps[i], choices)
        if not g:
            bad.append(f"{path}: {said} → {steps[i]}")
            continue
        said += " → " + g
        if steps[i] not in (g, re.sub(r" \(.*\)$", "", g)) or i + 1 >= len(steps) or not steps[i + 1]:
            continue   # words after it, or the last
        if not named(steps[i + 1], where["groups"][g]):   # (a part's own sub-headings, past it, aren't checked)
            bad.append(f"{path}: {said} → {steps[i + 1]}")
    return bad


def coming(bad):
    """Whether a place wrong() found is one of TO_COME's, with or without words after it."""
    return any(re.fullmatch(r"[^:]+: " + re.escape(p) + r"(?: .*)?", bad) for p in TO_COME)


class DocPlaces(unittest.TestCase):
    def test_every_place_named_exists(self):
        P = places()
        self.assertTrue(P.get("Settings", {}).get("groups") and P.get("Profile", {}).get("groups"), "groups.js read")
        bad = []
        for path in [*DOCS, "CHANGELOG.md (Upgrade notes)"]:
            text = changelog_upgrade_notes() if path.startswith("CHANGELOG") else read(path)
            flat = re.sub(r"\s*\n[ \t]*(?:#|\{#|//)?[ \t]*", " ", text)   # a chain wrapped onto the next line, a comment's too
            bad += wrong(P, path, flat)
        self.maxDiff = None
        self.assertEqual([b for b in bad if not coming(b)], [], "places the docs name that don't exist (www/js/groups.js)")

    def test_places_to_come_dont_exist_yet(self):
        """TO_COME's places aren't in groups.js yet: once one is, its entry goes."""
        P = places()
        for place in TO_COME:
            self.assertEqual(wrong(P, "TO_COME", place), [f"TO_COME: {place}"], f"{place} exists now: take it out of TO_COME")

    def test_an_upgrade_fragment_is_read_too(self):   # suggestion box #77
        """Upgrade notes not yet folded into CHANGELOG.md are changelog.d/<n>.upgrade.md fragments: their places are
        checked as the changelog's are, and the other sections' fragments, like its other sections, aren't."""
        d = tempfile.mkdtemp(prefix="sanguity-places-")
        os.makedirs(os.path.join(d, "changelog.d"))
        for name, text in (("CHANGELOG.md", "## [Unreleased]\n\n## [1.0.0] - 2026-01-01\n\n### Upgrade notes\nSee Settings → Install → General.\n"),
                           ("changelog.d/7.upgrade.md", "Then open Settings → Install → No such\n  group at all.\n"),
                           ("changelog.d/8.fixed.md", "- Settings → Gone → Too (#8).\n")):
            with open(os.path.join(d, name), "w", encoding="utf-8") as f:
                f.write(text)
        text = changelog_upgrade_notes(d)
        self.assertIn("See Settings → Install → General.", text)
        self.assertIn("Settings → Install → No such", text)
        self.assertNotIn("Gone", text)
        flat = re.sub(r"\s*\n[ \t]*(?:#|\{#|//)?[ \t]*", " ", text)
        self.assertEqual(wrong(places(), "CHANGELOG.md (Upgrade notes)", flat),
                         ["CHANGELOG.md (Upgrade notes): Settings → Install → No such group at all"])

    def test_connected_sources_documented_for_developers_only(self):   # #1442
        """Connected sources are hidden while off (#1442): the README and .env.example name none of them (whatever the line breaks), and
        docs/connected-sources.md is the one place that says how to turn them on. When connected sources come back,
        this test goes with the sections' return to the README."""
        words = ["Connected sources", "connected source", "connected-source", "Find your provider", "Finding your provider",
                 "Portals and health plans", "SMART on FHIR", "CONNECTED_SOURCES", "SYNC_HOURS", "#connected-sources",
                 "#finding-your-provider"]
        found = [f"{path} says {w!r}" for path in ("README.md", ".env.example") for w in words if w in " ".join(read(path).split())]
        self.assertEqual(found, [], "no connected sources outside docs/connected-sources.md")
        note = read("docs/connected-sources.md")
        for needed in ("python -m server.manage config set CONNECTED_SOURCES 1", "Settings → Install → Connected sources (experimental)"):
            self.assertIn(needed, note)

    def test_the_apps_help_names_todays_places(self):   # #1234
        """The app's own help texts, messages and the start-up log name places as they are now: the Sharing page and the
        Settings page's This person are the profile's page ("Profile → Sharing → Calendar feed", "the profile page →
        Milestones"), Units and Dates and times are under Settings → Display, Notifications under Settings → You, and
        Install's Accounts is "Accounts and sign-in". Its words, not its comments or docstrings, which may say where a
        thing was."""
        P, bad = places(), []
        for path in sorted({*glob.glob("www/*.html", root_dir=ROOT), *glob.glob("www/js/*.js", root_dir=ROOT),
                            *glob.glob("server/**/*.py", root_dir=ROOT, recursive=True), "README.md", "compose.yaml",
                            "compose.release.yaml"}):
            if path == "server/directory/build.py":
                continue   # the provider directory is connected sources', its words are batch 6's (#1442)
            text = read(path)
            if path.endswith(".yaml"):
                flat = " ".join(text.split())   # (its comments are what people read there)
                bad += [f"{path}: …{flat[max(0, m.start() - 40):m.end() + 20]}…" for m in re.finditer(r"\bAdmin → ", flat)]
                continue
            if path.endswith(".py"):
                text = re.sub(r'"""[\s\S]*?"""', "", text)
                text = re.sub(r"(?m)(^|\s)#(?![\w{]).*$", "", text)
            else:
                text = re.sub(r"/\*[\s\S]*?\*/|<!--[\s\S]*?-->", "", text)
                text = re.sub(r"(?m)(^|[\s;,(){}])//.*$", r"\1", text) if path.endswith(".js") else text
            flat = re.sub(r'\s*"\s*\n\s*f?"\s*|\s*\n\s*', " ", text)   # a Python string wrapped onto the next line
            # and each place named exists, as the docs' do (not an iPhone's own "Settings → Apps → Calendar", nor a place
            # put together in code, server_settings.py's "Settings → Install → " + its section)
            bad += [b for b in wrong(P, path, flat) if not re.search(r"Settings → Apps\b|\" \+", b)]
            for m in re.finditer(r"\b(?:its |the |on )?Sharing page\b(?!'s old)|\bthe Settings page\b|(?<!Profile → )(?<!Profile, )\bSharing → [A-Z]|"
                                 r"(?<!Settings → )\bInstall → Accounts\b(?! and sign-in)|\bSettings → Install → Accounts\b(?! and sign-in)|"
                                 r"\bSettings → (?:Units|Dates and times|Notifications|Milestones|This person)\b", flat):
                bad.append(f"{path}: …{flat[max(0, m.start() - 40):m.end() + 20]}…")
        self.maxDiff = None
        self.assertEqual([b for b in bad if not coming(b)], [], "places the app's own words name that have moved (www/js/groups.js has them now)")
        self.assertTrue(P["Settings"]["parts"].get("You") and "Display" in P["Settings"]["groups"], "groups.js read")


# ---------------------------------------------------------------- the security review's tests named (#1343)
REVIEW = "docs/security-review.md"


def review_section(text, heading):
    """The text under docs/security-review.md's "## heading", up to the next "## ", or None."""
    m = re.search(r"^## " + re.escape(heading) + r"\n(.*?)(?=^## |\Z)", text, re.M | re.S)
    return m.group(1) if m else None


def table_rows(body):
    """Each row of each table in body, past its header and its rule."""
    out = []
    for block in re.split(r"\n[ \t]*\n", body):
        lines = [ln for ln in block.splitlines() if ln.startswith("|")]
        out += lines[2:]
    return out


def tests_unnamed(where, text):
    """What text says of the tests that isn't so: no tests/test_*.py named, a file named that doesn't exist, or a test
    named (`test_x`, `Class.test_x`) that none of the files it names defines."""
    files = sorted(set(re.findall(r"tests/(test_\w+\.py)", text)))
    if not files:
        return [f"{where}: names no tests/test_*.py"]
    bad = [f"{where}: tests/{f} doesn't exist" for f in files if not os.path.isfile(os.path.join(ROOT, "tests", f))]
    source = "\n".join(read(os.path.join("tests", f)) for f in files if os.path.isfile(os.path.join(ROOT, "tests", f)))
    for name in sorted(set(re.findall(r"`(?:[A-Z]\w*\.)?(test_\w+)`", text))):
        if not re.search(r"^\s*def " + name + r"\(", source, re.M):
            bad.append(f"{where}: {name} isn't a test in {', '.join(files)}")
    return bad


class SecurityReviewTests(unittest.TestCase):
    """(#1343) docs/security-review.md's "Reachable without an account" ranks every way in without an account, and
    "Settings that change who can reach what" the settings whose guards read one another: each row names the test
    that holds it, a tests/ file that exists, and each test it names by name is one of that file's."""

    def rows_of(self, heading, at_least):
        body = review_section(read(REVIEW), heading)
        self.assertIsNotNone(body, f"{REVIEW} has a section \"## {heading}\"")
        rows = table_rows(body)
        self.assertGreaterEqual(len(rows), at_least, heading)
        return body, rows

    def test_reachable_without_an_account_ranked_each_row_naming_its_test(self):
        body, rows = self.rows_of("Reachable without an account", 9)
        firsts = [r.split("|")[1].strip() for r in rows]
        self.assertEqual(firsts, [str(i) for i in range(1, len(rows) + 1)], "ranked 1, 2, 3, ... in order")
        for way in ("Share link", "SMART Health Link", "Calendar feed", "phone receiver", "Sign-in", "First-run setup",
                    "OIDC", "Static files", "healthz"):
            self.assertTrue(any(way.lower() in r.lower() for r in rows), f"a row for {way}")
        bad = [b for i, r in enumerate(rows, 1) for b in tests_unnamed(f"row {i}", r)]
        self.maxDiff = None
        self.assertEqual(bad, [])

    def test_settings_that_change_access_each_pair_naming_its_test(self):
        body, rows = self.rows_of("Settings that change who can reach what", 10)
        for setting in ("OIDC only", "URL base", "Built-in HTTPS", "Demo", "Outbound proxy", "ALLOW_PRIVATE",
                        "Connected sources", "FORWARDED_ALLOW_IPS", "Session lengths"):
            self.assertIn(setting.lower(), body.lower(), f"the section says what {setting} does with the others")
        for said in ("settings file and a default disagree", "missing or unreadable"):
            self.assertIn(said, body, "which wins, and what a setting that can't be read does")
        bad = [b for i, r in enumerate(rows, 1) for b in tests_unnamed(f"row {i} ({r.split('|')[1].strip()[:40]})", r)]
        self.maxDiff = None
        self.assertEqual(bad, [])

    def test_each_numbered_finding_names_tests_that_exist(self):
        """The numbered list of what writing the review found, under the settings section: a finding that names a test
        names its file, and the test is that file's; one still open names its issue instead."""
        body = review_section(read(REVIEW), "Settings that change who can reach what")
        items = re.findall(r"^\d+\. (.*?)(?=^\d+\. |^\s*$|\Z)", body, re.M | re.S)
        self.assertGreaterEqual(len(items), 6, "the findings are listed")
        bad = []
        for i, item in enumerate(items, 1):
            if "`test_" in item or "tests/" in item:
                bad += tests_unnamed(f"finding {i}", item)
            elif not re.search(r"\bopen\b.*#\d+|#\d+.*\bopen\b", item, re.S):
                bad.append(f"finding {i}: names no test, nor an open issue")
        self.maxDiff = None
        self.assertEqual(bad, [])

    # (#1471) the features added since 0.2.0, each a section of its own under "Features since Phase 1": by the issues
    # its heading names
    FEATURES = {"follow-ups": ("#1138",), "records requests": ("#1133",), "family history": ("#1134",),
                "key documents": ("#1135",), "plan years and bills": ("#1127", "#1128"), "insurance cards": ("#1137", "#1168"),
                "notifications": ("#1130",), "text recognition": ("#1129",), "emergency card": ("#1126", "#1162"),
                "spots": ("#1139",), "photos": ("#161",), "diagnostic report": ("#1118",),
                "refill running low": ("#1667",)}

    def test_each_feature_since_0_2_0_has_a_section_naming_its_tests(self):   # #1471
        text = read(REVIEW)
        self.assertFalse("no section of their own yet" in text, "the header says they have one now")
        body = review_section(text, "Features since Phase 1")
        self.assertIsNotNone(body)
        parts = {m.group(1): m.group(2) for m in re.finditer(r"^### ([^\n]+)\n(.*?)(?=^### |\Z)", body, re.M | re.S)}
        bad = []
        for what, issues in self.FEATURES.items():
            heading = next((h for h in parts if what in h.lower() and all(re.search(re.escape(n) + r"\b", h) for n in issues)), None)
            if heading is None:
                bad.append(f"no section for {what} ({', '.join(issues)})")
                continue
            bad += tests_unnamed(heading, parts[heading])
        self.maxDiff = None
        self.assertEqual(bad, [])


class ReleaseInstallCommands(unittest.TestCase):
    def test_no_command_names_a_file_the_install_steps_dont_leave(self):
        """The README saves compose.release.yaml as compose.yaml, so `-f compose.release.yaml` finds nothing."""
        self.assertNotIn("-f compose.release.yaml", read("README.md"))


class Recovering(unittest.TestCase):
    def test_the_first_page_links_the_steps(self):
        self.assertIn("https://github.com/sanguity/sanguity#recovering-on-a-new-machine", read("www/setup.html"))
        self.assertIn("\n#### Recovering on a new machine\n", read("README.md"))


class Links(unittest.TestCase):
    def test_a_link_within_the_docs_goes_somewhere(self):
        """Each .md's links to a file here, and to a heading of one, as GitHub names headings."""
        def anchors(p):
            text, seen = re.sub(r"(?ms)^\s*```.*?^\s*```", "", read(p)), {}
            for h in re.findall(r"(?m)^#+ (.*)", text):
                s = re.sub(r"[^\w\s-]", "", re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", h).strip().lower()).replace(" ", "-")
                seen[s] = seen.get(s, -1) + 1
                yield f"{s}-{seen[s]}" if seen[s] else s
            yield from re.findall(r'(?:id|name)="([^"]+)"', text)
        files = [p for p in DOCS if p.endswith(".md")]
        known, bad = {}, []
        for p in files:
            for u in re.findall(r"\]\(([^)\s]+)\)", re.sub(r"`[^`\n]*`", "", read(p))):
                path, _, a = u.partition("#")
                if re.match(r"[a-z]+:", u):
                    continue
                to = (path.lstrip("/") if path.startswith("/") else os.path.normpath(os.path.join(os.path.dirname(p), path))) if path else p
                if not os.path.exists(os.path.join(ROOT, to)):
                    bad.append(f"{p}: {u}")
                elif a and to.endswith(".md") and a not in known.setdefault(to, set(anchors(to))):
                    bad.append(f"{p}: {u}")
        self.assertEqual(bad, [])


    def test_the_apps_links_to_the_readme_go_to_a_heading_there(self):
        """A README part moved to docs/ keeps its heading and says where it went: installs already out there link to it."""
        text = re.sub(r"(?ms)^\s*```.*?^\s*```", "", read("README.md"))
        there = {re.sub(r"[^\w\s-]", "", h.strip().lower()).replace(" ", "-") for h in re.findall(r"(?m)^#+ (.*)", text)} | {"readme"}
        linked = {a for p in [*glob.glob("www/**/*", root_dir=ROOT, recursive=True), "docker/setup.py", "deploy/store.yaml"]
                  if p.endswith((".html", ".js", ".py", ".yaml")) for a in re.findall(r"github\.com/sanguity/sanguity#([\w-]+)", read(p))}
        self.assertIn("connecting-a-phone-watch-and-scale-data", linked)
        for heading, page in (("### The server's settings", "docs/server-settings.md"), ("### Public demo mode", "docs/demo-mode.md")):
            self.assertIn(f"]({page})", read("README.md").split(heading + "\n", 1)[1].split("\n### ", 1)[0])
        self.assertEqual(linked - there, set())


class HelpsPromises(unittest.TestCase):
    """What Help's "Is my data safe?" says is what the server does: people decide by it what to keep here."""
    def safe(self):
        return " ".join(re.sub(r"<[^>]+>", " ", re.search(r'<section class="card" id="safe".*?</section>', read("www/help.html"), re.S).group(0)).split())

    def test_an_admin_looks_after_the_accounts_and_could_give_themselves_access(self):
        text = self.safe()
        self.assertNotIn("even an admin can't", text)
        for w in ("one could give themselves access", "resetting someone's password", "themselves included"):
            self.assertIn(w, text)
        self.assertIn("could give themselves access", " ".join(read("README.md").split()))

    def test_backups_may_go_off_the_server(self):
        text, readme = self.safe(), " ".join(read("README.md").split())
        self.assertNotIn("Your records stay on the server that runs Sanguity.", text)
        for w in ("encrypted copies of its backups to storage they choose", "can't read what's in them", "name medications only if"):
            self.assertIn(w, text)
        self.assertNotIn("Sanguity makes no outside requests and", readme)


if __name__ == "__main__":
    unittest.main()

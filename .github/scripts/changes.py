"""Which of check.yml's jobs a pull request's changes can affect.

  python3 -I .github/scripts/changes.py [--all] < changed-paths    # one path per line, relative to the repo

Prints key=value lines for $GITHUB_OUTPUT:

  app        the tests and the browser check (the tests and browser jobs): anything but documentation, or only the
             install templates
  image      the image jobs (docker, release-image, upgrade, updater): what goes into the image or the compose files, so
             not documentation, the templates, tests or tools (but tools/slim.py and tools/join.py, which the image's build runs)
  templates  the templates job: the install templates and what deploy/check.py checks them against (TEMPLATE_INPUTS:
             the compose files, docker/, server/*.py, CHANGELOG.md, and the docs that name commands to run), and the
             templates job's own tests, which no other job runs (#1757)

  rust       the Rust jobs (rust, rust-targets): crates/, its Python tools (RUST), the server code they import and
             compare the Rust with, or CI itself. crates/ alone, or with the tables' tool, their tests and the
             comparison (RUST_ONLY), runs no other job: nothing of it is in the app or its image
  full       the whole check: every part of the browser check and the performance budgets, not only the quick
             smoke part (--full: the nightly, a run on demand, a release, the full-ci label; or a change to the browser
             check or to CI itself)
  parts      the browser job's matrix, as JSON: every part of tests/browser_check.py when full (its quick smoke part
             too, so a change that breaks smoke shows on its own pull request), else only the QUICK ones (smoke)

--all (a push to main, dev or rust, a release, a change to CI itself) says true to every job. A path that matches no rule counts
as code, so anything new is tested until a rule says otherwise.
"""
import ast, fnmatch, functools, json, os, sys

DOCS = ["README.md", "CHANGELOG.md", "CONTRIBUTING.md", "SECURITY.md", "CODE_OF_CONDUCT.md", "LICENSE", "LICENSE.*",
        "docs/*", "changelog.d/*", ".github/ISSUE_TEMPLATE/*", ".github/pull_request_template.md", ".github/FUNDING.yml"]
CI = [".github/workflows/*", ".github/scripts/*", ".github/codeql/*"]   # CI itself: everything runs
TEMPLATES = ["deploy/*"]
CRATES = ["crates/*"]   # the Rust: in no published image (.dockerignore) until the app is rewritten in it
# the crates' Python tools and tests that only the rust job needs to run: they import the server, and nothing in the
# app imports them (tools/run_tests.py runs the app's tests too, so it is not one)
RUST_ONLY = ["tools/pycompat_data.py", "tools/pycompat_tables/*", "tools/parity.py", "tests/test_pycompat_data.py",
             "tests/test_table_*.py", "tests/test_rust_parity.py", "tests/test_rust_import.py", "tools/store_schema.py",
             "tests/test_store_schema.py", "tests/test_rust_store.py"]
# what the Rust jobs check: the crates, the Python tools beside them (one runs their tests), what those tools import and
# compare the Rust with (the server, the watch receiver, the recorder, what they need installed), and settings cargo, rustfmt and
# clippy also read from the folders above crates/. A new one goes in check.yml's changes step too
RUST = CRATES + RUST_ONLY + ["tools/run_tests.py", "tools/recorder/*", "server/*", "watch/receiver.py",
                             "demo/generate.py", "tests/fixtures/old-installs/*",   # what test_rust_store.py starts from
                             "tests/odd_records.py",   # what the table kinds_wrong is written from; the app's tests use it too
                             "tests/fixtures/recorded/*",   # what the record rules' tests compare with
                             "requirements*.txt", ".cargo/*", "rustfmt.toml", ".rustfmt.toml", "clippy.toml", ".clippy.toml"]
# what deploy/check.py reads besides the templates (#1195): the compose files and docker/, the settings and the files
# the server opens (server/*.py), the version (CHANGELOG.md's newest), and the commands the docs tell you to run; and
# the templates job's own tests, which no other job runs (#1757)
TEMPLATE_INPUTS = ["compose.yaml", "compose.release.yaml", "docker/*", ".env.example", "nginx.conf", "server/*.py",
                   "CHANGELOG.md", "README.md", "CONTRIBUTING.md", "SECURITY.md", "docs/*",
                   "tests/test_deploy_check.py", "tests/test_deploy_stores.py"]
NOT_IN_IMAGE = ["tests/*", "tools/*", "deploy/*", ".github/dependabot.yml", ".gitignore", ".gitattributes"]
FULL = ["tests/browser_check.py"]   # the browser check itself: all of it, so a check broken by the change shows now
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


@functools.cache   # (parsing all of it takes seconds, and tests/test_ci_changes.py asks often)
def browser_parts():
    """(every part, the quick ones) of tests/browser_check.py, read from its source (it imports Playwright)."""
    with open(os.path.join(ROOT, "tests", "browser_check.py"), encoding="utf-8") as f:
        tree = ast.parse(f.read())
    found = {n.targets[0].id: ast.literal_eval(n.value) for n in tree.body
             if isinstance(n, ast.Assign) and getattr(n.targets[0], "id", None) in ("PARTS", "QUICK")}
    return found["PARTS"], found["QUICK"]


IMAGE_TESTS = ["tests/docker_smoke.py", "tests/url_base_smoke.py", "tests/offsite_recover_smoke.py",   # what the image jobs run against the image
               "tests/test_ocr.py", "tests/test_scan_labs.py", "tests/fixtures/ocr/*",   # (#1178: its RealTesseract, in the image)
               "tests/updater_path.py"]   # (#1598) the updater job's driver
IMAGE_TOOLS = ["tools/slim.py", "tools/join.py"]   # (#1321) run in the image's build: the published pages' scripts and stylesheets, comments blanked


def matches(path, patterns):
    return any(fnmatch.fnmatch(path, p) for p in patterns)


def classify(paths, everything=False):
    paths = [p.strip() for p in paths if p.strip()]
    if everything or not paths or any(matches(p, CI) for p in paths):
        return {"app": True, "image": True, "templates": True}
    code = [p for p in paths if not matches(p, DOCS + CRATES + RUST_ONLY)]
    return {
        "app": any(not matches(p, TEMPLATES) for p in code),
        "image": any(not matches(p, NOT_IN_IMAGE) or matches(p, IMAGE_TESTS + IMAGE_TOOLS) for p in code),
        "templates": any(matches(p, TEMPLATES + TEMPLATE_INPUTS) for p in paths),   # documentation among them
    }


def plan(paths, everything=False, full=False):
    """classify()'s jobs, plus whether the Rust jobs and the whole check run, and the browser job's parts."""
    paths = [p.strip() for p in paths if p.strip()]
    out = classify(paths, everything)
    out["rust"] = everything or not paths or any(matches(p.lstrip('"'), RUST + CI) for p in paths)   # (git quotes odd names)
    out["full"] = full or any(matches(p, FULL + CI) for p in paths)
    every, quick = browser_parts()
    out["parts"] = list(every) if out["full"] else list(quick)
    return out


if __name__ == "__main__":
    args = sys.argv[1:]
    out = plan(sys.stdin.read().splitlines(), "--all" in args, "--full" in args)
    for k, v in out.items():
        print(f"{k}={json.dumps(v, separators=(',', ':')) if isinstance(v, list) else 'true' if v else 'false'}")

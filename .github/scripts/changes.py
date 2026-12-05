"""Which of check.yml's jobs a pull request's changes can affect.

  python3 -I .github/scripts/changes.py [--all] < changed-paths    # one path per line, relative to the repo

Prints key=value lines for $GITHUB_OUTPUT:

  app        the tests and the browser check (the tests and browser jobs): anything but documentation, or only the
             install templates
  image      the image jobs (docker, release-image, upgrade): what goes into the image or the compose files, so
             not documentation, the templates, tests or tools
  templates  the templates job: the install templates and what deploy/check.py checks them against (TEMPLATE_INPUTS:
             the compose files, docker/, server/*.py, CHANGELOG.md, and the docs that name commands to run)

--all (a push to main, a release, a change to CI itself) says true to everything. A path that matches no rule
counts as code, so anything new is tested until a rule says otherwise.
"""
import fnmatch, sys

DOCS = ["README.md", "CHANGELOG.md", "CONTRIBUTING.md", "SECURITY.md", "CODE_OF_CONDUCT.md", "LICENSE", "LICENSE.*",
        "docs/*", ".github/ISSUE_TEMPLATE/*", ".github/pull_request_template.md", ".github/FUNDING.yml"]
CI = [".github/workflows/*", ".github/scripts/*", ".github/codeql/*"]   # CI itself: everything runs
TEMPLATES = ["deploy/*"]
# what deploy/check.py reads besides the templates (#1195): the compose files and docker/, the settings and the files
# the server opens (server/*.py), the version (CHANGELOG.md's newest), and the commands the docs tell you to run
TEMPLATE_INPUTS = ["compose.yaml", "compose.release.yaml", "docker/*", ".env.example", "nginx.conf", "server/*.py",
                   "CHANGELOG.md", "README.md", "CONTRIBUTING.md", "SECURITY.md", "docs/*"]
NOT_IN_IMAGE = ["tests/*", "tools/*", "deploy/*", ".github/dependabot.yml", ".gitignore", ".gitattributes"]
IMAGE_TESTS = ["tests/docker_smoke.py", "tests/url_base_smoke.py",   # what the image jobs run against the image
               "tests/test_ocr.py", "tests/fixtures/ocr/*"]   # (#1178: its RealTesseract, in the image)


def matches(path, patterns):
    return any(fnmatch.fnmatch(path, p) for p in patterns)


def classify(paths, everything=False):
    paths = [p.strip() for p in paths if p.strip()]
    if everything or not paths or any(matches(p, CI) for p in paths):
        return {"app": True, "image": True, "templates": True}
    code = [p for p in paths if not matches(p, DOCS)]
    return {
        "app": any(not matches(p, TEMPLATES) for p in code),
        "image": any(not matches(p, NOT_IN_IMAGE) or matches(p, IMAGE_TESTS) for p in code),
        "templates": any(matches(p, TEMPLATES + TEMPLATE_INPUTS) for p in paths),   # documentation among them
    }


if __name__ == "__main__":
    out = classify(sys.stdin.read().splitlines(), "--all" in sys.argv[1:])
    for k, v in out.items():
        print(f"{k}={'true' if v else 'false'}")

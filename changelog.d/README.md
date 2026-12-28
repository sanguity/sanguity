# Changelog fragments

Every pull request adds its changelog entry here as a file of its own, never as a line in CHANGELOG.md, so no two pull requests conflict there.
Name it `<n>.<section>.md`: `<n>` the issue's (or pull request's) number, `<section>` one of `added`, `changed`, `removed`, `fixed`, `security`, `upgrade`; a second entry of the same section for the same number is `<n>-2.<section>.md`.
Its text is exactly what goes under that heading: list items wrapped as CHANGELOG.md's are (`- Sources → …: … (#1234)`), no heading, no blank line between two items; an `upgrade` fragment is the Upgrade notes' text.
To change an entry after its pull request merged, edit its file; `python3 .github/scripts/changelog.py check` checks them all, and `… unreleased` shows the next release's section they make.
A release folds them into CHANGELOG.md and deletes them: `python3 .github/scripts/changelog.py fold X.Y.Z` (CONTRIBUTING.md, "Making a release").

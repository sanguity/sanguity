#!/usr/bin/env python3
"""Make sanguity-sample-imports.zip, the pack of sample imports for testers attached to a release: the importers' own
fictional fixtures (tests/fixtures/importers/<importer>/<case>/), one zip per case, with a README saying what each is,
what lands and which notes the review is expected to show.

    python3 -I tools/make_samples.py [OUT_DIR]      # default dist/ (not committed: .gitignore)

The pack holds sanguity-sample-imports/README.md (tools/sample-imports-README.md, as it is) and one <NN-name>.zip
per case in CASES, in that order: the case folder's files, by their paths inside it, without __pycache__. Each zip
is one upload, so a tester drops it on Sources -> Upload files as it is. A case's <case>.expected.json and the
files beside the case folders (pdf-labs' generate.py, scanned.pdf, unrecognised.pdf) are not samples and stay out.

It refuses to build (exit 1, saying which) when a case folder exists that CASES doesn't name, CASES names one that's
gone, or the README's table doesn't name a zip: a new fixture is added to CASES and to the README's table (what it
is, what lands, the review's notes, from importing it), never left out silently. The README's counts and notes were
checked by importing each zip on the version it names; re-check them, and change the version, when a release
changes what an importer reads.

The same fixtures give the same bytes: entries sorted, one fixed timestamp and mode. Standard library only.
"""
import io, os, sys, zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FIXTURES = os.path.join(ROOT, "tests", "fixtures", "importers")
README = os.path.join(ROOT, "tools", "sample-imports-README.md")
OUT = os.path.join(ROOT, "dist")
NAME = "sanguity-sample-imports"
STAMP = (2026, 11, 30, 0, 0, 0)   # every entry's time, so a rebuild is byte-identical

# (importer, case folder, zip name): the pack's order, which the README's table follows
CASES = [
    ("epic-mychart", "willowbrook-export", "01-epic-mychart-export"),
    ("apple-health", "health-records", "02-apple-health-with-health-records"),
    ("apple-health", "ecg", "03-apple-health-ecg"),
    ("ccda", "maple-grove-ccd", "04-ccda-health-summary"),
    ("ccda", "riverbend-visit", "05-ccda-er-visit"),
    ("ccda", "harbor-view-ccd", "06-ccda-short-summary"),
    ("carespace", "full", "07-carespace-oncoemr-export"),
    ("carespace", "unnamed", "08-carespace-export-no-clinic-name"),
    ("fhir", "bundle", "09-fhir-patient-everything"),
    ("fhir", "portal-everything", "10-fhir-portal-download"),
    ("fhir", "ndjson", "11-fhir-ndjson"),
    ("fhir", "apple-health", "12-fhir-apple-health-records"),
    ("fhir", "two-units", "13-fhir-one-test-two-units"),
    ("fhir", "blue-button", "14-fhir-blue-button-claims"),
    ("bcbs", "member-export", "15-bcbs-claims"),
    ("uhc", "member-export", "16-uhc-claims"),
    ("claims-csv", "eob", "17-claims-spreadsheet"),
    ("payments-csv", "budget-app", "18-payments-spreadsheet"),
    ("csv", "us_comma", "19-lab-spreadsheet-us"),
    ("csv", "european_semicolon", "20-lab-spreadsheet-european"),
    ("csv", "tab_iso", "21-lab-spreadsheet-tab-separated"),
    ("csv", "excel_utf16", "22-lab-spreadsheet-excel-utf16"),
    ("csv", "ambiguous_dates", "23-lab-spreadsheet-ambiguous-dates"),
    ("pdf-labs", "quest", "24-quest-lab-report-pdf"),
    ("pdf-labs", "labcorp", "25-labcorp-lab-report-pdf"),
    ("sanguity", "export", "26-sanguity-export"),
    ("sanguity", "folder", "27-sanguity-data-folder"),
    ("payments-firefly", "v6-2", "28-firefly-iii-export"),
    ("payments-firefly", "v6-1", "29-firefly-iii-export-6-1"),
    ("payments-ofx", "sgml-102", "30-ofx-bank-and-card-statement"),
    ("payments-ofx", "xml-211", "31-ofx-2-xml-statement"),
    ("payments-ofx", "qfx", "32-qfx-card-statement"),
    ("payments-ofx", "no-fitid", "33-ofx-without-transaction-ids"),
    ("payments-qif", "quicken-categories", "34-qif-quicken-export-with-categories"),
    ("payments-qif", "bank-no-categories", "35-qif-bank-download"),
    ("payments-qif", "card-dates-either-way", "36-qif-card-dates-either-way"),
    ("payments-qif", "european-decimal-comma", "37-qif-decimal-commas"),
    ("payments-csv", "bank-download", "38-payments-bank-download"),
    ("payments-csv", "actual-budget", "39-actual-budget-export"),
    ("payments-csv", "actual-budget-account", "40-actual-budget-account-export"),
]


def case_folders(fixtures=FIXTURES):
    """{(importer, case)} for every case folder, as tests/test_importers.py finds them (not _ or . folders)."""
    return {(n, c) for n in sorted(os.listdir(fixtures)) if os.path.isdir(os.path.join(fixtures, n))
            for c in os.listdir(os.path.join(fixtures, n))
            if os.path.isdir(os.path.join(fixtures, n, c)) and not c.startswith(("_", "."))}


def problems(cases=CASES, fixtures=FIXTURES, readme=None):
    """Why the pack can't be built: case folders CASES leaves out, cases that are gone, zips the README doesn't name."""
    if readme is None:
        with open(README, encoding="utf-8") as f:
            readme = f.read()
    listed = [(imp, case) for imp, case, _ in cases]
    have = case_folders(fixtures)
    out = [f"{imp}/{case}: a case folder that CASES doesn't name (add it, and a row in the README's table)"
           for imp, case in sorted(have - set(listed))]
    out += [f"{imp}/{case}: in CASES but there's no such case folder" for imp, case in listed if (imp, case) not in have]
    out += [f"{imp}/{case}: listed twice" for i, (imp, case) in enumerate(listed) if (imp, case) in listed[:i]]
    names = [name for _, _, name in cases]
    out += [f"{name}: two cases have this zip name" for i, name in enumerate(names) if name in names[:i]]
    out += [f"{name}: the README's table has no row for it" for name in names if f"| {name} |" not in readme]
    return out


def case_files(folder):
    """[(path inside the case folder, absolute path)] of its regular files, sorted, without __pycache__."""
    out = []
    for d, dirs, names in os.walk(folder):
        dirs[:] = sorted(x for x in dirs if x != "__pycache__")
        for n in names:
            p = os.path.join(d, n)
            if os.path.isfile(p) and not os.path.islink(p):
                out.append((os.path.relpath(p, folder).replace(os.sep, "/"), p))
    return sorted(out)


def _zip(entries):
    """A zip of [(name, bytes)], the same bytes every time."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, data in sorted(entries):
            info = zipfile.ZipInfo(name, STAMP)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.create_system = 3
            info.external_attr = 0o100644 << 16
            z.writestr(info, data, compresslevel=9)
    return buf.getvalue()


def pack(cases=CASES, fixtures=FIXTURES):
    """The pack's bytes."""
    entries = []
    for imp, case, name in cases:
        inner = []
        for rel, p in case_files(os.path.join(fixtures, imp, case)):
            with open(p, "rb") as f:
                inner.append((rel, f.read()))
        entries.append((f"{NAME}/{name}.zip", _zip(inner)))
    with open(README, "rb") as f:
        entries.append((f"{NAME}/README.md", f.read()))
    return _zip(entries)


def main(out_dir=OUT):
    bad = problems()
    if bad:
        print("make_samples.py: not building the pack:", *bad, sep="\n  ", file=sys.stderr)
        return 1
    os.makedirs(out_dir, exist_ok=True)
    dst = os.path.join(out_dir, NAME + ".zip")
    with open(dst + ".tmp", "wb") as f:
        f.write(pack())
    os.replace(dst + ".tmp", dst)
    print(f"wrote {dst}: {len(CASES)} samples, {os.path.getsize(dst):,} bytes")
    return 0


if __name__ == "__main__":
    if len(sys.argv) > 2 or sys.argv[1:2] in (["-h"], ["--help"]):
        sys.exit(__doc__)
    sys.exit(main(*sys.argv[1:]))

"""The tax report of each tax year with a payment (GET /api/profiles/{pid}/costs/tax-report, routes_costs): what its
preview says and the zip; nothing where there is no payment."""
import json

import canon

NAME = "tax"


def record(run):
    from server import records, settings, taxreport
    db, pid, uid = run.db, run.pid, run.uid
    start = settings.effective(db, pid, uid)["costs.taxStart"][0]
    years = taxreport.years(json.loads(records.served(db, pid) or b"{}"), start)
    if not years:
        return None
    out = []
    for year in years:
        p = taxreport.plan(db, pid, year, start)
        data = b"".join(taxreport.stream(p, settings.local_now(db, uid)))
        out.append({"preview": taxreport.preview(p), "filename": taxreport.filename(p),
                    "zip": canon.zipped(data, as_given=lambda name: name not in ("summary.pdf", "payments.csv"))})
    return {"years": out}

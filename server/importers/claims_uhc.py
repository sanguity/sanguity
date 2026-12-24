"""UnitedHealthcare claims: the claims.json a UHC member-site export writes (build.py's "claims" format "uhc").

claims.json holds `list` (one entry per claim: claimKey, claimId, claimType, serviceDate, providerName, claimStatus,
and the `balance` amounts) and `details` (per claimKey, the service lines with their procedure codes, charges and
denials; the part toward the deductible where the file gives one, in `balance` or each line's adjudication:
_claims.deductible, #1163). Medical claims become `claim` events and pharmacy fills (claimType "RX") `rx` events, each with a Costs
row: billed, plan paid, your share, status and the care category, as build.py computes them.

Source keys: "uhc:<claimId>" ("|<service date>" added when one claim number appears on two dates), else
"uhc:key:<claimKey>", else "uhc:h:" + a hash of the date, type, provider, drug or prescription number and amounts.
How claims link to visits: see `_claims`.
"""
import posixpath

from .common import says_a_date, says_impossible_dates
from ._claims import Claims, deductible, hkey, head, iso, json_candidates, load_all, money, claim_keys, nice_drug, unread

NAME = "uhc"
LABEL = "UnitedHealthcare claims (claims.json)"
INSURER = "UnitedHealthcare"


def _find(files):
    """(file, its head) for each of the upload's UHC exports, claims.json first."""
    for rel in json_candidates(files):
        h = head(files[rel])
        if h.lstrip().startswith("{") and '"claimKey"' in h and ('"healthCareClaimDetails"' in h or '"healthPlanPays"' in h
                                                                   or '"patientResponsibility"' in h):
            yield rel, h


def reads(files):
    """(importers.unread) Every UHC export of the upload."""
    return {rel for rel, _ in _find(files)}


def detect(files):
    rel, h = next(_find(files), (None, ""))
    if not rel:
        return 0.0
    score = 0.85
    if '"healthCareClaimDetails"' in h and '"healthPlanPays"' in h:
        score = 0.95
    return score if posixpath.basename(rel).lower() == "claims.json" else score - 0.05


def _details(raw):
    out = {}
    for k, v in (raw.get("details") or {}).items():
        first = list(v.values())[0] if isinstance(v, dict) and v else {}
        out[k] = (first or {}).get("healthCareClaimDetails") or {} if isinstance(first, dict) else {}
    return out


@says_impossible_dates
def parse(files, insurer=None):
    """Claims from an upload's UHC claims.json, or several of them, a claim in more than one counted once as the insurer's latest
    word has it (_claims.Claims.settled). `insurer` names the plan on the Costs tab (default "UnitedHealthcare")."""
    insurer = insurer or INSURER
    rels = [rel for rel, _ in _find(files)]
    if not rels:
        raise ValueError("This upload has no UnitedHealthcare claims.json: no JSON file with a list of claims was found.")
    read, notes = load_all(files, rels, lambda raw: isinstance(raw, dict) and isinstance(raw.get("list"), list),
                           "isn't a UnitedHealthcare claims export: it has no \"list\" of claims.")
    out, no_date, came = Claims(NAME), 0, []
    for rel, raw in read:
        det = _details(raw)
        for c in raw["list"]:
            if isinstance(c, dict):
                b = c.get("balance") or {}
                row = {"t": (c.get("serviceDate") or "")[:10], "status": c.get("claimStatus") or "", "billed": money(b.get("totalBilledAmount")),
                       "paid": money(b.get("healthPlanPays")), "owe": money(b.get("patientResponsibility"))}
                cid = c.get("claimId") or c.get("claimKey") or hkey(NAME, *row.values(), c.get("providerName"), c.get("medicationName"), c.get("prescriptionNumber"))
                came.append((rel, cid, row, (c, det.get(c.get("claimKey")) or {})))
    claims = out.latest(came)
    claim_key = claim_keys(NAME, [(c.get("claimId"), (c.get("serviceDate") or "")[:10]) for c, _ in claims])
    for c, d in claims:
        b = c.get("balance") or {}
        billed, paid, owe = money(b.get("totalBilledAmount")), money(b.get("healthPlanPays")), money(b.get("patientResponsibility"))
        status, date = c.get("claimStatus") or "", c.get("serviceDate")
        if not iso(date):   # none, or not on the calendar (#1360: said once, by the parse's own warning)
            no_date += not says_a_date(date)
            continue
        cid = claim_key(c.get("claimId"), date[:10])
        out.unread += unread(b.get("totalBilledAmount"), b.get("healthPlanPays"), b.get("patientResponsibility"))
        key = out.key(cid, c.get("claimKey") and f"{NAME}:key:{c['claimKey']}",
                      hkey(NAME, date[:10], c.get("claimType"), c.get("providerName"), c.get("medicationName"),
                           c.get("prescriptionNumber"), billed, paid, owe))
        if not key:
            continue
        line_ded = [deductible(ln.get("serviceAdjudication")) for ln in d.get("serviceLines") or [] if isinstance(ln, dict)]
        ded = deductible(b)
        if ded is None and any(x is not None for x in line_ded):
            ded = round(sum(x or 0.0 for x in line_ded), 2)
        if out.dead({"status": status, "t": date, "billed": billed, "owe": owe}):   # after its key, which its amounts may be part of
            out.voided += 1
            billed, paid, owe, ded = 0.0, 0.0, 0.0, None if ded is None else 0.0
        if c.get("claimType") == "RX":
            drug = nice_drug(c.get("medicationName"))
            i = out.add(iso(date), "rx", drug, f"Pharmacy fill · {c.get('providerName') or ''} · {insurer}".replace(" ·  ·", " ·"),
                        {"type": "claim", "insurer": insurer, "kind": "Pharmacy", "drug": c.get("medicationName"), "rxNumber": c.get("prescriptionNumber"),
                         "provider": c.get("providerName"), "billed": billed, "paid": paid, "owe": owe, "status": status,
                         **({"deductible": ded} if ded is not None else {})}, key)
            out.cost(i, date, insurer, billed, paid, owe, status, "pharmacy", "Pharmacy", c.get("providerName"), drug, ded=ded)
            continue
        lines = []
        for ln in d.get("serviceLines") or []:
            procs = [p for p in ln.get("procedures") or [] if p.get("code") not in (None, "MISC")]
            desc = (procs[0]["description"] if procs else (ln.get("providedServiceInfo") or {}).get("description")) or ""
            adj = ln.get("serviceAdjudication") or {}
            lines.append({"date": ln.get("lastServiceDate"), "desc": desc[:140], "code": procs[0]["code"] if procs else "",
                          "billed": money(adj.get("chargedAmount")), "denied": [x.get("description") or str(x) for x in ln.get("deniedClaimInfo") or []]})
        title = next((l["desc"] for l in lines if l["desc"] and len(l["desc"]) < 70), "") or (c.get("providerName") or "Medical claim").title()
        i = out.add(iso(date), "claim", title, f"{(c.get('providerName') or '').title()} · {insurer}" + (" · denied" if "DENIED" in status else ""),
                    {"type": "claim", "insurer": insurer, "kind": "Medical", "provider": c.get("providerName"), "claimId": c.get("claimId"),
                     "billed": billed, "paid": paid, "owe": owe, "status": status, "lines": lines,
                     "network": d.get("claimNetworkStatus"), "end": c.get("lastServiceDate"),
                     **({"deductible": ded} if ded is not None else {})}, key,
                    end=iso(c["lastServiceDate"]) if c.get("lastServiceDate") and c["lastServiceDate"] != date else None,
                    abn=1 if "DENIED" in status else None)
        out.cost(i, date, insurer, billed, paid, owe, status, "medical", out.category(title, lines, c.get("providerName"), date),
                 c.get("providerName"), title, ded=ded)
    if not out.events and not no_date:
        raise ValueError(f"{read[0][0]} has no claims in it.")
    out.warnings += notes
    return out.result(no_date)

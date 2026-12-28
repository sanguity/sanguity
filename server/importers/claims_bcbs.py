"""Blue Cross Blue Shield claims: the claims.json a BCBS member-site export writes (build.py's "claims" format "bcbs").

claims.json holds `details`: one object per claim with claimId, claimType ("Pharmacy" or a medical type),
serviceFromDate, renderingProvider, the billed, plan-paid (bcbsnePaidAmount) and member-payable amounts,
claimStatus, isClaimDenied and the service lines. Medical claims become `claim` events and pharmacy fills `rx`
events, each with a Costs row: billed, plan paid, your share, status ("DENIED" for a denied claim) and the care
category, as build.py computes them; the part toward the deductible where the claim or its lines give one
(deductibleAmount and the like: _claims.deductible, #1163).

Source keys: "bcbs:<claimId>" ("|<service date>" added when one claim number appears on two dates), else
"bcbs:id:<the claim's key in details>". How claims link to visits: see `_claims`.
"""
import posixpath

from .common import says_a_date, says_impossible_dates
from ._claims import Claims, deductible, hkey, head, iso, json_candidates, load_all, money, claim_keys, unread

NAME = "bcbs"
LABEL = "Blue Cross Blue Shield claims (claims.json)"
INSURER = "Blue Cross Blue Shield"

SIGNATURES = ('"memberPayableAmount"', '"billedChargeAmount"', '"serviceFromDate"')


def _find(files):
    """(file, its head) for each of the upload's BCBS exports, claims.json first."""
    for rel in json_candidates(files):
        h = head(files[rel])
        if h.lstrip().startswith("{") and '"details"' in h and sum(s in h for s in SIGNATURES) >= 2:
            yield rel, h


def reads(files):
    """(importers.unread) Every BCBS export of the upload."""
    return {rel for rel, _ in _find(files)}


def detect(files):
    rel, h = next(_find(files), (None, ""))
    if not rel:
        return 0.0
    score = 0.95 if '"bcbsnePaidAmount"' in h or all(s in h for s in SIGNATURES) else 0.85
    return score if posixpath.basename(rel).lower() == "claims.json" else score - 0.05


@says_impossible_dates
def parse(files, insurer=None):
    """Claims from an upload's BCBS claims.json, or several of them, a claim in more than one counted once as the insurer's latest
    word has it (_claims.Claims.settled). `insurer` names the plan on the Costs tab (default "Blue Cross Blue Shield")."""
    insurer = insurer or INSURER
    rels = [rel for rel, _ in _find(files)]
    if not rels:
        raise ValueError("This upload has no Blue Cross Blue Shield claims.json: no JSON file of claim details was found.")
    read, notes = load_all(files, rels, lambda raw: isinstance(raw, dict) and isinstance(raw.get("details"), dict),
                           "isn't a Blue Cross Blue Shield claims export: it has no \"details\" of claims.")
    out, no_date = Claims(NAME), 0
    came = [(rel, c.get("claimId") or dk,
             {"t": (c.get("serviceFromDate") or "")[:10], "status": c.get("claimStatus") or "", "billed": money(c.get("billedChargeAmount")),
              "paid": money(c.get("bcbsnePaidAmount")), "owe": money(c.get("memberPayableAmount")), "denied": bool(c.get("isClaimDenied"))}, (dk, c))
            for rel, raw in read for dk, c in raw["details"].items() if isinstance(c, dict)]
    claims = out.latest(came)
    claim_key = claim_keys(NAME, [(c.get("claimId"), (c.get("serviceFromDate") or "")[:10]) for _, c in claims])
    for dk, c in claims:
        date = (c.get("serviceFromDate") or "")[:10]
        if not iso(date):   # none, or not on the calendar (#1360: said once, by the parse's own warning)
            no_date += not says_a_date(date)
            continue
        billed, paid, owe = money(c.get("billedChargeAmount")), money(c.get("bcbsnePaidAmount")), money(c.get("memberPayableAmount"))
        status = c.get("claimStatus") or ""
        out.unread += unread(c.get("billedChargeAmount"), c.get("bcbsnePaidAmount"), c.get("memberPayableAmount"))
        prov = ((c.get("renderingProvider") or {}).get("fullName") or "").title()
        cid = claim_key(c.get("claimId"), date)
        key = out.key(cid, f"{NAME}:id:{dk}", hkey(NAME, date, c.get("claimType"), prov, c.get("drugName"), billed, paid, owe))
        if not key:
            continue
        line_ded = [deductible(ln) for ln in c.get("serviceLines") or [] if isinstance(ln, dict)]
        ded = deductible(c)   # the part toward the deductible, where the file gives one (#1163)
        if ded is None and any(x is not None for x in line_ded):
            ded = round(sum(x or 0.0 for x in line_ded), 2)
        if out.dead({"status": status, "t": date, "billed": billed, "owe": owe}):   # after its key, which its amounts may be part of
            out.voided += 1
            billed, paid, owe, ded = 0.0, 0.0, 0.0, None if ded is None else 0.0
        if c.get("claimType") == "Pharmacy":
            drug = (c.get("drugName") or "Prescription").title()
            i = out.add(iso(date), "rx", drug, f"Pharmacy fill · {insurer}",
                        {"type": "claim", "insurer": insurer, "kind": "Pharmacy", "drug": c.get("drugName"),
                         "billed": billed, "paid": paid, "owe": owe, "status": status, **({"deductible": ded} if ded is not None else {})}, key)
            out.cost(i, date, insurer, billed, paid, owe, status, "pharmacy", "Pharmacy", prov, drug, ded=ded)
            continue
        lines = [{"date": date, "desc": (l.get("serviceTitle") or l.get("serviceDescription") or "").capitalize(), "code": l.get("procedureCode") or "",
                  "billed": money(l.get("billedChargeAmount")), "denied": l.get("deniedReasons") or []} for l in c.get("serviceLines") or []]
        title = next((l["desc"] for l in lines if l["desc"]), "") or prov or "Medical claim"
        st = "DENIED" if c.get("isClaimDenied") else status
        i = out.add(iso(date), "claim", title, f"{prov} · {insurer}" + (" · denied" if c.get("isClaimDenied") else ""),
                    {"type": "claim", "insurer": insurer, "kind": "Medical", "provider": prov, "claimId": c.get("claimId"),
                     "billed": billed, "paid": paid, "owe": owe, "status": st, "lines": lines, **({"deductible": ded} if ded is not None else {})}, key,
                    abn=1 if c.get("isClaimDenied") else None)
        out.cost(i, date, insurer, billed, paid, owe, st, "medical", out.category(title, lines, prov, date), prov, title, ded=ded)
    if not out.events and not no_date:
        raise ValueError(f"{read[0][0]} has no claims in it.")
    out.warnings += notes
    return out.result(no_date)

"""fhir_claims: uploads of insurance claims (ExplanationOfBenefit, with the Coverage, organizations, people and stays
they name), then what 0.4.2's importers/fhir makes of each. "parse" rows are made-up uploads, "recorded" rows the
repository's recorded FHIR cases and fake-server claims, whole. Fixed rows first, seeded mixtures after."""
import glob
import json
import os
import random

from pycompat_tables._labs import ROOT, line, server
from pycompat_tables.fhir_ground import written
from pycompat_tables.fhir_labs import CASES, mutated, parsed

CRATE = "records"
UNICODE = "15.0.0"

PAYERS = ("robin-example.json", "sam-sample.json", "payer/casey-member.json")
ADJUDICATION = "http://hl7.org/fhir/us/carin-bb/CodeSystem/C4BBAdjudication"


def n(text):
    """A number as the file writes it"""
    return "\u00a7" + text


def concept(*codes, text=None):
    return {**({"coding": [{"system": "urn:c", "code": c} for c in codes]} if codes else {}),
            **({"text": text} if text is not None else {})}


def amt(code, value, currency=None):
    money = {"value": n(value) if isinstance(value, str) and value[:1] != "$" else value}
    if currency is not None:
        money["currency"] = currency
    return {"category": concept(code), "amount": money}


def item(desc="Office visit", submitted="100", benefit="70", copay="20", **more):
    said = [amt(c, v) for c, v in (("submitted", submitted), ("benefit", benefit), ("copay", copay)) if v is not None]
    return {"productOrService": {"text": desc}, "servicedDate": "2026-03-02", "adjudication": said, **more}


def eob(i="1", **more):
    made = {"resourceType": "ExplanationOfBenefit", "id": i, "status": "active", "use": "claim", "outcome": "complete",
            "type": concept("professional"), "insurer": {"display": "Made Up Plan"},
            "provider": {"display": "Made Up Clinic"}, "billablePeriod": {"start": "2026-03-02"}, "item": [item()]}
    made.update(more)
    return {k: v for k, v in made.items() if v != "gone"}


def number_of(value, uc=False):
    return {**({"type": concept("uc")} if uc else {}), "value": value}


def related(how, **named):
    return {"relationship": concept(how), **named}


def claim_of(value):
    return {"claim": {"identifier": {"value": value}}}


def bundle(*made):
    return [["b.json", written({"resourceType": "Bundle", "entry": [{"resource": r} for r in made]})]]


def coverage(i="c", **more):
    return {"resourceType": "Coverage", "id": i, "payor": [{"display": "MADE UP MUTUAL"}],
            "class": [{"type": concept("plan"), "value": "P-1", "name": "Made Up Gold"},
                      {"type": concept("group"), "value": "G-1"}, {"type": concept("rxbin"), "value": "610000"},
                      {"type": concept("rxpcn"), "value": n("12")}, {"type": concept("rxgroup"), "value": True}],
            "subscriberId": "M-1", "period": {"start": "2026-01-01T00:00:00Z", "end": "2026-12-31"},
            "relationship": concept("spouse", "Self"), **more}


def stay(i="s", start="2026-03-01", end="2026-03-04"):
    return {"resourceType": "Encounter", "id": i, "class": {"code": "IMP"}, "period": {"start": start, "end": end}}


def bill(i="1", codes=("0450", "0636"), **more):
    items = [{"revenue": concept(c), "productOrService": {"text": "Made Up Charge"}, "adjudication": [amt("submitted", "50")]}
             for c in codes]
    return eob(i, **{"type": concept("institutional"), "item": items, **more})


def fill(i="1", name="ATORVASTATIN CALCIUM TAB 20MG", **more):
    return eob(i, **{"type": concept("pharmacy"), "item": [item(desc=name)], **more})


def support(category, **value):
    return {"category": concept(category), **value}


def fixed():
    """One upload for each rule that a mixture may miss"""
    waiting = [amt("submitted", "50")]
    denied = [{"category": concept("denialreason"), "reason": {"text": "Made up reason"}}]
    out = [
        # a claim that doesn't count
        *(bundle(eob(status=s), eob("2")) for s in ("cancelled", "entered-in-error", "draft", ["cancelled", "active"], n("5"))),
        *(bundle(eob(use=u), eob("2")) for u in ("preauthorization", "predetermination", "Claim", "", n("0"), True, "gone")),
        bundle(eob(status="cancelled")),
        # what says a claim was denied, and what outweighs it
        bundle(eob(adjudication=denied, item=[item(benefit=None)])),
        bundle(eob(adjudication=denied)),
        bundle(eob(adjudication=denied, item=[item(benefit="0")])),
        bundle(eob(item=[item(benefit=None, adjudication=denied)])),
        bundle(eob(item=[item(adjudication=denied), item(benefit=None, copay=None, submitted=None)])),
        bundle(eob(item=[{"adjudication": [{"category": concept("denied")}]}])),
        bundle(eob(item=[{"adjudication": [{"category": concept("x"), "reason": concept("denied")}]}])),
        bundle(eob(item=[{"adjudication": [{"category": concept(text="Denied "), "reason": {"coding": [{"display": "No"}]}}]}])),
        bundle(eob(adjudication=denied, item=[], total=[amt("submitted", "80"), amt("memberliability", "80")])),
        # its state
        bundle(eob(outcome="queued", item=[{"adjudication": waiting}])),
        bundle(eob(outcome="Partial")),
        bundle(eob(item=[{"adjudication": waiting}])),
        bundle(eob(total=[amt("benefit", "-5")])),
        bundle(eob(total=[amt("benefit", "-0.001")])),
        bundle(eob(item=[item(benefit=None)], payment={"amount": {"value": n("-0.001")}})),
        # amounts: totals before lines, parts where there is no whole
        bundle(eob(total=[amt("submitted", "120"), amt("paidtoprovider", "60"), amt("paidtopatient", "5")], item=[item(benefit=None)])),
        bundle(eob(total=[amt("memberliability", "35"), amt("copay", "10")], item=[item(copay="5")])),
        bundle(eob(item=[item(copay="1", adjudication=[amt("copay", "0.1"), amt("deductible", "0.2"), amt("coinsurance", "0.3")])])),
        bundle(eob(item=[item(benefit=None)], payment={"amount": {"value": n("50")}})),
        bundle(eob(item=[item(benefit=None)], payment={"amount": {"value": n("1e13")}})),
        bundle(eob(item=[item(benefit=None)], payment={})),
        bundle(eob(item=[item(benefit=None)], payment="no")),
        bundle(eob(total=[amt("submitted", "1e308"), amt("memberliability", "2e12"), amt("benefit", "70")])),
        bundle(eob(total=[{"category": {}, "amount": {"value": n("1e13")}}, {"category": concept("a", "b"), "amount": {"value": n("1e13")}}])),
        bundle(eob(item=[item(submitted="$1,250.00", benefit="$(5.00)", copay="$abc")])),
        bundle(eob(item=[item(submitted="0.125", benefit="2.675", copay="1.005"), item(submitted="0.125", benefit="0.1", copay="0.2")])),
        bundle(eob(total=[{"category": {"coding": [{"code": "submitted"}, {"code": "Submitted"}], "text": " SUBMITTED "},
                           "amount": {"value": n("10")}}])),
        bundle(eob(total=[amt("deductible", "0")])),
        bundle(eob(total=[amt("submitted", "1", "eur"), amt("benefit", "1", " GBP "), amt("copay", "1", "euros")],
                   item=[item(adjudication=[amt("submitted", "2", "JPY"), amt("x", "1", "USD"), amt("y", "1", "\u017fek")])]),
               eob("2", total=[amt(c, "1", c) for c in ("CHF", "CAD", "AUD", "BRL", "DKK", "NOK")])),
        # its days
        bundle(eob(billablePeriod="gone", item=[{"servicedPeriod": {"start": "2026-03-05", "end": "2026-03-07"}}])),
        bundle(eob(billablePeriod="gone", item=[{}], created="2026-04-01T10:00:00Z")),
        bundle(eob(billablePeriod="gone", item=[]), eob("2")),
        bundle(eob(billablePeriod="gone", item=[])),
        bundle(eob(billablePeriod={"start": "2026"}), eob("2", billablePeriod={"start": "2026-03"})),
        bundle(eob(billablePeriod={"start": "2026-02-30", "end": "2026-02-31"}, item=[item(servicedDate="2026-13-01")],
                   created="2026-03-09"), eob("2", billablePeriod={"start": "2026-02-30"}, item=[])),
        bundle(eob(billablePeriod={"start": "2026-03-02", "end": "2026-03-01"})),
        bundle(eob(item=[item(servicedDate="2026-03-09"), item(servicedPeriod={"end": "2026-03-12"}, servicedDate=None)])),
        bundle({"resourceType": "ExplanationOfBenefit", "billablePeriod": {"start": "2026-02-30"}}, eob("2")),
        # replaced and replacing
        bundle(eob("old", identifier=[number_of("A")]), eob("new", identifier=[number_of("B")], related=[related("prior", **claim_of("A"))])),
        bundle(eob("old", identifier=[number_of("A")]), eob("new", identifier=[number_of("A")], related=[related("prior", **claim_of("A"))])),
        bundle(eob("old"), eob("new", related=[related("replaces", claim={"reference": "ExplanationOfBenefit/old"})])),
        bundle(eob("old", identifier=[number_of("A")]), eob("new", related=[related("prior", reference={"value": "A"})])),
        bundle(eob("old", identifier=[number_of("A")], related=[related("replacedby", **claim_of("B"))]),
               eob("new", identifier=[number_of("B")])),
        bundle(eob("old", identifier=[number_of("A")], related=[related("replacedby", **claim_of("Z"))])),
        bundle(eob("old", identifier=[number_of("A")], related=[related("replacedby", **claim_of("A"))])),
        bundle(eob("old", related=[related("replacedby", claim={"reference": "ExplanationOfBenefit/new"})]), eob("new")),
        bundle(eob("old", identifier=[number_of("A")]), eob("new", related=[related("associatedclaim", **claim_of("A"))])),
        bundle(eob("old"), eob("gone", status="cancelled", related=[related("prior", reference={"value": "id:old"})])),
        bundle(eob("old"), eob("new", related=[related("prior", reference={"value": "id:old"})], id="gone")),
        bundle(eob("gone"), eob("gone", item=[item("Other")], related=[related("prior", reference={"value": "id:None"})])),
        bundle(eob("1", identifier=[number_of("A"), number_of("B")]), eob("3", identifier=[number_of("C")], related=[related("prior", **claim_of("B"))]),
               eob("2", identifier=[number_of("D")], related=[related("prior", **claim_of("A"))])),
        bundle(eob("1", identifier=[number_of("A")], adjudication=denied, item=[item(benefit=None)]),
               eob("2", related=[related("prior", **claim_of("A"))])),
        bundle(fill("1", identifier=[number_of("A")]), fill("2", related=[related("prior", **claim_of("A"))])),
        # one known by no number at all, naming another
        bundle(eob("old", identifier=[number_of("A")]), eob("gone", related=[related("prior", **claim_of("A"))])),
        # which number a claim is known by
        bundle(eob(identifier=[number_of("first"), number_of("unique", True)])),
        bundle(eob(identifier=[{"value": ""}, number_of(n("7")), number_of("x")])),
        bundle(eob(identifier=[number_of(n("1.50"), True)])),
        bundle(eob("gone", identifier=[{"system": "urn:x"}])),
        # of one record given twice, the later
        bundle(eob(outcome="queued", item=[{"adjudication": waiting}], meta={"lastUpdated": "2026-03-03T00:00:00Z"}),
               eob(meta={"lastUpdated": "2026-03-09T00:00:00Z"})),
        bundle(eob(outcome="queued", item=[{"adjudication": waiting}], created="2026-03-03"), eob(created="2026-03-09")),
        bundle(eob(outcome="queued", item=[{"adjudication": waiting}], created="2026-03-03",
                   meta={"source": "urn:a", "lastUpdated": "2026-03-03T00:00:00Z"}),
               eob(created="2026-03-09", meta={"source": "urn:a", "lastUpdated": "2026-03-09T00:00:00Z"})),
        # what replaces a claim and doesn't itself count, or counts as something else
        *(bundle(eob("old", identifier=[number_of("A")]), eob("new", related=[related("prior", **claim_of("A"))], **more))
          for more in ({"status": "cancelled"}, {"use": "preauthorization"}, {"billablePeriod": "gone", "item": []},
                       {"adjudication": denied, "item": [item(benefit=None)]}, {"outcome": "queued", "item": [{"adjudication": waiting}]})),
        # of two replacing one claim, the first in the upload; of two names of a claim, the first
        bundle(eob("old", identifier=[number_of("A")]), eob("z", identifier=[number_of("Z")], related=[related("prior", **claim_of("A"))]),
               eob("b", identifier=[number_of("B")], related=[related("prior", **claim_of("A"))])),
        bundle(eob("old", identifier=[number_of("B"), number_of("A")]), eob("1", identifier=[number_of("x")], related=[related("prior", **claim_of("B"))]),
               eob("2", identifier=[number_of("y")], related=[related("prior", **claim_of("A"))])),
        bundle(eob(item=[item(submitted="$1,0", benefit="$abc", copay="5")]), eob("2", item=[{}])),
        # a claim queued, or a draft, that the plan has paid something on; an outcome that is an error
        bundle(eob(outcome="queued"), eob("2", status="draft"), eob("3", outcome="error", item=[{"adjudication": waiting}])),
        # a name of one capital among digits, and a fill's name in capitals that isn't a pharmacy's way of writing
        bundle(fill(name="ASPIRIN"), fill("2", name="Aspirin EC"), fill("3", name="81")),
        # a currency written as a word, a list of many parts for a line's words, and a fill's name of no letters
        bundle(eob(total=[amt("submitted", "1", "euros")])),
        bundle(bill(item=[{"revenue": concept("0450"), "productOrService": {"text": ["part"] * 150}}])),
        bundle(fill(name="81   5")),
        # of several stays, whichever a bill's day falls in: their first and last days, overlapping and one within another
        *(bundle(bill(billablePeriod={"start": f"2026-03-{day:02}"}), stay("a", "2026-03-10", "2026-03-20"),
                 stay("b", "2026-03-02", "2026-03-04"), stay("c", "2026-03-12", "2026-03-13"), stay("d", "2026-03-04", "2026-03-06"),
                 stay("e", "2026-03-25", "2026-03-22"), stay("f", "2026-03-25", "2026-03-25"))
          for day in (1, 2, 4, 5, 6, 7, 9, 10, 13, 14, 20, 21, 22, 23, 25, 26)),
        # of two claims known by the name a claim is replaced by, the later one's number
        bundle(eob("old", identifier=[number_of("A")], related=[related("replacedby", **claim_of("B"))]),
               eob("1", identifier=[number_of("B"), number_of("first", True)]),
               eob("2", identifier=[number_of("B"), number_of("second", True)])),
        # a quantity of no value says nothing of a fill
        bundle(fill(supportingInfo=[support("dayssupply", valueQuantity={"value": None}),
                                    support("rxnumber", valueQuantity={"value": None})])),
        # names
        bundle(eob(insurer={"display": "  MADE   UP PLAN'S 2ND "}, provider={"display": "made up CLINIC"})),
        bundle(eob(insurer="gone", provider="gone", facility={"display": "MADE UP HOSPITAL"})),
        bundle(eob(insurer="gone", provider={"reference": "Organization/o"}), {"resourceType": "Organization", "id": "o", "name": "MADE UP HEALTH"}),
        bundle(eob(provider={"reference": "#p"}, contained=[{"resourceType": "Practitioner", "id": "p", "name": [{"family": "Ng", "given": ["A"]}]}])),
        bundle(eob(insurer={"display": "\u01c5 PLAN"}, provider={"display": "\u2160 123"})),
        # the card
        bundle(eob(insurer="gone", insurance=[{"coverage": {"reference": "Coverage/c"}}]), coverage()),
        bundle(eob(insurance=[{"coverage": {"reference": "Coverage/d"}}, {"focal": True, "coverage": {"reference": "Coverage/c"}}]),
               coverage(), coverage("d", subscriberId="other")),
        bundle(eob(insurance=[{"focal": False, "coverage": {"reference": "Coverage/gone"}}, n("5"), {"coverage": {"reference": "Patient/p"}},
                              {"coverage": {"reference": "#c"}}], contained=[coverage(subscriberId=n("44"))]), {"resourceType": "Patient", "id": "p"}),
        bundle(eob(insurance=[{"coverage": {"reference": "Coverage/c"}}]),
               coverage(subscriberId=None, identifier=[{"type": concept("XX"), "value": "no"}, {"type": concept("MB"), "value": "M-9"}],
                        period="x", relationship=None, payor=[{}, {"reference": "Organization/o"}], **{"class": [{"type": concept("group"), "value": n("1.5")}]})),
        bundle(eob(insurance=[{"coverage": {"reference": "Coverage/c"}}]), {"resourceType": "Coverage", "id": "c"}),
        # facility bills, and the stays they fall in
        bundle(bill(), stay()),
        bundle(bill()),
        bundle(bill(billablePeriod={"start": "2026-03-04"}), stay()),
        bundle(bill(billablePeriod={"start": "2026-03-05"}), stay()),
        bundle(bill(), {"resourceType": "Encounter", "id": "s", "class": {"code": "IMP"}, "period": {"start": "2026-03-02T23:00:00Z"}}),
        bundle(bill(codes=("0891", "0636")), stay()),
        bundle(bill(codes=("0362", "0450"))),
        bundle(bill(codes=("0815",))),
        bundle(bill(codes=("450", "36415", "99213", "99214"))),
        bundle(bill(codes=("\u0660\u0664\u0665",))),
        bundle(eob(type=concept("outpatient"), item=[{"revenue": concept("0450")}])),
        bundle(eob(item=[{"revenue": concept("0450")}])),
        bundle(eob(item=[{"revenue": concept("x", "120000", "0120"), "productOrService": concept("99213")}], type=concept("inpatient"))),
        bundle(bill(item=[{"revenue": concept("0450"), "productOrService": {"text": ["a", "b"]}}])),
        # the line a claim is named after, and what a line says
        bundle(eob(item=[item("x" * 70), item("y" * 141), item("z" * 69)])),
        bundle(eob(item=[item("x" * 70)])),
        bundle(eob(item=[item("x" * 70)], provider="gone")),
        bundle(eob(item=[{"productOrService": {"coding": [{"code": "99213"}, {"display": "Made Up Visit"}]}}])),
        bundle(eob(item=[{"productOrService": {"coding": [{"code": "99213"}]}}])),
        bundle(eob(item=[{"productOrService": "Made Up Text"}, {"revenue": {"text": "Room"}}])),
        # the category of the dearest line
        bundle(eob(item=[item("Office visit", "10"), item("Chest x-ray", "500"), item("Made up", "900")])),
        # fills
        bundle(fill()),
        bundle(fill(name="Atorvastatin 20mg")),
        bundle(fill(name="gone")),
        bundle(fill(item=[])),
        bundle(fill(item=[item(productOrService=concept("00000-0000-01", text="METFORMIN HCL 500MG"))],
                    supportingInfo=[support("rxnumber", valueString="R-1"), support("dayssupply", valueQuantity={"value": n("30")})])),
        bundle(fill(adjudication=denied, item=[item(benefit=None)], supportingInfo=[
            support("rxnumber", valueString=""), support("rxnumber", valueCode="R-2"), support("dayssupply", valueQuantity={})])),
        bundle(fill(supportingInfo=[support("dayssupply", valueBoolean=False), support("rxnumber", code={"coding": [{"display": "R-3"}]}),
                                    support("benefitpaymentstatus", code=concept("innetwork")),
                                    support("billingnetworkcontractingstatus", code={"text": "Out"})])),
        bundle(eob(supportingInfo=[support("billingnetworkcontractingstatus", timingDate="2026-01-01")])),
        bundle(eob(supportingInfo=[support("benefitpaymentstatus", valueQuantity={"value": n("0")}),
                                   support("billingnetworkcontractingstatus", valueQuantity={"value": None})])),
        bundle({"resourceType": "Patient", "id": "p", "name": [{"family": "Ng"}]}, eob(patient={"reference": "Patient/p"})),
        bundle(eob(patient={"display": "Ann Ng"}), eob("2", meta={"lastUpdated": "2026-03-09T00:00:00Z", "source": "urn:a"})),
    ]
    return out


NUMBERS = ["0", "5", "10.5", "100", "99.995", "-20", "0.1", "0.2", "2500", "1e13", "-0", "33.33"]
CODES = ["submitted", "benefit", "paidtoprovider", "paidtopatient", "memberliability", "copay", "deductible",
         "coinsurance", "eligible", "denialreason", "denied", "Submitted"]
DAYS = ["2026-03-02", "2026-03-02", "2026-03-03", "2025-12-30", "2026-03-05T10:00:00Z", "2026-02-30", "2026", "", "x"]
NAMES = ["Office visit", "Chest x-ray", "Comprehensive metabolic panel", "Room and board", "Chemo infusion",
         "AMOXICILLIN CAP 500MG", "Made Up Charge", "CT ABDOMEN", "Home visit by nurse", "Walker"]
PARTIES = ["MADE UP HEALTH PLAN", "Made Up Clinic", "  made   up  ", "SAINT ANNE'S 2ND FLOOR", ""]


def adjudications(rng):
    said = []
    for _ in range(rng.choice([0, 1, 3, 5])):
        a = {"category": concept(rng.choice(CODES))}
        if rng.randrange(5):
            a["amount"] = {"value": n(rng.choice(NUMBERS))}
            if rng.randrange(8) == 0:
                a["amount"]["currency"] = rng.choice(["USD", "eur", "GBP", "?"])
        if rng.randrange(6) == 0:
            a["reason"] = rng.choice([{"text": "Made up reason"}, concept("denied"), concept("x")])
        said.append(a)
    return said


def a_line(rng):
    made = {"adjudication": adjudications(rng)}
    if rng.randrange(4):
        made["productOrService"] = rng.choice([{"text": rng.choice(NAMES)},
                                               concept(rng.choice(["99213", "71046", "J1100", "80053", "E0143", "97110"]))])
    if rng.randrange(3) == 0:
        made["revenue"] = concept(rng.choice(["0120", "0450", "636", "0891", "12"]))
    if rng.randrange(3):
        made["servicedDate"] = rng.choice(DAYS)
    elif rng.randrange(2):
        made["servicedPeriod"] = {"start": rng.choice(DAYS), "end": rng.choice(DAYS)}
    return made


def named(rng, count):
    """One way a claim names another: of one claim only, where one replaced by two would be numbered by either"""
    other = rng.randrange(count)
    return rng.choice([claim_of(f"N{other}"), {"claim": {"reference": f"ExplanationOfBenefit/{other}"}},
                       {"reference": {"value": f"N{other}"}}])


def a_claim(rng, i, count):
    made = eob(f"{i}", type=concept(rng.choice(["professional", "institutional", "pharmacy", "pde", "oral", "outpatient"])),
               item=[a_line(rng) for _ in range(rng.choice([0, 1, 2, 3]))])
    if rng.randrange(8) == 0:
        made["status"] = rng.choice(["cancelled", "entered-in-error", "draft"])
    if rng.randrange(10) == 0:
        made["use"] = "preauthorization"
    if rng.randrange(5) == 0:
        made["outcome"] = rng.choice(["queued", "partial", "error"])
    if rng.randrange(3):
        made["identifier"] = [number_of(f"N{rng.choice([i, i, rng.randrange(count)])}", rng.randrange(2) == 0)]
    if rng.randrange(3):
        made["billablePeriod"] = {"start": rng.choice(DAYS), **({"end": rng.choice(DAYS)} if rng.randrange(2) else {})}
    else:
        del made["billablePeriod"]
        made["created"] = rng.choice(DAYS)
    if rng.randrange(4) == 0:
        made["total"] = adjudications(rng)
    if rng.randrange(6) == 0:
        made["adjudication"] = adjudications(rng)
    if rng.randrange(4) == 0:
        made["payment"] = {"amount": {"value": n(rng.choice(NUMBERS))}}
    if rng.randrange(3) == 0:
        made["related"] = [related(rng.choice(["prior", "replacedby", "replaces", "associatedclaim"]), **named(rng, count))]
    if rng.randrange(3) == 0:
        made["insurance"] = [{"focal": rng.randrange(2) == 0, "coverage": {"reference": "Coverage/c"}}]
    for key in ("insurer", "provider"):
        if rng.randrange(3) == 0:
            made[key] = rng.choice([{"display": rng.choice(PARTIES)}, {"reference": "Organization/o"}, {}])
    if rng.randrange(5) == 0:
        made["supportingInfo"] = [support(rng.choice(["rxnumber", "dayssupply", "benefitpaymentstatus"]),
                                          **{rng.choice(["valueString", "valueCode"]): rng.choice(["", "A1", "30"])})]
    return made


def upload(rng):
    count = rng.choice([1, 2, 3, 5, 8])
    made = [a_claim(rng, i, count) for i in range(count)]
    if rng.randrange(2):
        made.append(coverage())
    if rng.randrange(2):
        made.append({"resourceType": "Organization", "id": "o", "name": rng.choice(PARTIES)})
    if rng.randrange(3) == 0:
        made.append(stay(start=rng.choice(DAYS), end=rng.choice(DAYS)))
    rng.shuffle(made)
    return bundle(*made)


def text_of_file(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def recorded(case):
    folder = os.path.join(ROOT, "tests", "fixtures", "importers", "fhir", case)
    files = []
    for path in sorted(glob.glob(os.path.join(folder, "**", "*"), recursive=True)):
        if not os.path.isfile(path):
            continue
        name = os.path.relpath(path, folder).replace(os.sep, "/")
        json_name = name.lower().endswith((".json", ".ndjson", ".jsonl", ".fhir"))
        files.append([name, text_of_file(path) if json_name else "made up"])
    return files


def payer(name):
    """A fake server's records as one Bundle"""
    spec = json.loads(text_of_file(os.path.join(ROOT, "tests", "fixtures", "fakefhir", name)),
                      parse_float=n, parse_int=n)
    return bundle(*spec["resources"])


def lines():
    server()
    from server.importers import _people, common, fhir
    out = []
    for case, files in [(c, recorded(c)) for c in CASES] + [(p, payer(p)) for p in PAYERS]:
        out.append(line("recorded", [case, files], parsed(common, fhir, _people, files)))
    rng = random.Random(14)
    made = fixed()
    made += [upload(rng) for _ in range(260)]
    made += [mutated(rng, upload(rng)) for _ in range(240)]
    for files in made:
        out.append(line("parse", [files], parsed(common, fhir, _people, files)))
    return out

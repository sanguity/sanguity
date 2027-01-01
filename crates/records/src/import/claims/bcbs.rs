//! Blue Cross Blue Shield claims, as a member-site export's claims.json has them: `details`, one object a claim with
//! its amounts and service lines

use pycompat::json::{Int, Object, Value, py_str};
use pycompat::text::{capitalize, first, title};

use crate::import::{Ask, Budget, Files, Flags, Importer, Read, Refusal, Rel, Stop};
use crate::keys::source::{ClaimKeys, Field, claim_detail_id, hash_a};
use crate::labs::days::{iso, says_a_date};
use crate::labs::row::block;

use super::amount;
use super::files::{answer, exports, first_export, load_all, readable_exports, score};
use super::refusal::{ClaimsRefusal, Insurer};
use super::shared::{
    Claims, Cost, Entry, Row, Unshaped, care_category, deductible, get, items, lines_deductible,
    number, object_or_none, part_of_deductible, push_held, row_bytes, text, text_or_empty, truthy,
};

const NAME: &str = "bcbs";
const INSURER: &str = "Blue Cross Blue Shield";

const SIGNATURES: [&str; 3] = [
    "\"memberPayableAmount\"",
    "\"billedChargeAmount\"",
    "\"serviceFromDate\"",
];

pub const IMPORTER: Importer = Importer {
    name: NAME,
    label: "Blue Cross Blue Shield claims (claims.json)",
    detect,
    parse,
    reads: Some(reads),
    refusal: None,
    own: None,
    exports: None,
    flags: Flags::NONE,
    brings: Some(&[]),
    kinds: Some(&["claim", "rx"]),
};

fn signed(head: &str) -> usize {
    SIGNATURES.iter().filter(|s| head.contains(*s)).count()
}

fn is_export(head: &str) -> bool {
    head.trim_start_matches(pycompat::text::is_space)
        .starts_with('{')
        && head.contains("\"details\"")
        && signed(head) >= 2
}

/// 0.0 where the upload isn't this importer's
fn detect(files: &Files, a: &Ask, b: &mut Budget) -> Result<f64, Stop> {
    let Some((rel, head)) = first_export(files, a.edition, is_export, b)? else {
        return Ok(0.0);
    };
    let sure = head.contains("\"bcbsnePaidAmount\"") || signed(&head) == SIGNATURES.len();
    Ok(score(rel, if sure { 0.95 } else { 0.85 }))
}

/// The files parse reads
fn reads(files: &Files, a: &Ask, _b: &mut Budget) -> Result<Vec<Rel>, Stop> {
    readable_exports(files, a.edition, is_export)
}

/// A claim as its export writes it, by its name in `details`
struct Claim<'a> {
    name: &'a str,
    claim: &'a Object,
}

impl<'a> Claim<'a> {
    fn get(&self, key: &str) -> &'a Value {
        get(self.claim, key)
    }

    /// Billed, plan paid and your share, as the file has them
    fn amounts(&self) -> [&'a Value; 3] {
        [
            self.get("billedChargeAmount"),
            self.get("bcbsnePaidAmount"),
            self.get("memberPayableAmount"),
        ]
    }

    /// The service date, cut to its day
    fn day(&self) -> Result<&'a str, Unshaped> {
        Ok(first(text_or_empty(self.get("serviceFromDate"))?, 10))
    }
}

/// `v or ""`
fn or_empty(v: &Value) -> Value {
    if truthy(v) { v.clone() } else { text("") }
}

/// A claim's number or name, and its row
fn row(c: &Claim) -> Result<(String, Row), Stop> {
    let [billed, paid, owe] = c.amounts().map(amount::of);
    let t = c.day()?.to_owned();
    let status = or_empty(c.get("claimStatus"));
    let denied = truthy(c.get("isClaimDenied"));
    let values = Value::Array(vec![
        text(""),
        text(""),
        text(&t),
        status.clone(),
        number(billed),
        number(paid),
        number(owe),
        Value::Bool(denied),
    ]);
    let id = Some(c.get("claimId"))
        .filter(|v| truthy(v))
        .map_or_else(|| c.name.to_owned(), py_str);
    let row = Row {
        t,
        status,
        billed,
        paid,
        owe,
        desc: String::new(),
        code: String::new(),
        denied,
        written: py_str(&values),
    };
    Ok((id, row))
}

fn parse(files: &Files, a: &Ask, b: &mut Budget) -> Result<Read, Stop> {
    let insurer = a
        .org
        .as_deref()
        .filter(|o| !o.is_empty())
        .unwrap_or(INSURER);
    let found = exports(files, a.edition, is_export)?;
    if found.is_empty() {
        return Err(Refusal::Claims(ClaimsRefusal::NoExport(Insurer::Bcbs)).into());
    }
    let (read, notes) = load_all(
        &found,
        |raw| matches!(raw, Value::Object(map) if matches!(map.get("details"), Some(Value::Object(_)))),
        &|rel| ClaimsRefusal::NotExport {
            insurer: Insurer::Bcbs,
            rel,
        },
        a.edition,
        b,
    )?;
    // what is held from here is let go once the claims are made into the answer
    let held = b.held();
    let mut out = Claims::new(NAME, ("entry", "entries"));
    let mut came = Vec::new();
    let mut claims = Vec::new();
    for (rel, raw) in &read {
        let Value::Object(raw) = raw else { continue };
        let Value::Object(details) = get(raw, "details") else {
            continue;
        };
        for (name, claim) in details {
            b.cells(1)?;
            let Value::Object(claim) = claim else {
                continue;
            };
            let c = Claim {
                name: name.as_str(),
                claim,
            };
            let (id, row) = row(&c)?;
            b.hold(row_bytes(&id, &row))?;
            push_held(&mut came, (rel.as_str(), id, row), b)?;
            push_held(&mut claims, c, b)?;
        }
    }
    let kept = out.latest(&came, b)?;
    for &at in &kept {
        if let Some((_, id, _)) = came.get(at) {
            b.hold(NUMBER_BYTES + 2 * block(id.len()))?;
        }
    }
    let numbers: Vec<(&Value, &str)> = kept
        .iter()
        .filter_map(|&at| Some((claims.get(at)?.get("claimId"), came.get(at)?.2.t.as_str())))
        .collect();
    let numbers = ClaimKeys::new(NAME, &numbers).map_err(|_| Unshaped)?;

    let (mut no_date, mut impossible) = (0, Vec::new());
    for at in kept {
        let (Some(c), Some((_, _, row))) = (claims.get(at), came.get(at)) else {
            continue;
        };
        let day = row.t.as_str();
        let Some(when) = iso(day, Some(&mut impossible)).filter(|t| !t.is_empty()) else {
            no_date += u64::from(!says_a_date(day));
            continue;
        };
        let number_of = numbers.key(c.get("claimId"), day).map_err(|_| Unshaped)?;
        add(&mut out, c, row, when, number_of, insurer, b)?;
    }
    for day in &impossible {
        b.hold(block(day.len()) + 2 * size_of::<String>())?;
    }
    b.give_back(held);
    answer(out, no_date, &read, notes, impossible)
}

/// A claim number in the tables its key is made from, beside its text
const NUMBER_BYTES: usize = 200;

/// The event, detail and Costs row of one claim that counts, kept as of `when`; `number_of` is the key its claim number
/// gives
fn add(
    out: &mut Claims,
    c: &Claim,
    row: &Row,
    when: String,
    number_of: Option<String>,
    insurer: &str,
    b: &mut Budget,
) -> Result<(), Stop> {
    let file_amounts = c.amounts();
    out.unread += file_amounts
        .iter()
        .map(|x| u64::from(amount::unread(x)))
        .sum::<u64>();
    let [billed, paid, owe] = file_amounts.map(amount::of);
    let renderer = object_or_none(c.get("renderingProvider"))?;
    let provider = title(text_or_empty(
        renderer.map_or(&Value::Null, |r| get(r, "fullName")),
    )?);
    let hashed = {
        let (billed, paid, owe) = (number(billed), number(paid), number(owe));
        hash_a(
            NAME,
            &[
                Field::Text(&row.t),
                Field::Json(c.get("claimType")),
                Field::Text(&provider),
                Field::Json(c.get("drugName")),
                Field::Json(&billed),
                Field::Json(&paid),
                Field::Json(&owe),
            ],
        )
    };
    let detail_key = Some(claim_detail_id(NAME, c.name));
    let Some(key) = out.key(&[number_of, detail_key, Some(hashed)]) else {
        return Ok(());
    };
    let (written_lines, texts) = items(c.get("serviceLines"))?;
    b.cells(written_lines.len())?;
    let mut ded = part_of_deductible(Some(c.claim), || {
        let lines = written_lines
            .iter()
            .filter(|ln| matches!(ln, Value::Object(_)));
        lines_deductible(lines.map(|ln| deductible(&[ln])))
    });
    let mut amounts = [billed, paid, owe];
    // after its key, which its amounts may be part of
    if out.dead(&row.status, &row.t, billed, owe) {
        out.voided += 1;
        amounts = [Some(0.0); 3];
        ded = ded.map(|_| 0.0);
    }
    let [billed, paid, owe] = amounts;
    let paid_for = |status: &Value| {
        [
            ("billed", number(billed)),
            ("paid", number(paid)),
            ("owe", number(owe)),
            ("status", status.clone()),
        ]
    };
    let fill = matches!(c.get("claimType"), Value::Str(t) if t == "Pharmacy");
    let mut detail = vec![
        ("type", text("claim")),
        ("insurer", text(insurer)),
        ("kind", text(if fill { "Pharmacy" } else { "Medical" })),
    ];
    let (title_said, sub, status, category, abn);
    if fill {
        let drug = text_or_empty(c.get("drugName"))?;
        let drug = title(if drug.is_empty() {
            "Prescription"
        } else {
            drug
        });
        detail.push(("drug", c.get("drugName").clone()));
        detail.extend(paid_for(&row.status));
        title_said = Value::Str(drug);
        sub = format!("Pharmacy fill · {insurer}");
        status = row.status.clone();
        category = Ok("Pharmacy");
        abn = Value::Null;
    } else {
        if texts {
            return Err(Unshaped.into());
        }
        let mut lines = Vec::with_capacity(written_lines.len());
        for ln in written_lines {
            lines.push(line(ln, &row.t, b)?);
        }
        let heading = lines
            .iter()
            .find_map(|l| match l {
                Value::Object(l) => Some(get(l, "desc")).filter(|d| truthy(d)).cloned(),
                _ => None,
            })
            .unwrap_or_else(|| {
                text(if provider.is_empty() {
                    "Medical claim"
                } else {
                    &provider
                })
            });
        status = if row.denied {
            text("DENIED")
        } else {
            row.status.clone()
        };
        let mut said = format!("{provider} · {insurer}");
        if row.denied {
            said.push_str(" · denied");
        }
        sub = said;
        // a claims export has no stays
        let named = text(&provider);
        category = care_category("medical", &heading, &lines, &named, &row.t, &[]);
        detail.push(("provider", named));
        detail.push(("claimId", c.get("claimId").clone()));
        detail.extend(paid_for(&status));
        detail.push(("lines", Value::Array(lines)));
        title_said = heading;
        abn = if row.denied {
            Value::Int(Int::Small(1))
        } else {
            Value::Null
        };
    }
    if let Some(ded) = ded {
        detail.push(("deductible", Value::Float(ded)));
    }
    let id = out.add(
        Entry {
            t: when,
            kind: if fill { "rx" } else { "claim" },
            title: title_said.clone(),
            sub,
            detail,
            key,
            end: None,
            extra: vec![("abn", abn)],
        },
        b,
    )?;
    out.cost(
        Cost {
            id,
            date: &row.t,
            insurer,
            billed,
            paid,
            owe,
            status: &status,
            kind: if fill { "pharmacy" } else { "medical" },
            category: category?,
            provider: &provider,
            title: &title_said,
            ded,
        },
        b,
    )
}

/// One service line, as the detail keeps it, on the claim's `day`
fn line(ln: &Value, day: &str, b: &mut Budget) -> Result<Value, Stop> {
    let Value::Object(ln) = ln else {
        return Err(Unshaped.into());
    };
    b.cells(1)?;
    let titled = get(ln, "serviceTitle");
    let described = if truthy(titled) {
        titled
    } else {
        get(ln, "serviceDescription")
    };
    let code = or_empty(get(ln, "procedureCode"));
    let reasons = get(ln, "deniedReasons");
    let denied = if truthy(reasons) {
        reasons.clone()
    } else {
        Value::Array(Vec::new())
    };
    Ok(Value::Object(
        [
            ("date", text(day)),
            ("desc", Value::Str(capitalize(text_or_empty(described)?))),
            ("code", code),
            ("billed", number(amount::of(get(ln, "billedChargeAmount")))),
            ("denied", denied),
        ]
        .into_iter()
        .collect(),
    ))
}

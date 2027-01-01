//! UnitedHealthcare claims, as a member-site export's claims.json has them: `list`, one entry a claim with its
//! `balance`, and `details`, by a claim's key, with its service lines

use std::collections::HashMap;

use pycompat::json::{Int, Object, Value, py_str};
use pycompat::text::{first, title};

use crate::import::{Ask, Budget, Files, Flags, Importer, Read, Refusal, Rel, Stop};
use crate::keys::source::{ClaimKeys, Field, claim_key_id, hash_a};
use crate::labs::days::{iso, says_a_date};
use crate::labs::row::block;

use super::amount;
use super::files::{answer, exports, first_export, load_all, readable_exports, score};
use super::refusal::{ClaimsRefusal, Insurer};
use super::shared::{
    Claims, Cost, Entry, Row, Unshaped, care_category, deductible, deductible_read_again, get,
    items, lines_deductible, nice_drug, number, object_or_none, part_of_deductible, push_held,
    read_again, row_bytes, text_or_empty, truthy,
};

const NAME: &str = "uhc";
const INSURER: &str = "UnitedHealthcare";

pub const IMPORTER: Importer = Importer {
    name: NAME,
    label: "UnitedHealthcare claims (claims.json)",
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

fn is_export(head: &str) -> bool {
    head.trim_start_matches(pycompat::text::is_space)
        .starts_with('{')
        && head.contains("\"claimKey\"")
        && [
            "\"healthCareClaimDetails\"",
            "\"healthPlanPays\"",
            "\"patientResponsibility\"",
        ]
        .iter()
        .any(|s| head.contains(s))
}

/// 0.0 where the upload isn't this importer's
fn detect(files: &Files, a: &Ask, b: &mut Budget) -> Result<f64, Stop> {
    let Some((rel, head)) = first_export(files, a.edition, is_export, b)? else {
        return Ok(0.0);
    };
    let both = head.contains("\"healthCareClaimDetails\"") && head.contains("\"healthPlanPays\"");
    Ok(score(rel, if both { 0.95 } else { 0.85 }))
}

/// The files parse reads
fn reads(files: &Files, a: &Ask, _b: &mut Budget) -> Result<Vec<Rel>, Stop> {
    readable_exports(files, a.edition, is_export)
}

/// A claim as its export writes it, and the export's details
struct Claim<'a> {
    claim: &'a Object,
    details: Option<&'a Object>,
}

impl<'a> Claim<'a> {
    fn get(&self, key: &str) -> &'a Value {
        get(self.claim, key)
    }

    /// Billed, plan paid and your share, as the file has them
    fn amounts(&self) -> Result<[&'a Value; 3], Unshaped> {
        let balance = object_or_none(self.get("balance"))?;
        let of = |key| balance.map_or(&Value::Null, |b| get(b, key));
        Ok([
            of("totalBilledAmount"),
            of("healthPlanPays"),
            of("patientResponsibility"),
        ])
    }

    /// What the details say of the claim, under its key
    fn detail(&self) -> Result<Option<&'a Object>, Unshaped> {
        let Value::Str(key) = self.get("claimKey") else {
            return Ok(None);
        };
        let found = match self.details.and_then(|d| d.get(key)) {
            Some(Value::Object(by)) => by.values().next(),
            _ => None,
        };
        match found {
            Some(Value::Object(first)) => object_or_none(get(first, "healthCareClaimDetails")),
            _ => Ok(None),
        }
    }
}

fn field(v: &Value) -> Field<'_> {
    Field::Json(v)
}

fn parse(files: &Files, a: &Ask, b: &mut Budget) -> Result<Read, Stop> {
    let insurer = a
        .org
        .as_deref()
        .filter(|o| !o.is_empty())
        .unwrap_or(INSURER);
    let found = exports(files, a.edition, is_export)?;
    if found.is_empty() {
        return Err(Refusal::Claims(ClaimsRefusal::NoExport(Insurer::Uhc)).into());
    }
    let (read, notes) = load_all(
        &found,
        |raw| matches!(raw, Value::Object(map) if matches!(map.get("list"), Some(Value::Array(_)))),
        &|rel| ClaimsRefusal::NotExport {
            insurer: Insurer::Uhc,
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
        let details = object_or_none(get(raw, "details"))?;
        let Value::Array(list) = get(raw, "list") else {
            continue;
        };
        for claim in list {
            b.cells(1)?;
            let Value::Object(claim) = claim else {
                continue;
            };
            let c = Claim { claim, details };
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
        .filter_map(|&at| {
            let c: &Claim = claims.get(at)?;
            Some((c.get("claimId"), came.get(at)?.2.t.as_str()))
        })
        .collect();
    let numbers = ClaimKeys::new(NAME, &numbers).map_err(|_| Unshaped)?;

    let mut upload = Upload {
        insurer,
        numbers,
        impossible: Vec::new(),
        deductibles: HashMap::new(),
    };
    let mut no_date = 0;
    for at in kept {
        let (Some(c), Some((_, _, row))) = (claims.get(at), came.get(at)) else {
            continue;
        };
        let date = c.get("serviceDate");
        let written = text_or_empty(date)?;
        let Some(when) = iso(written, Some(&mut upload.impossible)).filter(|t| !t.is_empty())
        else {
            no_date += u64::from(!says_a_date(written));
            continue;
        };
        let said = upload.impossible.len();
        add(&mut out, c, row, when, &mut upload, b)?;
        for day in upload.impossible.iter().skip(said) {
            b.hold(block(day.len()) + 2 * size_of::<String>())?;
        }
    }
    b.give_back(held);
    answer(out, no_date, &read, notes, upload.impossible)
}

/// A claim's number or id, and its row
fn row(c: &Claim) -> Result<(String, Row), Stop> {
    let [billed, paid, owe] = c.amounts()?.map(amount::of);
    let t = first(text_or_empty(c.get("serviceDate"))?, 10).to_owned();
    let status = c.get("claimStatus");
    let status = if truthy(status) {
        status.clone()
    } else {
        Value::Str(String::new())
    };
    if matches!(c.get("claimKey"), Value::Array(_) | Value::Object(_)) {
        return Err(Unshaped.into());
    }
    let values = Value::Array(vec![
        Value::Str(String::new()),
        Value::Str(String::new()),
        Value::Str(t.clone()),
        status.clone(),
        number(billed),
        number(paid),
        number(owe),
    ]);
    let written = py_str(&values);
    let id = [c.get("claimId"), c.get("claimKey")]
        .into_iter()
        .find(|v| truthy(v))
        .map_or_else(
            || {
                let (billed, paid, owe) = (number(billed), number(paid), number(owe));
                hash_a(
                    NAME,
                    &[
                        Field::Text(&t),
                        field(&status),
                        field(&billed),
                        field(&paid),
                        field(&owe),
                        field(c.get("providerName")),
                        field(c.get("medicationName")),
                        field(c.get("prescriptionNumber")),
                    ],
                )
            },
            py_str,
        );
    let row = Row {
        t,
        status,
        billed,
        paid,
        owe,
        desc: String::new(),
        code: String::new(),
        denied: false,
        written,
    };
    Ok((id, row))
}

/// A claim number in the tables its key is made from, beside its text
const NUMBER_BYTES: usize = 200;

/// A detail in the table of line deductibles
const DEDUCTIBLE_BYTES: usize = 64;

/// What every claim of a read is added with
struct Upload<'a> {
    insurer: &'a str,
    numbers: ClaimKeys,
    /// Dates that aren't on the calendar
    impossible: Vec<String>,
    /// What the lines of a detail give toward the deductible, by where the detail is
    deductibles: HashMap<usize, Option<f64>>,
}

/// The amounts as they are counted: $0 for a claim the insurer voided
struct Counted {
    billed: Option<f64>,
    paid: Option<f64>,
    owe: Option<f64>,
    ded: Option<f64>,
}

/// A claim's service lines
fn service_lines(detail: Option<&Object>) -> Result<(&[Value], bool), Unshaped> {
    items(detail.map_or(&Value::Null, |d| get(d, "serviceLines")))
}

/// What a detail's lines give toward the deductible, looked for once for all the claims that share it
fn lines_part(
    detail: Option<&Object>,
    lines: &[Value],
    known: &mut HashMap<usize, Option<f64>>,
    b: &mut Budget,
) -> Result<Option<f64>, Stop> {
    let Some(detail) = detail else {
        return Ok(None);
    };
    // by where it is: each file has details of its own, and one may be under the same key in two
    let place = std::ptr::from_ref(detail).addr();
    if let Some(part) = known.get(&place) {
        return Ok(*part);
    }
    b.cells(lines.len())?;
    let adjudications = || {
        lines.iter().filter_map(|ln| match ln {
            Value::Object(ln) => Some(get(ln, "serviceAdjudication")),
            _ => None,
        })
    };
    for adjudication in adjudications() {
        deductible_read_again(adjudication, b)?;
    }
    let part = lines_deductible(adjudications().map(|a| deductible(&[a])));
    b.hold(DEDUCTIBLE_BYTES)?;
    known.insert(place, part);
    Ok(part)
}

/// The event, detail and Costs row of one claim that counts, kept as of `when`
fn add(
    out: &mut Claims,
    c: &Claim,
    row: &Row,
    when: String,
    upload: &mut Upload,
    b: &mut Budget,
) -> Result<(), Stop> {
    let date = c.get("serviceDate");
    let written = text_or_empty(date)?;
    let day = first(written, 10);
    let number_of = upload
        .numbers
        .key(c.get("claimId"), day)
        .map_err(|_| Unshaped)?;
    let file_amounts = c.amounts()?;
    out.unread += file_amounts
        .iter()
        .map(|x| u64::from(amount::unread(x)))
        .sum::<u64>();
    let claim_key = claim_key_id(NAME, c.get("claimKey")).map_err(|_| Unshaped)?;
    let [billed, paid, owe] = file_amounts.map(amount::of);
    let hashed = {
        let (billed, paid, owe) = (number(billed), number(paid), number(owe));
        hash_a(
            NAME,
            &[
                Field::Text(day),
                field(c.get("claimType")),
                field(c.get("providerName")),
                field(c.get("medicationName")),
                field(c.get("prescriptionNumber")),
                field(&billed),
                field(&paid),
                field(&owe),
            ],
        )
    };
    let Some(key) = out.key(&[number_of, claim_key, Some(hashed)]) else {
        return Ok(());
    };
    let detail = c.detail()?;
    let (lines, _) = service_lines(detail)?;
    let of_lines = lines_part(detail, lines, &mut upload.deductibles, b)?;
    let balance = object_or_none(c.get("balance")).unwrap_or_default();
    let mut counted = Counted {
        billed,
        paid,
        owe,
        ded: part_of_deductible(balance, || of_lines),
    };
    // after its key, which its amounts may be part of
    if out.dead(&row.status, written, billed, owe) {
        out.voided += 1;
        counted = Counted {
            billed: Some(0.0),
            paid: Some(0.0),
            owe: Some(0.0),
            ded: counted.ded.map(|_| 0.0),
        };
    }
    let claim = Added {
        when,
        written,
        status: &row.status,
        amounts: counted,
        key,
        detail,
    };
    if matches!(c.get("claimType"), Value::Str(t) if t == "RX") {
        fill(out, c, claim, upload.insurer, b)
    } else {
        medical(out, c, claim, upload, b)
    }
}

/// One claim about to be added
struct Added<'a> {
    when: String,
    written: &'a str,
    status: &'a Value,
    amounts: Counted,
    key: String,
    detail: Option<&'a Object>,
}

fn pairs(c: &Counted, status: &Value) -> [(&'static str, Value); 4] {
    [
        ("billed", number(c.billed)),
        ("paid", number(c.paid)),
        ("owe", number(c.owe)),
        ("status", status.clone()),
    ]
}

/// A pharmacy fill
fn fill(
    out: &mut Claims,
    c: &Claim,
    claim: Added,
    insurer: &str,
    b: &mut Budget,
) -> Result<(), Stop> {
    let drug = Value::Str(nice_drug(text_or_empty(c.get("medicationName"))?));
    let provider = c.get("providerName");
    let named = if truthy(provider) {
        py_str(provider)
    } else {
        String::new()
    };
    let sub = format!("Pharmacy fill · {named} · {insurer}").replace(" ·  ·", " ·");
    let mut detail = vec![
        ("type", Value::Str("claim".to_owned())),
        ("insurer", Value::Str(insurer.to_owned())),
        ("kind", Value::Str("Pharmacy".to_owned())),
        ("drug", c.get("medicationName").clone()),
        ("rxNumber", c.get("prescriptionNumber").clone()),
        ("provider", provider.clone()),
    ];
    detail.extend(pairs(&claim.amounts, claim.status));
    if let Some(ded) = claim.amounts.ded {
        detail.push(("deductible", Value::Float(ded)));
    }
    let id = out.add(
        Entry {
            t: claim.when,
            kind: "rx",
            title: drug.clone(),
            sub,
            detail,
            key: claim.key,
            end: None,
            extra: Vec::new(),
        },
        b,
    )?;
    out.cost(
        Cost {
            id,
            date: claim.written,
            insurer,
            billed: claim.amounts.billed,
            paid: claim.amounts.paid,
            owe: claim.amounts.owe,
            status: claim.status,
            kind: "pharmacy",
            category: "Pharmacy",
            provider: text_or_empty(provider)?,
            title: &drug,
            ded: claim.amounts.ded,
        },
        b,
    )
}

/// One service line, as the detail keeps it
fn line(ln: &Value, b: &mut Budget) -> Result<Value, Stop> {
    let Value::Object(ln) = ln else {
        return Err(Unshaped.into());
    };
    let (procedures, texts) = items(get(ln, "procedures"))?;
    if texts {
        return Err(Unshaped.into());
    }
    b.cells(procedures.len().saturating_add(1))?;
    let mut coded = None;
    for p in procedures {
        let Value::Object(p) = p else {
            return Err(Unshaped.into());
        };
        let code = get(p, "code");
        let none = matches!(code, Value::Null) || matches!(code, Value::Str(s) if s == "MISC");
        if !none && coded.is_none() {
            coded = Some((p, code));
        }
    }
    let described = match coded {
        Some((p, _)) => p.get("description").ok_or(Unshaped)?,
        None => object_or_none(get(ln, "providedServiceInfo"))?
            .map_or(&Value::Null, |i| get(i, "description")),
    };
    let described = match described {
        Value::Str(s) => Value::Str(first(s, 140).to_owned()),
        Value::Array(words) if !words.is_empty() => {
            Value::Array(words.iter().take(140).cloned().collect())
        }
        v if truthy(v) => return Err(Unshaped.into()),
        _ => Value::Str(String::new()),
    };
    let adjudication = object_or_none(get(ln, "serviceAdjudication"))?;
    let charged = adjudication.map_or(&Value::Null, |a| get(a, "chargedAmount"));
    read_again(charged, b)?;
    let (denials, texts) = items(get(ln, "deniedClaimInfo"))?;
    if texts {
        return Err(Unshaped.into());
    }
    b.cells(denials.len())?;
    let mut denied = Vec::with_capacity(denials.len());
    for x in denials {
        let Value::Object(said) = x else {
            return Err(Unshaped.into());
        };
        let words = get(said, "description");
        denied.push(if truthy(words) {
            words.clone()
        } else {
            Value::Str(py_str(x))
        });
    }
    let code = coded.map_or_else(|| Value::Str(String::new()), |(_, code)| code.clone());
    Ok(Value::Object(
        [
            ("date", get(ln, "lastServiceDate").clone()),
            ("desc", described),
            ("code", code),
            ("billed", number(amount::of(charged))),
            ("denied", Value::Array(denied)),
        ]
        .into_iter()
        .collect(),
    ))
}

/// The title: the first line's words that are short enough, else the provider's name
fn titled(lines: &[Value], provider: &Value) -> Result<Value, Unshaped> {
    let short = lines.iter().find_map(|l| {
        let Value::Object(l) = l else { return None };
        let desc = get(l, "desc");
        let length = match desc {
            Value::Str(s) => s.chars().count(),
            Value::Array(words) => words.len(),
            _ => 0,
        };
        (length > 0 && length < 70).then(|| desc.clone())
    });
    Ok(match short {
        Some(desc) => desc,
        None => {
            let name = text_or_empty(provider)?;
            Value::Str(title(if name.is_empty() {
                "Medical claim"
            } else {
                name
            }))
        }
    })
}

/// `"DENIED" in status`
fn names_denied(status: &Value) -> Result<bool, Unshaped> {
    Ok(match status {
        Value::Str(s) => s.contains("DENIED"),
        Value::Array(items) => items
            .iter()
            .any(|x| matches!(x, Value::Str(s) if s == "DENIED")),
        Value::Object(map) => map.contains_key("DENIED"),
        _ => return Err(Unshaped),
    })
}

/// A medical claim
fn medical(
    out: &mut Claims,
    c: &Claim,
    claim: Added,
    upload: &mut Upload,
    b: &mut Budget,
) -> Result<(), Stop> {
    let insurer = upload.insurer;
    let (written_lines, texts) = service_lines(claim.detail)?;
    if texts {
        return Err(Unshaped.into());
    }
    let mut lines = Vec::with_capacity(written_lines.len());
    for ln in written_lines {
        lines.push(line(ln, b)?);
    }
    let provider = c.get("providerName");
    let heading = titled(&lines, provider)?;
    let denied = names_denied(claim.status)?;
    let mut sub = format!("{} · {insurer}", title(text_or_empty(provider)?));
    if denied {
        sub.push_str(" · denied");
    }
    let network = claim
        .detail
        .map_or(&Value::Null, |d| get(d, "claimNetworkStatus"));
    let last = c.get("lastServiceDate");
    // a claims export has no stays
    let category = care_category("medical", &heading, &lines, provider, claim.written, &[]);
    let mut detail = vec![
        ("type", Value::Str("claim".to_owned())),
        ("insurer", Value::Str(insurer.to_owned())),
        ("kind", Value::Str("Medical".to_owned())),
        ("provider", provider.clone()),
        ("claimId", c.get("claimId").clone()),
    ];
    detail.extend(pairs(&claim.amounts, claim.status));
    detail.extend([
        ("lines", Value::Array(lines)),
        ("network", network.clone()),
        ("end", last.clone()),
    ]);
    if let Some(ded) = claim.amounts.ded {
        detail.push(("deductible", Value::Float(ded)));
    }
    let end = if truthy(last) && *last != *c.get("serviceDate") {
        iso(text_or_empty(last)?, Some(&mut upload.impossible))
    } else {
        None
    };
    let id = out.add(
        Entry {
            t: claim.when,
            kind: "claim",
            title: heading.clone(),
            sub,
            detail,
            key: claim.key,
            end,
            extra: vec![("abn", if denied { one() } else { Value::Null })],
        },
        b,
    )?;
    out.cost(
        Cost {
            id,
            date: claim.written,
            insurer,
            billed: claim.amounts.billed,
            paid: claim.amounts.paid,
            owe: claim.amounts.owe,
            status: claim.status,
            kind: "medical",
            category: category?,
            provider: text_or_empty(provider)?,
            title: &heading,
            ded: claim.amounts.ded,
        },
        b,
    )
}

fn one() -> Value {
    Value::Int(Int::Small(1))
}

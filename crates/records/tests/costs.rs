//! Costs: claims as shown, what was paid out of pocket, plan years, appeals, insurance cards and the tax-year report,
//! against what 0.4.2 makes of the same (`python3 tools/pycompat_data.py records_money records_tax`) and against what
//! was recorded of it

mod common;
#[path = "common/steps.rs"]
mod steps;

use std::collections::{BTreeMap, BTreeSet};
use std::io::Read;

use common::canon::dumps;
use common::recorded::{Case, Folder, case, cases, files, is_summarised, parsed, rows, world};
use flate2::read::ZlibDecoder;
use pycompat::date::Date;
use pycompat::json::{self, Int, Object, Style, Value};
use records::base::money;
use records::costs::claims::Work;
use records::costs::{appeals, insurance, plans, pocket, tax};
use records::snapshot::records::Records;
use records::snapshot::rows::{
    ClaimAppealRow, CostBillRow, CostMarkRow, CostPlanRow, DocumentRow, InsurancePlanRow,
    LookMarkRow, Rows,
};
use records::snapshot::unread::Unread;
use records::{Limit, LogicError};
use vault::password::Pepper;

const MONEY: &str = include_str!("data/records_money.tsv");
const TAX: &str = include_str!("data/records_tax.tsv");

// ---------------------------------------------------------------- reading the tables

/// The rows of `name`: their line numbers, arguments and what 0.4.2 gave
fn table(table: &str, name: &str) -> Vec<(usize, Value, Value)> {
    let lines = table.lines().enumerate().filter_map(|(at, line)| {
        let mut columns = line.split('\t');
        if columns.next() != Some(name) {
            return None;
        }
        let args = parsed(columns.next()?).ok()?;
        Some((at + 1, args, parsed(columns.next()?).ok()?))
    });
    let out: Vec<_> = lines.collect();
    assert!(!out.is_empty(), "no rows of {name}");
    out
}

fn list(v: &Value) -> &[Value] {
    match v {
        Value::Array(items) => items,
        _ => &[],
    }
}

fn at(v: &Value, n: usize) -> &Value {
    list(v).get(n).unwrap_or(&Value::Null)
}

fn field<'a>(v: &'a Value, name: &str) -> &'a Value {
    match v {
        Value::Object(map) => map.get(name).unwrap_or(&Value::Null),
        _ => &Value::Null,
    }
}

fn object(v: &Value) -> Object {
    match v {
        Value::Object(map) => map.clone(),
        _ => Object::new(),
    }
}

fn text(v: &Value) -> &str {
    match v {
        Value::Str(s) => s,
        _ => "",
    }
}

fn whole(v: &Value) -> Option<i64> {
    match v {
        Value::Int(Int::Small(n)) => Some(*n),
        _ => None,
    }
}

fn said(s: impl Into<String>) -> Value {
    Value::Str(s.into())
}

fn array(items: impl IntoIterator<Item = Value>) -> Value {
    Value::Array(items.into_iter().collect())
}

/// A value as written, its keys in their order
fn written(v: &Value) -> String {
    let style = Style {
        ascii: true,
        sort_keys: false,
        compact: true,
    };
    json::write(v, style)
}

fn records(v: &Value) -> Records {
    Records::read(object(v), &mut Unread::default())
}

fn rev(_: records::error::Table, id: i64) -> String {
    format!("rev-{id}")
}

/// A row's id, body, creator's name, time made, time changed and changer's name
type Stored = (i64, Value, Box<str>, i64, Option<i64>, Option<Box<str>>);

/// `[id, body, created_name, created, changed, changed_name]` as the makers write a row
fn stored(row: &Value) -> Stored {
    let name = match at(row, 5) {
        Value::Str(s) => Some(s.as_str().into()),
        _ => None,
    };
    (
        whole(at(row, 0)).unwrap_or_default(),
        at(row, 1).clone(),
        text(at(row, 2)).into(),
        whole(at(row, 3)).unwrap_or_default(),
        whole(at(row, 4)),
        name,
    )
}

macro_rules! sealed_rows {
    ($row:ident, $held:expr) => {
        list($held)
            .iter()
            .map(|r| {
                let (id, body, created_name, created, changed, changed_name) = stored(r);
                $row {
                    id,
                    profile_id: 1,
                    body,
                    created_by: None,
                    created_name,
                    created,
                    changed_by: None,
                    changed_name,
                    changed,
                }
            })
            .collect()
    };
}

fn insurance_rows(held: &Value) -> Vec<InsurancePlanRow> {
    let text = |v: &Value| match v {
        Value::Str(s) => Some(Box::from(s.as_str())),
        _ => None,
    };
    list(held)
        .iter()
        .map(|r| {
            let (id, body, created_name, created, changed, changed_name) = stored(r);
            InsurancePlanRow {
                id,
                profile_id: 1,
                body,
                front: text(at(r, 6)),
                front_type: text(at(r, 7)),
                back: text(at(r, 8)),
                back_type: text(at(r, 9)),
                created_by: None,
                created_name,
                created,
                changed_by: None,
                changed_name,
                changed,
            }
        })
        .collect()
}

// ---------------------------------------------------------------- money

#[test]
fn amounts_match_python() {
    for (line, args, then) in table(MONEY, "money") {
        let got = Value::Float(money::of(Some(at(&args, 0))));
        assert_eq!(written(&got), written(&then), "line {line}");
    }
    assert_eq!(money::of(None), 0.0);
    for (line, args, then) in table(MONEY, "cents") {
        let got = money::cents(at(&args, 0)).map_or(Value::Null, |n| Value::Int(Int::Small(n)));
        assert_eq!(written(&got), written(&then), "line {line}");
    }
    for (line, args, then) in table(MONEY, "sum") {
        let values: Vec<f64> = list(at(&args, 0))
            .iter()
            .map(|v| money::of(Some(v)))
            .collect();
        let plain = if values.is_empty() {
            Value::Int(Int::Small(0))
        } else {
            Value::Float(money::sum(values.iter().copied()))
        };
        let got = array([plain, money::total(values)]);
        assert_eq!(written(&got), written(&then), "line {line}");
    }
}

#[test]
fn an_amount_past_the_largest_is_no_amount() {
    for odd in [
        Value::Float(f64::NAN),
        Value::Float(f64::INFINITY),
        Value::Float(f64::NEG_INFINITY),
        Value::Float(1e13),
        parsed(&format!("1{}", "0".repeat(400))).unwrap(),
    ] {
        assert_eq!(money::of(Some(&odd)), 0.0, "{odd:?}");
        assert_eq!(money::cents(&odd), None, "{odd:?}");
        assert!(money::past(&odd), "{odd:?}");
    }
    assert_eq!(money::cents(&Value::Float(2.675)), Some(267));
    assert_eq!(money::cents(&Value::Float(0.125)), Some(12));
    assert!(!money::past(&Value::Float(1e12)));
    assert!(!money::past(&said("5")));
}

#[test]
fn payment_keys_and_sources_match_python() {
    for (line, args, then) in table(MONEY, "key") {
        let got = said(pocket::payment_key(&object(at(&args, 0))));
        assert_eq!(written(&got), written(&then), "line {line}");
    }
    for (line, args, then) in table(MONEY, "source") {
        let got = said(pocket::source(text(at(&args, 0)), text(at(&args, 1))));
        assert_eq!(written(&got), written(&then), "line {line}");
    }
}

#[test]
fn an_export_says_the_import_of_each_payment() {
    for (line, args, then) in table(MONEY, "stamp") {
        let mut data = Object::new();
        let mut held = Object::new();
        held.insert("payments", at(&args, 0).clone());
        data.insert("outOfPocket", Value::Object(held));
        let mut got = records(&Value::Object(data));
        let imps: Vec<Option<i64>> = list(at(&args, 1)).iter().map(whole).collect();
        pocket::stamp(&mut got, &imps);
        let got = Value::Object(got.write());
        let got = field(field(&got, "outOfPocket"), "payments");
        assert_eq!(written(got), written(&then), "line {line}");
    }
}

#[test]
fn an_amount_no_sum_can_take_is_served_as_none() {
    for (line, args, then) in table(MONEY, "huge") {
        let mut got = records(at(&args, 0));
        pocket::no_huge_money(&mut got);
        assert_eq!(
            dumps(&Value::Object(got.write())),
            dumps(&then),
            "line {line}"
        );
    }
}

// ---------------------------------------------------------------- what was paid

/// The rows of one scenario of the table "oop"
fn scenario(held: &Value) -> Rows {
    let mut rows = Rows::default();
    for (id, mark) in (1..).zip(list(field(held, "marks"))) {
        rows.cost_marks.push(CostMarkRow {
            id,
            profile_id: 1,
            target: "".into(),
            target_key: text(at(mark, 0)).into(),
            value: at(mark, 1).clone(),
            created_by: None,
            at: 0,
        });
    }
    rows.cost_plans = sealed_rows!(CostPlanRow, field(held, "plans"));
    rows.cost_bills = sealed_rows!(CostBillRow, field(held, "bills"));
    for (id, target) in (1..).zip(list(field(held, "looked"))) {
        rows.look_marks.push(LookMarkRow {
            id,
            profile_id: 1,
            kind: "not_same_visit".into(),
            target: text(target).into(),
            value: Value::Object(Object::new()),
            created: 0,
            created_by: None,
        });
    }
    rows
}

/// What `pocket::annotate` makes of the records, the makers' pepper in use
fn annotated(
    data: &Value,
    rows: &Rows,
    imps: &[Option<i64>],
    work: &mut Work,
) -> Result<Value, LogicError> {
    let mut world = world(&case("server/made/person")).map_err(|_| LogicError::Taken)?;
    let mut pepper = [0; 32];
    for (byte, value) in pepper.iter_mut().zip(0..) {
        *byte = value;
    }
    world.pepper = Pepper::from_bytes(pepper);
    let mut held = records(data);
    pocket::annotate_within(&mut held, rows, imps, &rev, &world.ctx(), work)?;
    Ok(held.rest.get("oop").cloned().unwrap_or(Value::Null))
}

#[test]
fn payments_claims_and_bills_match_python() {
    for (line, args, then) in table(MONEY, "oop") {
        let held = at(&args, 0);
        let imps: Vec<Option<i64>> = list(field(held, "imps")).iter().map(whole).collect();
        let got = annotated(
            field(held, "data"),
            &scenario(held),
            &imps,
            &mut Work::default(),
        );
        assert_eq!(written(&got.unwrap()), written(&then), "line {line}");
    }
}

/// One claim of 40 owed by the person, its provider and day
fn one_claim(payments: &str) -> Value {
    let data = format!(
        r#"{{"events":[{{"id":1,"import":1,"kind":"claim","t":"2026-03-02","title":"Made Up Clinic"}}],
        "details":{{"1":{{"type":"claim","claimId":"C1"}}}},
        "costs":[{{"id":1,"d":"2026-03-02","prov":"Made Up Clinic","billed":100,"paid":60,"owe":40}}],
        "outOfPocket":{{"payments":[{payments}]}}}}"#
    );
    parsed(&data).unwrap_or(Value::Null)
}

#[test]
fn a_paid_share_is_not_counted_twice() {
    let payment = r#"{"d":"2026-03-05","amount":40,"payee":"Made Up Clinic"}"#;
    let data = one_claim(payment);
    let oop = annotated(&data, &Rows::default(), &[Some(1)], &mut Work::default()).unwrap();
    assert_eq!(
        field(at(field(&oop, "payments"), 0), "claim"),
        &Value::Int(Int::Small(1))
    );
    assert_eq!(
        field(at(field(&oop, "claims"), 0), "paid"),
        &Value::Float(40.0)
    );
    assert_eq!(
        field(at(field(&oop, "years"), 0), "outOfPocket"),
        &Value::Float(40.0)
    );
    // the same payment from two imports is one
    let twice = one_claim(&format!("{payment},{payment}"));
    let oop = annotated(
        &twice,
        &Rows::default(),
        &[Some(1), Some(2)],
        &mut Work::default(),
    )
    .unwrap();
    assert_eq!(
        field(at(field(&oop, "payments"), 1), "dup"),
        &Value::Int(Int::Small(0))
    );
    assert_eq!(
        field(at(field(&oop, "years"), 0), "outOfPocket"),
        &Value::Float(40.0)
    );
}

#[test]
fn a_payment_answered_no_claim_stays_so() {
    let data =
        one_claim(r#"{"d":"2026-03-05","amount":40,"payee":"Made Up Clinic","key":"made:1"}"#);
    let mut rows = Rows::default();
    rows.cost_marks.push(CostMarkRow {
        id: 1,
        profile_id: 1,
        target: "".into(),
        target_key: "made:1".into(),
        value: parsed(r#"{"claim":""}"#).unwrap(),
        created_by: None,
        at: 0,
    });
    let oop = annotated(&data, &rows, &[Some(1)], &mut Work::default()).unwrap();
    let payment = at(field(&oop, "payments"), 0);
    assert_eq!(field(payment, "claim"), &Value::Null);
    assert_eq!(field(payment, "noClaim"), &Value::Bool(true));
    assert_eq!(
        field(at(field(&oop, "claims"), 0), "paid"),
        &Value::Float(0.0)
    );
}

#[test]
fn the_work_of_matching_is_counted() {
    let payment = r#"{"d":"2026-03-05","amount":40,"payee":"Made Up Clinic"}"#;
    let data = one_claim(payment);
    let over = Err(LogicError::TooMuch(Limit::Costs));
    assert_eq!(
        annotated(&data, &Rows::default(), &[], &mut Work::new(0, 1 << 20)),
        over
    );
    assert_eq!(
        annotated(&data, &Rows::default(), &[], &mut Work::new(1 << 20, 0)),
        over
    );
    assert!(
        annotated(
            &data,
            &Rows::default(),
            &[],
            &mut Work::new(1 << 20, 1 << 20)
        )
        .is_ok()
    );
}

#[test]
fn records_with_nothing_to_count_get_nothing() {
    let data = parsed(r#"{"events":[],"oop":{"brought":1}}"#).unwrap();
    let got = annotated(&data, &Rows::default(), &[], &mut Work::default());
    assert_eq!(got, Ok(Value::Null));
}

// ---------------------------------------------------------------- limits and what indexes hold

/// `one`'s claim of the maker: its event, Costs row and details, found by the key "ev:<n>"
fn claim(n: usize, day: &str, provider: &str, owe: &str, billed: &str) -> [String; 3] {
    [
        format!(
            r#"{{"id":{n},"import":1,"kind":"claim","key":"ev:{n}","t":"{day}","title":"{provider} {n}"}}"#
        ),
        format!(
            r#"{{"id":{n},"d":"{day}","prov":"{provider}","billed":{billed},"paid":0,"owe":{owe},"ded":0,"status":"Paid","kind":"medical"}}"#
        ),
        format!(r#""{n}":{{"type":"claim"}}"#),
    ]
}

/// Records of claims and payments, as their texts
fn records_of(claims: &[[String; 3]], payments: &[String]) -> Value {
    let column = |at: usize| {
        let texts: Vec<&str> = claims
            .iter()
            .filter_map(|c| c.get(at))
            .map(String::as_str)
            .collect();
        texts.join(",")
    };
    let data = format!(
        r#"{{"imports":{{"1":{{"format":"manual"}},"2":{{"format":"payments-qif"}},"3":{{"format":"payments-qif"}}}},
        "events":[{}],"costs":[{}],"details":{{{}}},"outOfPocket":{{"payments":[{}]}}}}"#,
        column(0),
        column(1),
        column(2),
        payments.join(",")
    );
    parsed(&data).unwrap_or(Value::Null)
}

fn payment(day: &str, amount: &str, payee: &str, more: &str) -> String {
    format!(r#"{{"d":"{day}","amount":{amount},"payee":"{payee}"{more}}}"#)
}

/// Bills of these providers and amounts, as the maker stores them
fn bill_rows(bills: &[(&str, String)]) -> Rows {
    let mut rows = Rows::default();
    for (id, (provider, amount)) in (1..).zip(bills) {
        let body =
            format!(r#"{{"service":"2026-03-02","provider":"{provider}","amount":{amount}}}"#);
        rows.cost_bills.push(CostBillRow {
            id,
            profile_id: 1,
            body: parsed(&body).unwrap_or(Value::Null),
            created_by: None,
            created_name: "sam".into(),
            created: 1,
            changed_by: None,
            changed_name: None,
            changed: None,
        });
    }
    rows
}

/// A limit's case in the maker's short form, written out as `limit` writes it
fn written_out(spec: &Value) -> (Value, Rows, Vec<Option<i64>>) {
    let mut claims = Vec::new();
    for held in list(field(spec, "claims")) {
        for _ in 0..whole(at(held, 4)).unwrap_or_default() {
            claims.push(claim(
                claims.len() + 1,
                text(at(held, 0)),
                text(at(held, 1)),
                &written(at(held, 2)),
                &written(at(held, 3)),
            ));
        }
    }
    let (mut payments, mut imps) = (Vec::new(), Vec::new());
    for held in list(field(spec, "pays")) {
        for _ in 0..whole(at(held, 0)).unwrap_or_default() {
            let mut more = format!(r#","key":"p:{}""#, payments.len());
            if let Some(linked) = whole(at(held, 5)) {
                more += &format!(r#","claim":"ev:{linked}""#);
            }
            payments.push(payment(
                text(at(held, 1)),
                &written(at(held, 2)),
                text(at(held, 3)),
                &more,
            ));
            imps.push(whole(at(held, 4)));
        }
    }
    let bills: Vec<(&str, String)> = list(field(spec, "bills"))
        .iter()
        .map(|b| (text(at(b, 0)), written(at(b, 1))))
        .collect();
    (records_of(&claims, &payments), bill_rows(&bills), imps)
}

#[test]
fn each_limit_of_matching_is_where_0_4_2_has_it() {
    for (line, args, then) in table(MONEY, "limit") {
        let (data, rows, imps) = written_out(at(&args, 0));
        let oop = annotated(&data, &rows, &imps, &mut Work::default()).unwrap();
        let listed = |key: &str| list(field(&oop, key)).iter();
        let mut bills: Vec<(i64, Value)> = listed("bills")
            .map(|b| {
                (
                    whole(field(b, "id")).unwrap_or_default(),
                    field(b, "payments").clone(),
                )
            })
            .collect();
        bills.sort_by_key(|&(id, _)| id);
        let pair = |a: &Value, b: &Value| array([a.clone(), b.clone()]);
        let mut got = Object::new();
        let bills = bills
            .into_iter()
            .map(|(id, p)| array([Value::Int(Int::Small(id)), p]));
        got.insert("bills", array(bills));
        let claims = listed("claims").filter(|c| !list(field(c, "by")).is_empty());
        got.insert(
            "claims",
            array(claims.map(|c| pair(field(c, "id"), field(c, "by")))),
        );
        let dups = listed("payments").filter(|p| field(p, "dup") != &Value::Null);
        got.insert(
            "dups",
            array(dups.map(|p| pair(field(p, "i"), field(p, "dup")))),
        );
        assert_eq!(written(&Value::Object(got)), written(&then), "line {line}");
    }
}

#[test]
fn the_limits_are_these() {
    let mut work = Work::default();
    assert!(work.step(50_000_000).is_ok());
    assert!(work.step(1).is_err());
    assert!(work.copy(64 << 20).is_ok());
    assert!(work.copy(1).is_err());
    assert!(work.hold(256 << 20).is_ok());
    assert!(work.hold(1).is_err());
    work.release(1);
    assert!(work.hold(1).is_ok());
}

/// The smallest room for indexes the records can be annotated in
fn room(data: &Value, rows: &Rows, imps: &[Option<i64>]) -> u64 {
    least(|n| annotated(data, rows, imps, &mut Work::default().holding(bytes(n))).is_ok())
}

#[test]
fn what_each_index_holds_is_counted_before_it_is_built() {
    let day = "2026-03-02";
    let zorb = |n, owe| claim(n, day, "Zorb", owe, "40");
    let paid = |amount| payment("2026-03-04", amount, "Zorb", "");
    let none = Rows::default();

    // the claims by amount, day and word: two claims, each under its word and under any, 192 bytes a place
    let data = records_of(&[zorb(1, "40"), zorb(2, "40")], &[paid("40")]);
    assert_eq!(room(&data, &none, &[Some(1)]), 4 * 192);

    // with a bill: the claim's word among its provider's, 320 bytes, and under its two amounts at the same time
    let data = records_of(&[claim(1, day, "Zorb", "40", "90")], &[]);
    let bills = bill_rows(&[("Zorb", "55".to_owned())]);
    assert_eq!(room(&data, &bills, &[]), 320 + 4 * 192);

    // two payments that may add up to a share, each under its word, 256 bytes
    let data = records_of(&[zorb(1, "40")], &[paid("15"), paid("25")]);
    assert_eq!(room(&data, &none, &[Some(1), Some(1)]), 2 * 256);

    // three payments of one amount from three imports: three pairs that may be one payment, 128 bytes a pair
    let data = records_of(&[], &[paid("10"), paid("10"), paid("10")]);
    assert_eq!(room(&data, &none, &[Some(1), Some(2), Some(3)]), 3 * 128);

    // a share with three linked payments and a free one, asked for without one, two or three of them and again, 448
    // bytes an ask, and each ask under its amount at the same time
    let linked = |day| payment(day, "100", "Zorb", r#","claim":"ev:1""#);
    let payments = [
        linked("2026-03-03"),
        linked("2026-03-04"),
        linked("2026-03-05"),
        payment("2026-03-06", "7", "Quux", ""),
    ];
    let data = records_of(&[claim(1, day, "Zorb", "10000", "20000")], &payments);
    assert_eq!(room(&data, &none, &[Some(1); 4]), 4 * 448 + 8 * 192);
    // another provider's bill has the claims lined up first, and what that held is given back
    let other = bill_rows(&[("Vex", "55".to_owned())]);
    assert_eq!(room(&data, &other, &[Some(1); 4]), 4 * 448 + 8 * 192);
    // the claim's own bill is asked for too, as often as its share is
    let own = bill_rows(&[("Zorb", "20000".to_owned())]);
    assert_eq!(room(&data, &own, &[Some(1); 4]), 8 * 448 + 16 * 192);

    // the pairs are given back before the claim is indexed
    let data = records_of(&[zorb(1, "40")], &[paid("10"), paid("10"), paid("10")]);
    assert_eq!(room(&data, &none, &[Some(1), Some(2), Some(3)]), 3 * 128);
}

#[test]
fn a_claims_status_is_counted_once_by_its_length() {
    let steps = |status: &str, bills: usize| {
        let mut claim = claim(1, "2026-03-02", "Zorb", "40", "90");
        claim[1] = claim[1].replacen("Paid", status, 1);
        let data = records_of(&[claim], &[]);
        let rows = bill_rows(&vec![("Zorb", "55".to_owned()); bills]);
        least(|n| annotated(&data, &rows, &[], &mut Work::new(n, 1 << 20)).is_ok())
    };
    let long = "x".repeat(6400);
    assert_eq!(steps(&long, 1) - steps("x", 1), 100);
    assert_eq!(steps(&long, 3) - steps("x", 3), 100);
}

/// `count` claims of a day, each provider of `words` words, and one payment for the first
fn many_claims(count: usize, words: usize) -> Value {
    let claims: Vec<[String; 3]> = (1..=count)
        .map(|n| {
            let named: Vec<String> = (0..words).map(|w| format!("w{}x{w:02}", n % 50)).collect();
            claim(n, "2026-03-02", &named.join(" "), "40", "90")
        })
        .collect();
    let payee: Vec<String> = (0..words).map(|w| format!("w1x{w:02}")).collect();
    let payments = [payment("2026-03-04", "40", &payee.join(" "), "")];
    records_of(&claims, &payments)
}

#[test]
fn twenty_thousand_claims_are_matched_and_too_many_words_are_refused() {
    let bills = bill_rows(&[("w1x00 w1x01 w1x02", "90".to_owned())]);
    let got = annotated(
        &many_claims(20_000, 4),
        &bills,
        &[Some(1)],
        &mut Work::default(),
    );
    assert!(got.is_ok());
    let got = annotated(
        &many_claims(50_000, 32),
        &Rows::default(),
        &[Some(1)],
        &mut Work::default(),
    );
    assert_eq!(got.unwrap_err(), LogicError::TooMuch(Limit::Costs));
}

// ---------------------------------------------------------------- appeals

fn appeal_rows(held: &Value) -> Vec<ClaimAppealRow> {
    sealed_rows!(ClaimAppealRow, held)
}

#[test]
fn appeals_match_python() {
    for (line, args, then) in table(TAX, "appeals") {
        let held = at(&args, 0);
        let costed: BTreeSet<i64> = list(field(held, "costed"))
            .iter()
            .filter_map(whole)
            .collect();
        let mut got = records(field(held, "data"));
        appeals::annotate(&mut got, &appeal_rows(field(held, "rows")), &costed, &rev);
        let who = appeals::providers(&got)
            .into_iter()
            .map(|(id, who)| array([Value::Int(Int::Small(id)), said(who.as_ref())]));
        let mut who: Vec<Value> = who.collect();
        let mut theirs = list(at(&then, 1)).to_vec();
        who.sort_by_key(written);
        theirs.sort_by_key(written);
        let shown = got.rest.get("appeals").cloned().unwrap_or(Value::Null);
        assert_eq!(written(&shown), written(at(&then, 0)), "line {line}");
        assert_eq!(who, theirs, "line {line}");
    }
}

#[test]
fn due_dates_match_python() {
    for (line, args, then) in table(TAX, "due") {
        let body = object(at(&args, 0));
        let next = appeals::next_level(&body).map_or(Value::Null, said);
        let got = array([appeals::due(&body).unwrap_or(Value::Null), next]);
        assert_eq!(written(&got), written(&then), "line {line}");
    }
}

#[test]
fn an_appeal_that_cannot_be_read_is_listed_with_no_date() {
    let odd = [
        r#"{"rule":"aca","level":"internal","status":"drafting","denied":"soon"}"#,
        r#"{"rule":"aca","level":"internal","status":"sent","filed":"soon","care":"after"}"#,
        r#"{"rule":"aca","level":"x","status":"decided","outcome":"upheld"}"#,
        r#"{"rule":5,"level":null,"status":[]}"#,
        "7",
    ];
    let odd = odd.map(|body| {
        let row = [Value::Int(Int::Small(1)), parsed(body).unwrap()];
        array(row)
    });
    let mut got = Records::default();
    appeals::annotate(&mut got, &appeal_rows(&array(odd)), &BTreeSet::new(), &rev);
    let shown = list(got.rest.get("appeals").unwrap());
    assert_eq!(shown.len(), 5);
    for appeal in shown {
        assert_eq!(field(appeal, "due"), &Value::Null);
        assert_eq!(field(appeal, "claim"), &Value::Null);
    }
}

#[test]
fn appeals_of_one_claim_share_its_provider() {
    let mut data =
        records(&parsed(r#"{"oop":{"bills":[{"id":1,"provider":"Made Up"}]}}"#).unwrap());
    let provider = "Made Up ".repeat(20_000);
    data.costs
        .push(parsed(&format!(r#"{{"id":7,"prov":"{provider}"}}"#)).unwrap());
    let mut appeals = vec![Value::Null; 500];
    for (id, held) in (1..).zip(&mut appeals) {
        let of = if id % 2 == 0 {
            r#""claim":7"#
        } else {
            r#""of":"bill","bill":1"#
        };
        *held = parsed(&format!(r#"{{"id":{id},{of}}}"#)).unwrap();
    }
    data.rest.insert("appeals", Value::Array(appeals));
    let who = appeals::providers(&data);
    assert_eq!(who.len(), 500);
    // the claim's text once for all its appeals, and the bill's
    let held: BTreeSet<*const u8> = who.values().map(|w| w.as_ptr()).collect();
    assert_eq!(held.len(), 2);
}

// ---------------------------------------------------------------- insurance

#[test]
fn cards_match_python() {
    for (line, args, then) in table(TAX, "cards") {
        let rows = Rows {
            insurance_plans: insurance_rows(at(&args, 0)),
            ..Rows::default()
        };
        let today = Date::parse(text(at(&args, 1))).unwrap();
        let listed = insurance::listing(&rows, &rev);
        let listed = array(listed.into_iter().map(Value::Object));
        assert_eq!(written(&listed), written(at(&then, 0)), "line {line}");
        let lines = insurance::card_lines(&rows, today, &mut Work::default()).unwrap();
        assert_eq!(written(&array(lines)), written(at(&then, 1)), "line {line}");
    }
}

#[test]
fn suggestions_match_python() {
    for (line, args, then) in table(TAX, "suggested") {
        let rows = Rows {
            insurance_plans: insurance_rows(at(&args, 1)),
            ..Rows::default()
        };
        let years: Vec<Object> = list(at(&args, 2)).iter().map(object).collect();
        let plans = insurance::listing(&rows, &rev);
        let got =
            insurance::from_records(&records(at(&args, 0)), &plans, &years, &mut Work::default());
        assert_eq!(written(&got.unwrap()), written(&then), "line {line}");
    }
}

#[test]
fn a_shared_plan_says_what_its_card_says() {
    let plan = object(
        &parsed(
            r#"{"id":3,"name":"Made Up","member":"M1","group":"","payers":["x"],"card":["kind"],
            "phones":[{"label":"Help","number":"1","other":2}],"front":{"type":"png"},"back":null}"#,
        )
        .unwrap(),
    );
    let got = written(&insurance::shared(&plan));
    assert_eq!(
        got,
        r#"{"id":3,"name":"Made Up","member":"M1","group":"","phones":[{"label":"Help","number":"1"}],"kind":null,"order":null,"holder":null,"relation":null,"start":null,"end":null,"rxbin":null,"rxpcn":null,"rxgroup":null,"payer":null,"website":null,"front":true,"back":false}"#
    );
}

#[test]
fn what_a_card_repeats_is_counted() {
    let row = format!(
        r#"[[1,{{"name":"Made Up","holder":"{}","card":[{}]}},"sam",0,null,null]]"#,
        "h".repeat(1000),
        ["\"holder\""; 100].join(",")
    );
    let rows = Rows {
        insurance_plans: insurance_rows(&parsed(&row).unwrap()),
        ..Rows::default()
    };
    let today = Date::parse("2026-11-15").unwrap();
    let got = insurance::card_lines(&rows, today, &mut Work::new(1000, 50_000));
    assert_eq!(got.unwrap_err(), LogicError::TooMuch(Limit::Costs));
}

// ---------------------------------------------------------------- the tax year

/// Says a document's file is there where the maker said so
fn documents(held: &Value) -> (Rows, Folder) {
    let mut rows = Rows::default();
    let mut there = BTreeMap::new();
    for document in list(held) {
        let path = text(at(document, 1));
        rows.documents.push(DocumentRow {
            id: text(at(document, 0)).into(),
            profile_id: 1,
            path: path.into(),
            ext: text(at(document, 2)).into(),
            import_id: None,
            sha: None,
            rules_run: 0,
        });
        if at(document, 3) == &Value::Bool(true) {
            there.insert(path.to_owned(), Vec::new());
        }
    }
    let folder = Folder {
        held: there,
        profile: 1,
    };
    (rows, folder)
}

/// The content of each page of a PDF: its packed streams that draw text
fn pages(pdf: &[u8]) -> Vec<String> {
    let mark = b"/Filter /FlateDecode >>\nstream\n";
    let mut out = Vec::new();
    for at in 0..pdf.len() {
        let Some(packed) = pdf.get(at..).and_then(|rest| rest.strip_prefix(mark)) else {
            continue;
        };
        let mut content = Vec::new();
        let read = ZlibDecoder::new(packed).read_to_end(&mut content);
        if read.is_ok() && content.starts_with(b"BT ") {
            out.push(content.iter().map(|&b| char::from(b)).collect());
        }
    }
    out
}

#[test]
fn tax_reports_match_python() {
    for (line, args, then) in table(TAX, "report") {
        let held = at(&args, 0);
        let data = records(field(held, "data"));
        let (rows, folder) = documents(field(held, "documents"));
        let year = i32::try_from(whole(field(held, "year")).unwrap()).unwrap();
        let start = u8::try_from(whole(field(held, "start")).unwrap()).unwrap();
        let plan = tax::plan(&data, &rows, &folder, year, start).unwrap();
        assert_eq!(
            written(&tax::preview(&plan)),
            written(at(&then, 0)),
            "line {line}"
        );
        let years = tax::years(&data, start);
        let years = array(years.into_iter().map(|y| Value::Int(Int::Small(y.into()))));
        assert_eq!(&years, at(&then, 1), "line {line}");
        assert_eq!(
            String::from_utf8(tax::csv(&plan)).unwrap(),
            text(at(&then, 2)),
            "line {line}"
        );
        let pdf = tax::pdf(&plan).unwrap();
        let theirs: Vec<&str> = list(at(&then, 3)).iter().map(text).collect();
        assert_eq!(pages(&pdf), theirs, "line {line}");
    }
}

#[test]
fn a_year_no_calendar_has_is_refused() {
    let (data, rows, folder) = (
        Records::default(),
        Rows::default(),
        documents(&Value::Null).1,
    );
    for (year, start) in [
        (0, 1),
        (10000, 1),
        (9999, 2),
        (-1, 1),
        (2026, 0),
        (2026, 13),
    ] {
        let got = tax::plan(&data, &rows, &folder, year, start);
        assert!(matches!(got, Err(LogicError::Refused(_))), "{year} {start}");
    }
    let last = tax::plan(&data, &rows, &folder, 9999, 1).unwrap();
    assert_eq!(
        (last.from.as_str(), last.to.as_str()),
        ("9999-01-01", "9999-12-31")
    );
}

// ---------------------------------------------------------------- what is counted

/// The smallest limit under which `fits` says the work was done
fn least(fits: impl Fn(u64) -> bool) -> u64 {
    // doubled until it fits, then halved in on
    let (mut low, mut high) = (0, 1);
    while !fits(high) && high < MANY {
        (low, high) = (high + 1, high * 2);
    }
    while low < high {
        let mid = u64::midpoint(low, high);
        if fits(mid) {
            high = mid;
        } else {
            low = mid + 1;
        }
    }
    low
}

const MANY: u64 = 1 << 30;

fn bytes(n: u64) -> usize {
    usize::try_from(n).unwrap_or(usize::MAX)
}

/// The steps and the bytes `call` takes of its work
fn taken(call: impl Fn(&mut Work) -> bool) -> (u64, u64) {
    let steps = least(|n| call(&mut Work::new(n, bytes(MANY))));
    let copied = least(|n| call(&mut Work::new(MANY, bytes(n))));
    (steps, copied)
}

/// The bytes of copies of so many values, with so many bytes of text
fn copies(values: usize, text: usize) -> u64 {
    u64::try_from(values * size_of::<Value>() + text).unwrap_or(u64::MAX)
}

fn added(sum: (u64, u64), more: (u64, u64)) -> (u64, u64) {
    (sum.0 + more.0, sum.1 + more.1)
}

#[test]
fn every_step_and_copy_of_what_was_paid_is_counted() {
    // a copy is counted by the size of its values, which differs between machines
    let (mut sum, mut listed) = ((0, 0), 0);
    for (_, args, then) in table(MONEY, "oop") {
        let held = at(&args, 0);
        let imps: Vec<Option<i64>> = list(field(held, "imps")).iter().map(whole).collect();
        let (data, rows) = (field(held, "data"), scenario(held));
        let more = taken(|work| annotated(data, &rows, &imps, work).is_ok());
        sum = added(sum, more);
        let claims = list(field(&then, "claims")).iter();
        listed += claims.map(|c| list(field(c, "by")).len()).sum::<usize>();
    }
    assert_eq!(sum, (37_305, copies(listed + 5_603, 56_609)));
}

#[test]
fn every_step_and_copy_of_cards_suggestions_and_reports_is_counted() {
    let mut cards = (0, 0);
    for (_, args, _) in table(TAX, "cards") {
        let rows = Rows {
            insurance_plans: insurance_rows(at(&args, 0)),
            ..Rows::default()
        };
        let today = Date::parse(text(at(&args, 1))).unwrap();
        let more = taken(|work| insurance::card_lines(&rows, today, work).is_ok());
        cards = added(cards, more);
    }
    let mut suggested = (0, 0);
    for (_, args, _) in table(TAX, "suggested") {
        let rows = Rows {
            insurance_plans: insurance_rows(at(&args, 1)),
            ..Rows::default()
        };
        let years: Vec<Object> = list(at(&args, 2)).iter().map(object).collect();
        let (data, plans) = (records(at(&args, 0)), insurance::listing(&rows, &rev));
        let more = taken(|work| insurance::from_records(&data, &plans, &years, work).is_ok());
        suggested = added(suggested, more);
    }
    let mut reports = (0, 0);
    for (_, args, _) in table(TAX, "report") {
        let held = at(&args, 0);
        let data = records(field(held, "data"));
        let (rows, folder) = documents(field(held, "documents"));
        let year = i32::try_from(whole(field(held, "year")).unwrap()).unwrap();
        let start = u8::try_from(whole(field(held, "start")).unwrap()).unwrap();
        let more = taken(|work| tax::plan_within(&data, &rows, &folder, year, start, work).is_ok());
        reports = added(reports, more);
    }
    assert_eq!(
        (cards, suggested, reports),
        ((0, copies(1_791, 9_937)), (621, 15_148), (320, 390))
    );
}

// ---------------------------------------------------------------- damaged values

/// `value` once for each place in it and each odd value, that one put there
fn damaged(value: &Value, odd: &[Value], out: &mut Vec<Value>) {
    out.extend(odd.iter().cloned());
    match value {
        Value::Array(items) => {
            for (at, item) in items.iter().enumerate() {
                let mut inside = Vec::new();
                damaged(item, odd, &mut inside);
                for changed in inside {
                    let mut items = items.clone();
                    if let Some(held) = items.get_mut(at) {
                        *held = changed;
                    }
                    out.push(Value::Array(items));
                }
            }
        }
        Value::Object(map) => {
            for (key, item) in map.iter() {
                let mut inside = Vec::new();
                damaged(item, odd, &mut inside);
                for changed in inside {
                    let mut map = map.clone();
                    map.insert(key.as_str().to_owned(), changed);
                    out.push(Value::Object(map));
                }
            }
        }
        _ => {}
    }
}

/// Each function over the first rows of its table with one value at a time damaged. What it answers is its own: none of
/// them stops the program.
#[test]
fn a_damaged_value_is_taken() {
    let past = format!("1{}", "0".repeat(400));
    let odd = [
        "null",
        "true",
        "-1",
        "9223372036854775807",
        "1e308",
        "NaN",
        past.as_str(),
        r#""""#,
        r#""9999-12-31""#,
        r#""0001-01-01""#,
        "[]",
        r#"{"x":1}"#,
    ]
    .map(|text| parsed(text).unwrap());
    let changed = |name: &str, table_text: &str| {
        let mut out = Vec::new();
        for (_, args, _) in table(table_text, name).into_iter().take(3) {
            damaged(&args, &odd, &mut out);
        }
        out
    };
    for args in changed("oop", MONEY) {
        let held = at(&args, 0);
        let imps: Vec<Option<i64>> = list(field(held, "imps")).iter().map(whole).collect();
        let got = annotated(
            field(held, "data"),
            &scenario(held),
            &imps,
            &mut Work::default(),
        );
        assert!(got.is_ok());
    }
    for args in changed("appeals", TAX) {
        let held = at(&args, 0);
        let mut got = records(field(held, "data"));
        appeals::annotate(
            &mut got,
            &appeal_rows(field(held, "rows")),
            &BTreeSet::new(),
            &rev,
        );
        let _ = appeals::providers(&got);
    }
    let today = Date::parse("2026-11-15").unwrap();
    for args in changed("cards", TAX) {
        let rows = Rows {
            insurance_plans: insurance_rows(at(&args, 0)),
            ..Rows::default()
        };
        assert!(insurance::card_lines(&rows, today, &mut Work::default()).is_ok());
        for plan in insurance::listing(&rows, &rev) {
            let _ = insurance::shared(&plan);
        }
    }
    for args in changed("suggested", TAX) {
        let rows = Rows {
            insurance_plans: insurance_rows(at(&args, 1)),
            ..Rows::default()
        };
        let years: Vec<Object> = list(at(&args, 2)).iter().map(object).collect();
        let plans = insurance::listing(&rows, &rev);
        let data = records(at(&args, 0));
        assert!(insurance::from_records(&data, &plans, &years, &mut Work::default()).is_ok());
    }
    for args in changed("report", TAX) {
        let held = at(&args, 0);
        let data = records(field(held, "data"));
        let (rows, folder) = documents(field(held, "documents"));
        let _ = tax::years(&data, 4);
        let plan = tax::plan(&data, &rows, &folder, 2026, 4).unwrap();
        let _ = (tax::csv(&plan), tax::preview(&plan));
        assert!(tax::pdf(&plan).is_ok());
    }
}

// ---------------------------------------------------------------- the recordings

/// Each case's records before and after the step that says what was paid
#[test]
fn costs_as_recorded() {
    let (mut compared, mut paid) = (0, 0);
    for case in cases("steps").unwrap() {
        let held = case.value("steps").unwrap();
        if held == Value::Null || is_summarised(&held) || object(&held).get("costs").is_none() {
            continue;
        }
        let Some(rows) = rows(&case).unwrap() else {
            continue;
        };
        let world = world(&case).unwrap();
        let before = steps::before(&held, "costs");
        let after = steps::after(&held, "costs");
        let imps: Vec<Option<i64>> = before
            .get("payImps")
            .map_or(Vec::new(), |v| list(v).iter().map(whole).collect());
        let mut got = Records::read(before.clone(), &mut Unread::default());
        // the recorded versions are random values: ours are renamed to them below
        let rev = |_: records::error::Table, id: i64| format!("rev-{id}");
        pocket::annotate(&mut got, &rows, &imps, &rev, &world.ctx()).unwrap();
        pocket::no_huge_money(&mut got);
        let got = got.write();
        for key in ["oop", "costs", "outOfPocket", "details"] {
            let (got, then) = (got.get(key).cloned(), after.get(key).cloned());
            assert_eq!(
                got.map(|v| dumps(&unversioned(&v))),
                then.map(|v| dumps(&unversioned(&v))),
                "{} {key}",
                case.id
            );
        }
        compared += 1;
        paid += usize::from(
            !list(field(after.get("oop").unwrap_or(&Value::Null), "payments")).is_empty(),
        );
    }
    assert!(compared > 60 && paid > 3, "{compared} {paid}");
}

/// A value with each row's version left out: a hash of the sealed row, which the rows read don't hold
fn unversioned(value: &Value) -> Value {
    match value {
        Value::Object(map) => {
            let kept = map.iter().filter(|(key, _)| key.as_str() != "rev");
            Value::Object(
                kept.map(|(k, v)| (k.as_str().to_owned(), unversioned(v)))
                    .collect(),
            )
        }
        Value::Array(items) => array(items.iter().map(unversioned)),
        other => other.clone(),
    }
}

#[test]
fn appeals_as_recorded() {
    let (mut compared, mut appealed) = (0, 0);
    for case in cases("steps").unwrap() {
        let held = case.value("steps").unwrap();
        if held == Value::Null || is_summarised(&held) || object(&held).get("appeals").is_none() {
            continue;
        }
        let Some(rows) = rows(&case).unwrap() else {
            continue;
        };
        let before = steps::before(&held, "appeals");
        let after = steps::after(&held, "appeals");
        let bodies = rows.bodies().unwrap();
        let costed: BTreeSet<i64> = rows
            .events
            .iter()
            .zip(&bodies.events)
            .filter(|(_, body)| body.cost.is_some())
            .map(|(event, _)| event.id)
            .collect();
        let mut got = Records::read(before, &mut Unread::default());
        appeals::annotate(&mut got, &rows.claim_appeals, &costed, &|_, id| {
            format!("rev-{id}")
        });
        let got = got.write();
        assert_eq!(
            got.get("appeals").map(|v| dumps(&unversioned(v))),
            after.get("appeals").map(|v| dumps(&unversioned(v))),
            "{}",
            case.id
        );
        compared += 1;
        appealed += usize::from(after.get("appeals").is_some());
    }
    assert!(compared > 60 && appealed > 0, "{compared} {appealed}");
}

/// The records a case's later layers were made from
fn assembled(case: &Case) -> Option<Records> {
    let value = case.value("assembled").ok()?;
    (!is_summarised(&value) && value != Value::Null).then(|| records(&value))
}

#[test]
fn plan_years_as_recorded() {
    let mut compared = 0;
    for case in cases("plans").unwrap() {
        let (Some(rows), Some(data)) = (rows(&case).unwrap(), assembled(&case)) else {
            continue;
        };
        let kept = plans::kept(&rows, &rev);
        let years = plans::years(&data, &kept, &[], &mut Work::default()).unwrap();
        let got = if kept.is_empty() && years.is_empty() {
            Value::Null
        } else {
            let mut out = Object::new();
            out.insert("plans", array(kept.into_iter().map(Value::Object)));
            out.insert("years", Value::Array(years));
            Value::Object(out)
        };
        let then = case.value("plans").unwrap();
        if is_summarised(&then) {
            continue;
        }
        assert_eq!(
            dumps(&unversioned(&got)),
            dumps(&unversioned(&then)),
            "{}",
            case.id
        );
        compared += 1;
    }
    assert!(compared > 20, "{compared}");
}

#[test]
fn tax_reports_as_recorded() {
    let mut compared = 0;
    for case in cases("tax").unwrap() {
        let Some(data) = assembled(&case) else {
            continue;
        };
        let then = case.value("tax").unwrap();
        if is_summarised(&then) {
            continue;
        }
        // a case whose rows are hashes has no receipt: its report says so
        let (rows, folder) = match rows(&case).unwrap() {
            Some(rows) => (rows, files(&case).unwrap()),
            None => (Rows::default(), documents(&Value::Null).1),
        };
        if then == Value::Null {
            assert!(tax::years(&data, 1).is_empty(), "{}", case.id);
            continue;
        }
        for said_of in list(field(&then, "years")) {
            let preview = field(said_of, "preview");
            let year = i32::try_from(whole(field(preview, "year")).unwrap()).unwrap();
            let start = u8::try_from(whole(field(preview, "start")).unwrap()).unwrap();
            let years = tax::years(&data, start);
            assert!(years.contains(&year), "{}", case.id);
            assert_eq!(
                years.len(),
                list(field(&then, "years")).len(),
                "{}",
                case.id
            );
            let plan = tax::plan(&data, &rows, &folder, year, start).unwrap();
            assert_eq!(dumps(&tax::preview(&plan)), dumps(preview), "{}", case.id);
            assert_eq!(
                said(tax::filename(&plan)),
                field(said_of, "filename").clone(),
                "{}",
                case.id
            );
            let entries = list(field(field(said_of, "zip"), "entries"));
            let names: Vec<&str> = entries.iter().map(|e| text(at(e, 0))).collect();
            let receipts = plan
                .rows
                .iter()
                .map(|r| r.file.as_str())
                .filter(|f| !f.is_empty());
            let ours: Vec<&str> = ["summary.pdf", "payments.csv"]
                .into_iter()
                .chain(receipts)
                .collect();
            assert_eq!(ours, names, "{}", case.id);
            let csv = String::from_utf8(tax::csv(&plan)).unwrap();
            let theirs = entries.get(1).map(|e| text(at(e, 1))).unwrap_or_default();
            assert_eq!(csv, theirs, "{}", case.id);
            let pdf = entries.first().map(|e| field(at(e, 1), "pdf")).unwrap();
            let theirs: Vec<&str> = list(field(pdf, "pages"))
                .iter()
                .flat_map(|page| list(field(page, "content")).iter().map(text))
                .collect();
            assert_eq!(pages(&tax::pdf(&plan).unwrap()), theirs, "{}", case.id);
            compared += 1;
        }
    }
    assert!(compared > 20, "{compared}");
}

//! Source keys of imported records: what each importer files a record under, so that the same file read again finds
//! it. A key is stored with the record and with what people corrected, so one that differs from Python's by anything
//! doubles records or detaches corrections. Each is held to a table the server's own code writes.
//!
//! The three rules of the hash keys differ (an absent field is `none` to one and empty to another), so each importer
//! takes its own. Which key a record gets (its own id, else an identifier, else a hash) is the importer's to say: an
//! id builder gives None where Python, finding no id there, goes on to the next form.
//!
//! A lone surrogate in a JSON file reads as U+FFFD ([`pycompat::json::Read::mended`]). A caller doesn't refuse the
//! file for it: Python reads it too, and fails only where a hash takes such a text itself. Where the surrogate is
//! inside a list or an object that a hash takes, Python hashes its escape and the key here differs (DIFFERENCES).
//!
//! The decoded account key of [`ofx_account`] is cleared; what the hashing copies of it on the stack can't be.

use std::borrow::{Borrow, Cow};
use std::collections::{HashMap, HashSet};
use std::fmt;
use std::io::{self, Read};

use hmac::{Hmac, KeyInit, Mac};
use pycompat::float_repr;
use pycompat::json::{Int, Value, py_str};
use pycompat::number::{format_fixed, format_g};
use pycompat::text::{first, is_space, join_words, lower, strip};
use pycompat::unicode::{Major, decimal, major};
use sha2::{Digest, Sha256};
use zeroize::Zeroizing;

/// One field of a hash key, as the importer has it
#[derive(Clone, Copy)]
pub enum Field<'a> {
    Null,
    Text(&'a str),
    Json(&'a Value),
}

/// Why no key was made: Python refuses the same input. It holds nothing of it.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum KeyError {
    /// A payment that is no object
    NotAPayment,
    /// A claim number that is a list or an object
    Unhashable,
}

impl fmt::Display for KeyError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(f, "no key: {self:?}")
    }
}

impl std::error::Error for KeyError {}

/// How a series key's `|name` is written
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Suffix {
    /// As it is (CSV, C-CDA)
    NameAsIs,
    /// `name.strip().lower()` (FHIR, Epic)
    NameLower,
}

// ---------------------------------------------------------------- hash keys

/// Python's `str(f)`
fn said<'a>(f: &Field<'a>) -> Cow<'a, str> {
    match f {
        Field::Null => Cow::Borrowed("None"),
        Field::Text(s) => Cow::Borrowed(s),
        Field::Json(v) => Cow::Owned(py_str(v)),
    }
}

/// Whether Python takes the value for false
fn falsy(v: &Value) -> bool {
    match v {
        Value::Null => true,
        Value::Bool(b) => !b,
        Value::Int(n) => *n == Int::Small(0),
        Value::Float(x) | Value::Decimal(x, _) => *x == 0.0,
        Value::Str(s) => s.is_empty(),
        Value::Array(items) => items.is_empty(),
        Value::Object(map) => map.is_empty(),
    }
}

/// `f or ""`
fn or_empty<'a>(f: &Field<'a>) -> Field<'a> {
    match f {
        Field::Null => Field::Text(""),
        Field::Json(v) if falsy(v) => Field::Text(""),
        other => *other,
    }
}

/// `str(f).strip().lower()`
fn stripped(f: &Field) -> String {
    lower(strip(&said(f)))
}

/// The first 16 hex digits of the SHA-256 of the parts joined by U+001F
fn digest<S: Borrow<str>>(parts: &[S]) -> String {
    let mut hash = Sha256::new();
    for (at, part) in parts.iter().enumerate() {
        if at > 0 {
            hash.update(b"\x1f");
        }
        hash.update(part.borrow().as_bytes());
    }
    short_hex(&hash.finalize())
}

fn hex(bytes: impl IntoIterator<Item = u8>) -> String {
    bytes
        .into_iter()
        .map(|byte| format!("{byte:02x}"))
        .collect()
}

/// 16 hex digits
fn short_hex(bytes: &[u8]) -> String {
    hex(bytes.iter().copied().take(8))
}

fn digest_a(fields: &[Field]) -> String {
    digest(&fields.iter().map(stripped).collect::<Vec<_>>())
}

fn hashed(name: &str, digest: &str) -> String {
    format!("{name}:h:{digest}")
}

/// Rule A, `str(f).strip().lower()`: FHIR, the claims and payments files, PDF labs, the demo
pub fn hash_a(name: &str, fields: &[Field]) -> String {
    hashed(name, &digest_a(fields))
}

/// Rule B, `str(f or "").strip().lower()`: CareSpace
pub fn hash_b(name: &str, fields: &[Field]) -> String {
    let parts: Vec<String> = fields.iter().map(|f| stripped(&or_empty(f))).collect();
    hashed(name, &digest(&parts))
}

/// Rule C, `" ".join(str(f if f is not None else "").split()).lower()`: C-CDA, Epic, hand entry, costs
pub fn hash_c(name: &str, fields: &[Field]) -> String {
    let parts: Vec<String> = fields
        .iter()
        .map(|f| match f {
            Field::Null | Field::Json(Value::Null) => String::new(),
            other => lower(&join_words(&said(other))),
        })
        .collect();
    hashed(name, &digest(&parts))
}

/// A CSV result's key: the day as it is, the test by rule C, the value and unit only stripped
pub fn csv_key(day: &str, test: &str, reported: &str, unit: &str) -> String {
    let test = lower(&join_words(test));
    hashed("csv", &digest(&[day, &test, strip(reported), strip(unit)]))
}

/// The key of a record typed in by hand
pub fn manual_key(fields: &[Field]) -> String {
    hash_c("manual", fields)
}

/// `str(t or "")[:most]`, then rule A with the kind and title
fn content(kind: &Field, t: &Field, title: &Field, most: usize) -> String {
    let t = said(&or_empty(t));
    digest_a(&[*kind, Field::Text(first(&t, most)), *title])
}

/// The key a record without a source key is found by: its kind, minute and title
pub fn build_key(kind: &Field, t: &Field, title: &Field) -> String {
    format!("build:h:{}", content(kind, t, title, 16))
}

/// As [`build_key`], by the day alone
pub fn build_day_key(kind: &Field, day: &Field, title: &Field) -> String {
    format!("build:d:{}", content(kind, day, title, 10))
}

/// The key of a remembered change of category
pub fn rule_key(source: &Field, kind: &Field, title: &Field) -> String {
    format!("rule:{}", digest_a(&[*source, *kind, *title]))
}

// ---------------------------------------------------------------- payments

/// A text from a payments file as its key has it: no control, format, direction or unassigned character, runs of
/// spaces one space, at most `most` characters
pub fn payment_text(text: &str, most: usize) -> String {
    let kept: String = text
        .chars()
        .filter_map(|c| {
            if is_space(c) {
                Some(' ')
            } else {
                (major(c) != Major::C).then_some(c)
            }
        })
        .collect();
    first(&join_words(&kept), most).to_owned()
}

/// `f"{amount:.2f}"` of a number; None for what is no number, which the key takes as it is
fn money(amount: &Value) -> Option<String> {
    let x = match amount {
        Value::Bool(b) => f64::from(u8::from(*b)),
        Value::Float(x) | Value::Decimal(x, _) => *x,
        Value::Int(_) => {
            // the digits read as the nearest float, as Python turns a whole number into one
            match py_str(amount).parse::<f64>() {
                Ok(x) if x.is_finite() => x,
                _ => return Some("too large".to_owned()),
            }
        }
        _ => return None,
    };
    Some(format_fixed(x, 2))
}

/// A payment's own key if it isn't blank; else a hash, by rule C, of its date, payee, amount, account and memo
pub fn payment_key(p: &Value) -> Result<String, KeyError> {
    let Value::Object(p) = p else {
        return Err(KeyError::NotAPayment);
    };
    if let Some(Value::Str(key)) = p.get("key")
        && !strip(key).is_empty()
    {
        return Ok(key.clone());
    }
    let of = |name: &str| p.get(name).map_or(Field::Null, Field::Json);
    let amount = p.get("amount").and_then(money);
    let amount = amount.as_deref().map_or_else(|| of("amount"), Field::Text);
    Ok(hash_c(
        "pay",
        &[of("d"), of("payee"), amount, of("account"), of("memo")],
    ))
}

/// An account's lookup: 16 hex digits of the HMAC of its bank and account ids under the profile's account key, which
/// is 64 lower-case hex digits. None for any other key: that is no failure, as Python imports the file all the same,
/// with no lookup, and keys its rows by their content.
pub fn ofx_account(account_key: &str, bank: &str, account: &str) -> Option<String> {
    let digit = |b: u8| match b {
        b'0'..=b'9' => Some(b - b'0'),
        b'a'..=b'f' => Some(b - b'a' + 10),
        _ => None,
    };
    if account_key.len() != 64 {
        return None;
    }
    // its size is known, so it is never moved and left behind
    let mut key = Zeroizing::new(Vec::with_capacity(32));
    for pair in account_key.as_bytes().chunks(2) {
        let byte = match pair {
            [high, low] => digit(*high).zip(digit(*low)),
            _ => None,
        };
        let (high, low) = byte?;
        key.push(high << 4 | low);
    }
    let Ok(mut mac) = Hmac::<Sha256>::new_from_slice(&key) else {
        return None;
    };
    mac.update(bank.as_bytes());
    mac.update(b"\x1f");
    mac.update(account.as_bytes());
    Some(short_hex(&mac.finalize().into_bytes()))
}

// ---------------------------------------------------------------- one key a record, within a file

/// The same row of a payments file again gets `:2`, `:3`, in the file's order
#[derive(Default)]
pub struct Repeats {
    seen: HashMap<String, u64>,
}

impl Repeats {
    pub fn next(&mut self, base: String) -> String {
        let count = self.seen.entry(base.clone()).or_insert(0);
        *count += 1;
        if *count == 1 {
            base
        } else {
            format!("{base}:{count}")
        }
    }
}

/// Keys that no two records share
#[derive(Default)]
pub struct Unique {
    used: HashSet<String>,
    /// The last number each key was given: those up to it are all used, so a file of one record over and over is not
    /// counted from 1 each time
    numbered: HashMap<String, u64>,
}

impl Unique {
    /// A key a record saved before has
    pub fn hold(&mut self, key: String) {
        self.used.insert(key);
    }

    /// `key`; if taken, `hash` where there is one (C-CDA and Epic: the content hash); if that is taken too, `:2`,
    /// `:3` and so on
    pub fn take(&mut self, key: String, hash: Option<&str>) -> String {
        let base = match hash {
            Some(hash) if self.used.contains(&key) => hash.to_owned(),
            _ => key,
        };
        if self.used.insert(base.clone()) {
            return base;
        }
        let n = self.numbered.entry(base.clone()).or_insert(1);
        loop {
            *n += 1;
            let key = format!("{base}:{n}");
            if self.used.insert(key.clone()) {
                return key;
            }
        }
    }
}

/// A claim's key among its candidates
#[derive(Default)]
pub struct FirstUnused {
    used: HashSet<String>,
}

impl FirstUnused {
    /// The first candidate not used yet, an empty one never; None when every one is taken
    pub fn take(&mut self, candidates: &[String]) -> Option<String> {
        let key = candidates
            .iter()
            .find(|k| !k.is_empty() && !self.used.contains(*k))?;
        self.used.insert(key.clone());
        Some(key.clone())
    }
}

/// A claim number as a Python dictionary tells it from another: 5, 5.0 are one, and True is 1
fn same_number(claim: &Value) -> Result<String, KeyError> {
    Ok(match claim {
        Value::Str(s) => format!("s{s}"),
        Value::Null => "none".to_owned(),
        Value::Bool(b) => format!("n{}", u8::from(*b)),
        Value::Int(_) => format!("n{}", py_str(claim)),
        // every digit of a whole float is written
        Value::Float(x) | Value::Decimal(x, _) if x.fract() == 0.0 => {
            let x = if *x == 0.0 { 0.0 } else { *x };
            format!("n{x:.0}")
        }
        Value::Float(x) | Value::Decimal(x, _) => format!("n{}", float_repr(*x)),
        Value::Array(_) | Value::Object(_) => return Err(KeyError::Unhashable),
    })
}

/// `<importer>:<claim number>` from every claim number and service date in a file, so that keys don't depend on the
/// order claims come in
pub struct ClaimKeys {
    importer: String,
    /// How often each number comes on each date
    seen: HashMap<(String, String), usize>,
    /// On how many dates each number comes
    dates: HashMap<String, usize>,
}

impl fmt::Debug for ClaimKeys {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("ClaimKeys")
    }
}

impl ClaimKeys {
    pub fn new(importer: &str, pairs: &[(&Value, &str)]) -> Result<Self, KeyError> {
        let mut seen = HashMap::new();
        let mut dates = HashMap::new();
        for &(claim, date) in pairs {
            if falsy(claim) || date.is_empty() {
                continue;
            }
            let number = same_number(claim)?;
            let count = seen
                .entry((number.clone(), date.to_owned()))
                .or_insert(0usize);
            *count += 1;
            if *count == 1 {
                *dates.entry(number).or_insert(0) += 1;
            }
        }
        Ok(Self {
            importer: importer.to_owned(),
            seen,
            dates,
        })
    }

    /// With `|<date>` where the number comes on more than one date; None where it comes twice on one, and for none.
    /// An Err is not a None: Python's import fails there, so it is never passed over for the next candidate.
    pub fn key(&self, claim: &Value, date: &str) -> Result<Option<String>, KeyError> {
        if falsy(claim) {
            return Ok(None);
        }
        let number = same_number(claim)?;
        let on_date = self.seen.get(&(number.clone(), date.to_owned()));
        if on_date.is_some_and(|&count| count > 1) {
            return Ok(None);
        }
        let claim = py_str(claim);
        Ok(Some(match self.dates.get(&number) {
            Some(&dates) if dates > 1 => format!("{}:{claim}|{date}", self.importer),
            _ => format!("{}:{claim}", self.importer),
        }))
    }
}

/// None for an empty number: the claim is keyed by what it says
pub fn claim_id(importer: &str, claim: &str) -> Option<String> {
    (!claim.is_empty()).then(|| format!("{importer}:{claim}"))
}

pub fn claim_dated_id(importer: &str, claim: &str, date: &str) -> Option<String> {
    claim_id(importer, claim).map(|key| format!("{key}|{date}"))
}

/// By the name a BCBS export files the claim under
pub fn claim_detail_id(importer: &str, detail: &str) -> String {
    format!("{importer}:id:{detail}")
}

/// By a UHC export's claim key, where it has one. A claimKey that is a list or an object, an empty one too, fails
/// Python's UHC import (claims_uhc.py looks the claim's details up by it, and it can't be hashed): the importer has
/// to refuse such a file, whatever this gives.
pub fn claim_key_id(importer: &str, claim_key: &Value) -> Option<String> {
    (!falsy(claim_key)).then(|| format!("{importer}:key:{}", py_str(claim_key)))
}

// ---------------------------------------------------------------- series

/// What a series key gets so that no two series of a file share it: `|unit`, then `|name`. None is a part not needed;
/// the importer says which are.
pub fn series_suffix(style: Suffix, unit: Option<&str>, name: Option<&str>) -> String {
    let mut out = String::new();
    if let Some(unit) = unit {
        out.push('|');
        out.push_str(unit);
    }
    if let Some(name) = name {
        out.push('|');
        match style {
            Suffix::NameAsIs => out.push_str(name),
            Suffix::NameLower => out.push_str(&lower(strip(name))),
        }
    }
    out
}

/// None for an empty code: the series is keyed by its component or name
pub fn loinc_series(code: &str) -> Option<String> {
    (!code.is_empty()).then(|| format!("loinc:{code}"))
}

/// PDF labs: the unit, stripped, where the test is split by unit
pub fn pdf_loinc_series(code: &str, split_unit: Option<&str>) -> Option<String> {
    let unit = split_unit.map(strip);
    loinc_series(code).map(|key| key + &series_suffix(Suffix::NameAsIs, unit, None))
}

/// PDF labs' (`pdf-labs`) and CSV's (`csv`) series without a LOINC code: name and unit
pub fn name_unit_series(importer: &str, name: &str, unit: &str) -> String {
    format!("{importer}:{}|{}", lower(&join_words(name)), strip(unit))
}

// ---------------------------------------------------------------- files

/// The SHA-256 of a file's bytes, 64 hex digits
pub fn file_print(mut file: impl Read) -> io::Result<String> {
    let mut hash = Sha256::new();
    let mut piece = Zeroizing::new(vec![0; 1 << 16]);
    loop {
        match file.read(&mut piece) {
            Ok(0) => return Ok(hex(hash.finalize())),
            Ok(n) => hash.update(piece.get(..n).ok_or(io::ErrorKind::InvalidData)?),
            Err(e) if e.kind() == io::ErrorKind::Interrupted => {}
            Err(e) => return Err(e),
        }
    }
}

/// A PDF lab report's document
pub fn pdf_file_id(file: impl Read) -> io::Result<String> {
    let print = file_print(file)?;
    Ok(format!("pdf-labs:file:{}", first(&print, 16)))
}

// ---------------------------------------------------------------- FHIR

/// A resource that doesn't say its type is a `Resource`
fn resource(kind: &str) -> &str {
    if kind.is_empty() { "Resource" } else { kind }
}

/// A resource's id; `server` is empty unless the upload holds more than one server's. None for an id Python takes for
/// none (empty, 0, null, an empty list): an identifier comes next.
pub fn fhir_id(server: &str, kind: &str, id: &Value) -> Option<String> {
    if falsy(id) {
        return None;
    }
    let (kind, id) = (resource(kind), py_str(id));
    Some(if server.is_empty() {
        format!("fhir:{kind}/{id}")
    } else {
        format!("fhir:{server}|{kind}/{id}")
    })
}

/// A resource with no id, by an identifier. None for one whose value Python takes for none: the next identifier
/// comes next, then the hash.
pub fn fhir_identifier_id(kind: &str, system: &Value, value: &Value) -> Option<String> {
    if falsy(value) {
        return None;
    }
    let system = if falsy(system) {
        String::new()
    } else {
        py_str(system)
    };
    let kind = resource(kind);
    Some(format!("fhir:{kind}?identifier={system}|{}", py_str(value)))
}

/// The day's results on their own; `org` where the day has more than one lab
pub fn fhir_labitem_id(day: &str, org: Option<&str>) -> String {
    format!("fhir:labitem:{day}") + &series_suffix(Suffix::NameAsIs, org, None)
}

pub fn fhir_labday_id(day: &str) -> String {
    format!("fhir:labday:{day}")
}

/// A DocumentReference's attachment, `position` from 1: the first has the resource's own key
pub fn fhir_content_id(base: &str, position: usize) -> String {
    if position > 1 {
        format!("{base}#content/{position}")
    } else {
        base.to_owned()
    }
}

/// A report's attached form, `position` from 1
pub fn fhir_presented_id(base: &str, position: usize) -> String {
    format!("{base}#presentedForm/{position}")
}

/// A series without a LOINC code; `apart` is what it was measured in, empty for none. None for an empty code, which
/// is no code.
pub fn fhir_series(code: &str, apart: &str) -> Option<String> {
    let apart = Some(apart).filter(|a| !a.is_empty());
    (!code.is_empty())
        .then(|| format!("fhir:{code}") + &series_suffix(Suffix::NameAsIs, apart, None))
}

/// The FHIR importer's `fmt`: a fraction as the file wrote it, one with an exponent and any other float as `:g`, the
/// rest as `str()`. It writes a valueQuantity's value, a range's ends, a ratio's parts and the numbers of doses,
/// timings and reference ranges. A valueString, valueInteger, valueDateTime or valueTime is not written with it but
/// with `str()` ([`pycompat::json::py_str`], where a fraction is the float's shortest text, not the file's), and a
/// valueBoolean with `str().lower()`. Read the file with `keep_decimals`.
pub fn fhir_number_text(value: &Value) -> String {
    match value {
        Value::Decimal(_, text) if !text.contains(['e', 'E']) => text.to_string(),
        Value::Float(x) | Value::Decimal(x, _) => format_g(*x, 6),
        other => py_str(other),
    }
}

// ---------------------------------------------------------------- C-CDA and Epic

/// One `<id>` of an entry, an attribute it lacks as empty; None if it names nothing
pub fn ccda_id(root: &str, extension: &str, null_flavor: &str) -> Option<String> {
    let (root, extension) = (strip(root), strip(extension));
    if root.is_empty() || !null_flavor.is_empty() {
        None
    } else if extension.is_empty() {
        Some(format!("ccda:{root}"))
    } else {
        Some(format!("ccda:{root}^{extension}"))
    }
}

/// The hospital stay made from an admission's encounter
pub fn ccda_stay_id(key: &str) -> String {
    format!("{key}:stay")
}

/// A series without a LOINC code: its code system and code, and what it was measured in (empty for none)
pub fn ccda_series(system: &str, code: &str, apart: &str) -> String {
    let apart = Some(apart).filter(|a| !a.is_empty());
    format!("ccda:{system}|{code}") + &series_suffix(Suffix::NameAsIs, apart, None)
}

/// A visit or stay Epic's importer takes from its C-CDA records keeps the id, under Epic's name. For an empty key, which no
/// C-CDA record has, it gives an empty one: no key, as in Python, and the caller stores none.
pub fn epic_visit_id(kind: &str, key: &str) -> String {
    match key.strip_prefix("ccda:") {
        Some(rest) if matches!(kind, "visit" | "stay") => format!("epic-mychart:{rest}"),
        _ => key.to_owned(),
    }
}

/// A listed medicine the newest list no longer has: one keyed by what it says gets `:last`
pub fn epic_last_id(key: &str) -> String {
    if key.contains(":h:") {
        format!("{key}:last")
    } else {
        key.to_owned()
    }
}

/// `org` is empty for none
pub fn epic_labday_id(day: &str, org: &str) -> String {
    let org = Some(org).filter(|o| !o.is_empty());
    format!("epic-mychart:labday:{day}") + &series_suffix(Suffix::NameAsIs, org, None)
}

/// By the file's path within the export
pub fn epic_document_id(path: &str) -> String {
    format!("epic-mychart:document:{path}")
}

/// None for a code Python takes for none: the series is keyed by its name
pub fn epic_component_series(code: &Value) -> Option<String> {
    (!falsy(code)).then(|| format!("epic-mychart:component|{}", py_str(code)))
}

pub fn epic_name_series(name: &str) -> String {
    format!("epic-mychart:name|{}", lower(strip(name)))
}

// ---------------------------------------------------------------- CareSpace, PDF labs, CSV

pub fn carespace_labitem_id(day: &str, panel: &str) -> String {
    format!("carespace:labitem:{day}|{}", lower(strip(panel)))
}

pub fn carespace_labday_id(day: &str) -> String {
    format!("carespace:labday:{day}")
}

pub fn carespace_document_id(name: &str) -> String {
    format!("carespace:document/{name}")
}

/// A series without a LOINC code
pub fn carespace_series(vital: bool, base: &str) -> String {
    let what = if vital { "vital" } else { "name" };
    format!("carespace:{what}|{}", lower(base))
}

/// A PDF panel's specimen number; None with none, and the key is [`hash_a`] of its layout, time and order
pub fn pdf_result_id(layout: &str, specimen: &str, order: &str) -> Option<String> {
    (!specimen.is_empty()).then(|| format!("pdf-labs:{layout}:{specimen}|{}", lower(order)))
}

/// One specimen number at two times
pub fn pdf_repeat_id(key: &str, time: &str, order: &str) -> String {
    format!("{key}|{time}|{order}")
}

pub fn pdf_labday_id(day: &str) -> String {
    format!("pdf-labs:labday:{day}")
}

pub fn csv_labday_id(day: &str) -> String {
    format!("csv:labday:{day}")
}

// ---------------------------------------------------------------- a key that names its source

/// Where a record of an upload says it came from: of its `ver`, the server by its stable part (before any `#`), else
/// the source; empty where it says neither
pub fn said_source(record: &Value) -> String {
    let version = match record {
        Value::Object(record) => record.get("ver"),
        _ => None,
    };
    let Some(Value::Object(version)) = version else {
        return String::new();
    };
    let server = match version.get("server") {
        Some(Value::Str(server)) => strip(server.split_once('#').map_or(server, |(base, _)| base)),
        _ => "",
    };
    if !server.is_empty() {
        return server.to_owned();
    }
    let source = version.get("source").filter(|source| !falsy(source));
    source.map_or_else(String::new, |source| strip(&py_str(source)).to_owned())
}

/// Whether a key names one record of its source: not blank, no hash of what it says, not a day's
pub fn is_record_key(key: &str) -> bool {
    !strip(key).is_empty() && !key.contains(":h:") && !is_day_key(key)
}

/// Whether a key names its record by an id that another source's record can have too, and doesn't say the source
pub fn is_plain_key(key: &str) -> bool {
    let rest = key.split_once(':').map_or(key, |(_, rest)| rest);
    is_record_key(key) && !rest.contains('|')
}

/// A plain key naming its source: `<importer>:<source>|<rest>`. None for a key with no colon, which Python refuses.
pub fn named_key(key: &str, source: &str) -> Option<String> {
    let (importer, rest) = key.split_once(':')?;
    Some(format!("{importer}:{source}|{rest}"))
}

// ---------------------------------------------------------------- a day's key

/// Whether a key names a day's results and not one record:
/// `[^:|]+:lab(?:item|day):\d{4}-\d{2}-\d{2}(?:\||$)`, its digits any script's
pub fn is_day_key(key: &str) -> bool {
    day_rest(key).is_some_and(|rest| rest.is_empty() || rest == "\n" || rest.starts_with('|'))
}

/// What follows the date of a day's key
fn day_rest(key: &str) -> Option<&str> {
    let (name, rest) = key.split_at_checked(key.find([':', '|'])?)?;
    if name.is_empty() {
        return None;
    }
    let rest = rest.strip_prefix(":lab")?;
    let rest = rest
        .strip_prefix("item:")
        .or_else(|| rest.strip_prefix("day:"))?;
    let digits = |text: &'_ str, count: usize| -> Option<usize> {
        let mut chars = text.chars();
        let mut bytes = 0;
        for _ in 0..count {
            let c = chars.next().filter(|&c| decimal(c).is_some())?;
            bytes += c.len_utf8();
        }
        Some(bytes)
    };
    let year = rest.get(digits(rest, 4)?..)?.strip_prefix('-')?;
    let month = year.get(digits(year, 2)?..)?.strip_prefix('-')?;
    month.get(digits(month, 2)?..)
}

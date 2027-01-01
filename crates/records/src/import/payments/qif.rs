//! Payments from QIF files (0.4.2's `payments_qif`): a field a line, its letter first, records ended by "^", and
//! sections started by header lines.
//!
//! An upload is read twice. A first read gives what rows can be chosen by and no payment; a read with a choice gives the
//! chosen rows' payments and nothing of the others. The files are gone over once, a line at a time, into records; then
//! each file's dates and decimal mark are settled and its records read.

use std::collections::{BTreeMap, HashMap, HashSet};

use pycompat::codec;
use pycompat::date::Date;
use pycompat::json::{Int, Object, Value};
use pycompat::text::{first, is_space, lower, strip, upper};

use crate::Edition;
use crate::import::claims::shared::{push_held, weight};
use crate::import::csv::rows::Skipped;
use crate::import::csv::text::read_text;
use crate::import::csv::warnings::Warnings;
use crate::import::{
    Ask, Budget, Data, Files, Flags, Importer, Offered, Open, Read, Refusal, Rel, Stop, Warning,
};
use crate::labs::dates::{DateParts, DayMonth, Order, Reads, date_order, date_parts};
use crate::labs::days::impossible_said;
use crate::labs::row::block;

use super::{
    ACCOUNT_MAX, Keys, MAX_ROWS, MEMO_MAX, NAME_MAX, PAYEE_MAX, Payment, PaymentsRefusal,
    Suggestions, applied, choices, clean, masked, masked_account, mostly_refunds, needles, offer,
    payment, spaced,
};

const NAME: &str = "payments-qif";

/// The sections whose records are read, as their header names them
const SECTIONS: [&str; 5] = ["bank", "cash", "ccard", "otha", "othl"];
/// Of a file, what says whether it is a QIF file
const HEAD_BYTES: u64 = 4096;
/// An amount past this many cents either way is too large to be one
const MOST_CENTS: u128 = 100_000_000_000_000;
const MONTH_FIRST: &str = "month first";
const DAY_FIRST: &str = "day first";
const MONTHS: [&str; 12] = [
    "January",
    "February",
    "March",
    "April",
    "May",
    "June",
    "July",
    "August",
    "September",
    "October",
    "November",
    "December",
];
/// The rows left out that the review counts
const LEFT_OUT: [&str; 3] = [
    "transfers",
    "listed twice in the upload",
    "with no category",
];
/// What a set or map takes for one key beside the key's own block
const SEEN_BYTES: usize = 64;
/// A payment's object and its places in the lists it is put in order and answered by
const PAID_BYTES: usize = 160;

/// Parts kept of one split record; one past it is warned of and not read
const MAX_SPLITS: usize = 250;
/// Split lines in an upload
const MAX_PARTS: usize = 250_000;
/// Characters read of one line, from its start
const MAX_LINE: usize = 8192;
/// Characters kept of one field's value
const MAX_FIELD: usize = 4096;
/// Categories and their levels in an upload
const MAX_CATEGORIES: usize = 5_000;

/// Why a QIF upload is refused
#[derive(Clone, PartialEq, Eq)]
pub enum QifRefusal {
    /// No file of the upload is a QIF file
    NoQif,
    /// The QIF files hold no record of a section that is read
    NoTransactions,
    /// The upload's records pass [`MAX_ROWS`] in this file
    TooManyTransactions {
        rel: Rel,
    },
    /// The upload's split lines pass their number in this file
    TooManySplitLines {
        rel: Rel,
    },
    TooManyCategories,
    /// A QIF file past the limit of a file's size
    TooBig {
        rel: Rel,
    },
    /// UTF-16 that can't be decoded
    NotText {
        rel: Rel,
    },
}

/// A number with commas between its thousands
fn grouped(n: usize) -> String {
    let digits = n.to_string();
    let mut out = String::new();
    for (at, c) in digits.chars().enumerate() {
        if at > 0 && (digits.len() - at).is_multiple_of(3) {
            out.push(',');
        }
        out.push(c);
    }
    out
}

impl QifRefusal {
    /// The sentence a person reads
    pub fn said(&self) -> String {
        match self {
            QifRefusal::NoQif => "The upload has no QIF file (.qif) to read.".to_owned(),
            QifRefusal::NoTransactions => {
                "The upload's QIF files hold no bank, card or cash transactions. Investment accounts and category \
                 lists aren't read as payments."
                    .to_owned()
            }
            QifRefusal::TooManyTransactions { rel } => format!(
                "{rel} has more than {} transactions. Export or download a shorter span of dates and upload that.",
                grouped(MAX_ROWS)
            ),
            QifRefusal::TooManySplitLines { rel } => format!(
                "{rel} holds more than {} split lines, far more than a QIF file of payments does, so it was not read.",
                grouped(MAX_PARTS)
            ),
            QifRefusal::TooManyCategories => format!(
                "The upload's QIF files hold more than {} categories and subcategories, far more than QIF files of \
                 payments do, so none of them was read.",
                grouped(MAX_CATEGORIES)
            ),
            QifRefusal::TooBig { rel } => format!(
                "{rel} is larger than 50 MB, too large for a QIF file of payments, so it was not read."
            ),
            QifRefusal::NotText { rel } => {
                format!("{rel} couldn't be read as text, so it was not read.")
            }
        }
    }

    pub fn name(&self) -> &'static str {
        match self {
            QifRefusal::NoQif => "NoQif",
            QifRefusal::NoTransactions => "NoTransactions",
            QifRefusal::TooManyTransactions { .. } => "TooManyTransactions",
            QifRefusal::TooManySplitLines { .. } => "TooManySplitLines",
            QifRefusal::TooManyCategories => "TooManyCategories",
            QifRefusal::TooBig { .. } => "TooBig",
            QifRefusal::NotText { .. } => "NotText",
        }
    }
}

pub const IMPORTER: Importer = Importer {
    name: NAME,
    label: "QIF",
    detect,
    parse,
    reads: None,
    refusal: None,
    own: None,
    exports: None,
    flags: Flags {
        chooses: Some("qif"),
        remembers: Some(&["categories", "words"]),
        ..Flags::NONE
    },
    brings: Some(&["outOfPocket"]),
    kinds: Some(&[]),
};

fn refused(why: QifRefusal) -> Stop {
    Refusal::Payments(PaymentsRefusal::Qif(why)).into()
}

// ------------------------------------------------------------------ recognising a file

/// UTF-16 with what can't be decoded replaced
fn utf16_replaced(raw: &[u8]) -> String {
    let big = raw.starts_with(b"\xfe\xff");
    let units =
        raw.get(2..)
            .unwrap_or_default()
            .chunks(2)
            .map(|pair| match <[u8; 2]>::try_from(pair) {
                Ok(pair) if big => u16::from_be_bytes(pair),
                Ok(pair) => u16::from_le_bytes(pair),
                Err(_) => 0xfffd,
            });
    char::decode_utf16(units)
        .map(|c| c.unwrap_or(char::REPLACEMENT_CHARACTER))
        .collect()
}

/// The start of a file as text, as far as it says whether the file is QIF: its last line left out where the read cut it
fn head(file: &dyn Open) -> Result<String, Stop> {
    let mut raw = Vec::new();
    let reader = file.open().map_err(|_| Stop::Unreadable)?;
    std::io::Read::read_to_end(&mut std::io::Read::take(reader, HEAD_BYTES), &mut raw)
        .map_err(|_| Stop::Unreadable)?;
    let whole = u64::try_from(raw.len()).is_ok_and(|n| n < HEAD_BYTES);
    let marked = raw.starts_with(b"\xff\xfe") || raw.starts_with(b"\xfe\xff");
    let decoded = match (marked, whole) {
        (true, true) => codec::utf16(&raw),
        (true, false) => codec::utf16_cut(&raw),
        (false, true) => codec::utf8_sig(&raw).map(str::to_owned),
        (false, false) => codec::utf8_sig_cut(&raw).map(str::to_owned),
    };
    let mut text = match decoded {
        Ok(text) => text,
        // UTF-16 broken within these bytes is read as it stands, its line ends too
        Err(_) if marked => return Ok(utf16_replaced(&raw)),
        Err(_) => codec::cp1252_replace(&raw),
    };
    if !whole && let Some(end) = text.rfind('\n') {
        text.truncate(end);
    }
    Ok(text.replace("\r\n", "\n").replace('\r', "\n"))
}

/// A header line's letters: lower-cased, with no space
fn header_name(line: &str) -> String {
    lower(line).chars().filter(|&c| !is_space(c)).collect()
}

/// Whether a file's first line with anything in it is a QIF header
fn is_qif(file: &dyn Open) -> Result<bool, Stop> {
    let text = head(file)?;
    let line = text.split('\n').map(strip).find(|line| !line.is_empty());
    let name = header_name(line.unwrap_or_default());
    Ok(["!type", "!option:", "!clear:"]
        .iter()
        .any(|start| name.starts_with(start))
        || name == "!account")
}

/// The upload's files, by path
fn sorted(files: &Files) -> Vec<(&Rel, &dyn Open)> {
    let mut out: Vec<_> = files.iter().collect();
    out.sort_by(|a, b| a.0.cmp(b.0));
    out
}

/// 0.98 when any file of the upload is QIF, whatever its name
fn detect(files: &Files, a: &Ask, b: &mut Budget) -> Result<f64, Stop> {
    for (_, file) in sorted(files) {
        b.next_file();
        match is_qif(file) {
            Ok(true) => return Ok(0.98),
            Err(stop) if a.edition == Edition::Phone => return Err(stop),
            _ => {}
        }
    }
    Ok(0.0)
}

// ------------------------------------------------------------------ records

/// A category as QIF writes it, read
#[derive(Default)]
struct Category {
    /// Its levels between ":", "" for none
    name: String,
    /// "[Account]": money moved between one's own accounts
    transfer: bool,
}

/// "[Account]" is a transfer; otherwise a class after "/" is dropped and the levels are each cleaned, the empty ones
/// dropped
fn category(text: &str) -> Category {
    let text = strip(text);
    if text.starts_with('[') {
        return Category {
            name: String::new(),
            transfer: true,
        };
    }
    let path = text.split('/').next().unwrap_or_default();
    let mut name = String::new();
    for level in path.split(':') {
        let level = clean(level, NAME_MAX);
        if level.is_empty() {
            continue;
        }
        if !name.is_empty() {
            name.push(':');
        }
        name.push_str(&level);
    }
    let name = clean(&name, NAME_MAX);
    Category {
        name: name.trim_end_matches([':', ' ']).to_owned(),
        transfer: false,
    }
}

/// A category and every level above it: "Medical:Doctor" is "Medical" and "Medical:Doctor"
fn levels(name: &str) -> impl Iterator<Item = &str> {
    let above = name.match_indices(':').filter_map(|(at, _)| name.get(..at));
    above.chain([name])
}

/// A split record's part: its category, memo and amount
#[derive(Default)]
struct Part {
    category: Category,
    memo: String,
    amount: String,
}

#[derive(Default)]
struct Record {
    /// Its account's place among the upload's
    account: usize,
    date: String,
    total: String,
    other_total: String,
    payee: String,
    memo: String,
    number: String,
    category: Category,
    parts: Vec<Part>,
    /// It has more split lines than are kept
    over: bool,
}

impl Record {
    fn texts(&self) -> [&String; 6] {
        [
            &self.date,
            &self.total,
            &self.other_total,
            &self.payee,
            &self.memo,
            &self.number,
        ]
    }

    /// The categories of its parts that are no transfer, or else its own
    fn categories(&self) -> impl Iterator<Item = &str> {
        let own = self.parts.is_empty().then_some(&self.category);
        let parts = self.parts.iter().map(|p| &p.category);
        own.into_iter()
            .chain(parts)
            .filter(|c| !c.transfer && !c.name.is_empty())
            .map(|c| c.name.as_str())
    }

    /// With parts, whether every one is a transfer
    fn transfer(&self) -> bool {
        if self.parts.is_empty() {
            return self.category.transfer;
        }
        self.parts.iter().all(|p| p.category.transfer)
    }

    fn values(&self) -> impl Iterator<Item = &str> {
        let own = [&self.total, &self.other_total];
        let parts = self.parts.iter().map(|p| &p.amount);
        own.into_iter().chain(parts).map(String::as_str)
    }
}

/// `value` into `field`, the block it takes held
fn keep_text(field: &mut String, value: &str, b: &mut Budget) -> Result<(), Stop> {
    b.hold(block(value.len()))?;
    let before = std::mem::replace(field, value.to_owned());
    b.release(block(before.len()));
    Ok(())
}

/// What the upload's files have given so far
struct Upload {
    /// The names of the accounts named, the first for a section with none
    accounts: Vec<String>,
    /// How many records, and split lines
    records: usize,
    parts: usize,
}

impl Upload {
    fn new(b: &mut Budget) -> Result<Upload, Stop> {
        let mut accounts = Vec::new();
        push_held(&mut accounts, String::new(), b)?;
        Ok(Upload {
            accounts,
            records: 0,
            parts: 0,
        })
    }
}

/// A record or split line past what an upload may hold
enum Full {
    Records,
    Parts,
}

/// The reading of one file's lines
#[derive(Default)]
struct Lines {
    out: Vec<Record>,
    record: Option<Record>,
    /// The section's name
    kind: String,
    /// The account of the records that follow
    account: usize,
    /// Within Quicken's list of accounts, which names none for what follows
    listing: bool,
    named: Option<String>,
}

impl Lines {
    /// Ends the record, or the account record
    fn close(&mut self, all: &mut Upload, b: &mut Budget) -> Result<Result<(), Full>, Stop> {
        if let Some(record) = self.record.take() {
            if all.records >= MAX_ROWS {
                return Ok(Err(Full::Records));
            }
            all.records += 1;
            b.row()?;
            push_held(&mut self.out, record, b)?;
        } else if self.kind == "account"
            && !self.listing
            && let Some(named) = self.named.take()
        {
            b.hold(block(named.len()))?;
            self.account = all.accounts.len();
            push_held(&mut all.accounts, named, b)?;
        }
        self.named = None;
        Ok(Ok(()))
    }

    fn header(&mut self, line: &str) {
        let name = header_name(line);
        if let Some(kind) = name.strip_prefix("!type") {
            self.kind = kind.trim_start_matches(':').to_owned();
        } else if name == "!account" {
            self.kind = "account".to_owned();
        } else if name == "!option:autoswitch" {
            self.listing = true;
        } else if name == "!clear:autoswitch" {
            self.listing = false;
        }
    }

    /// A field's line: its letter, and its value, `cut` where the line was longer than is read
    fn field(
        &mut self,
        line: &str,
        cut: bool,
        all: &mut Upload,
        b: &mut Budget,
    ) -> Result<Result<(), Full>, Stop> {
        let mut chars = line.chars();
        let Some(letter) = chars.next() else {
            return Ok(Ok(()));
        };
        // "ſ" is an S to upper()
        let mut code = [0; 4];
        let code = upper(letter.encode_utf8(&mut code));
        let value = strip(chars.as_str());
        let kept = first(value, MAX_FIELD);
        // a date or amount cut short is unreadable, never read as a shorter one
        let value = if (cut || kept.len() < value.len())
            && matches!(code.as_str(), "D" | "T" | "U" | "$")
        {
            "?"
        } else {
            kept
        };
        if self.kind == "account" {
            if code == "N" {
                self.named = Some(value.to_owned());
            }
            return Ok(Ok(()));
        }
        if !SECTIONS.contains(&self.kind.as_str()) {
            return Ok(Ok(()));
        }
        let account = self.account;
        let record = self.record.get_or_insert_with(|| Record {
            account,
            ..Record::default()
        });
        match code.as_str() {
            "D" => keep_text(&mut record.date, value, b)?,
            "T" => keep_text(&mut record.total, value, b)?,
            "U" => keep_text(&mut record.other_total, value, b)?,
            "P" => keep_text(&mut record.payee, value, b)?,
            "M" => keep_text(&mut record.memo, value, b)?,
            "N" => keep_text(&mut record.number, value, b)?,
            "L" => {
                let read = category(value);
                keep_text(&mut record.category.name, &read.name, b)?;
                record.category.transfer = read.transfer;
            }
            "S" => {
                all.parts += 1;
                if all.parts > MAX_PARTS {
                    return Ok(Err(Full::Parts));
                }
                if record.parts.len() < MAX_SPLITS {
                    let category = category(value);
                    b.hold(block(category.name.len()))?;
                    let part = Part {
                        category,
                        ..Part::default()
                    };
                    push_held(&mut record.parts, part, b)?;
                } else {
                    record.over = true;
                }
            }
            "E" | "$" if !record.over => {
                if let Some(part) = record.parts.last_mut() {
                    let field = if code == "E" {
                        &mut part.memo
                    } else {
                        &mut part.amount
                    };
                    keep_text(field, value, b)?;
                }
            }
            _ => {}
        }
        Ok(Ok(()))
    }
}

/// The records of one file's text, in file order
fn records(
    text: &str,
    all: &mut Upload,
    b: &mut Budget,
) -> Result<Result<Vec<Record>, Full>, Stop> {
    let mut lines = Lines::default();
    for line in text.split('\n') {
        b.cells(1 + line.len() / 16)?;
        // only so many characters of a line are looked at
        let (line, cut) = match line.char_indices().nth(MAX_LINE) {
            Some((end, _)) => (line.get(..end).unwrap_or(line), true),
            None => (line, false),
        };
        let line = strip(line);
        let read = match line.chars().next() {
            None => Ok(()),
            Some('!') => {
                let closed = lines.close(all, b)?;
                lines.header(line);
                closed
            }
            Some('^') => lines.close(all, b)?,
            Some(_) => lines.field(line, cut, all, b)?,
        };
        if let Err(full) = read {
            return Ok(Err(full));
        }
    }
    Ok(match lines.close(all, b)? {
        Ok(()) => Ok(lines.out),
        Err(full) => Err(full),
    })
}

/// Every QIF file's records, by path, with the others said
fn load<'a>(
    files: &'a Files,
    all: &mut Upload,
    warn: &mut Warnings,
    b: &mut Budget,
) -> Result<Vec<(&'a Rel, Vec<Record>)>, Stop> {
    let mut found = Vec::new();
    let mut seen: HashSet<String> = HashSet::new();
    for (rel, file) in sorted(files) {
        b.next_file();
        if !is_qif(file)? {
            let text = format!("Not read: {rel} isn't a QIF file.");
            b.hold(2 * block(text.len()) + block(rel.len()))?;
            warn.add(Warning::NotRead {
                text,
                file: rel.clone(),
                why: false,
            });
            continue;
        }
        let rel_said = || rel.clone();
        if file.size().map_err(|_| Stop::Unreadable)? > b.limits().file_bytes {
            return Err(refused(QifRefusal::TooBig { rel: rel_said() }));
        }
        let text = match read_text(file, b) {
            Ok(text) => text,
            Err(Stop::Refused(Refusal::NotText { .. })) => {
                return Err(refused(QifRefusal::NotText { rel: rel_said() }));
            }
            Err(stop) => return Err(stop),
        };
        let read = records(&text, all, b)?;
        b.release(text.len());
        drop(text);
        let records = match read {
            Ok(records) => records,
            Err(Full::Records) => {
                return Err(refused(QifRefusal::TooManyTransactions { rel: rel_said() }));
            }
            Err(Full::Parts) => {
                return Err(refused(QifRefusal::TooManySplitLines { rel: rel_said() }));
            }
        };
        for name in records.iter().flat_map(Record::categories) {
            b.cells(1 + name.len() / 16)?;
            for level in levels(name) {
                if !seen.contains(level) {
                    b.hold(block(level.len()) + SEEN_BYTES)?;
                    seen.insert(level.to_owned());
                    if seen.len() > MAX_CATEGORIES {
                        return Err(refused(QifRefusal::TooManyCategories));
                    }
                }
            }
        }
        push_held(&mut found, (rel, records), b)?;
    }
    if found.is_empty() {
        return Err(refused(QifRefusal::NoQif));
    }
    if all.records == 0 {
        return Err(refused(QifRefusal::NoTransactions));
    }
    Ok(found)
}

// ------------------------------------------------------------------ amounts and dates

/// Whether a value ends with `mark` and one or two digits
fn ends(value: &str, mark: char) -> bool {
    value.rsplit_once(mark).is_some_and(|(_, tail)| {
        (1..=2).contains(&tail.len()) && tail.bytes().all(|b| b.is_ascii_digit())
    })
}

/// Whether a file's amounts are written with decimal commas: some value ends "," and one or two digits, and none "."
/// and one or two
fn decimal_commas(records: &[Record]) -> bool {
    let values = || records.iter().flat_map(Record::values);
    values().any(|v| ends(v, ',')) && !values().any(|v| ends(v, '.'))
}

fn digits(s: &str) -> bool {
    s.bytes().all(|b| b.is_ascii_digit())
}

/// An amount in cents as the file writes it: a sign, digits, in groups of three or not, and a decimal point, or with
/// `comma` a decimal comma and dots between groups. Rounded half up, away from zero; None when it isn't one in that
/// shape.
fn cents(text: &str, comma: bool) -> Option<i128> {
    let (group, mark) = if comma { ('.', ',') } else { (',', '.') };
    let text = strip(text);
    let (negative, text) = match text.strip_prefix('-') {
        Some(rest) => (true, rest),
        None => (false, text.strip_prefix('+').unwrap_or(text)),
    };
    let (whole, part) = text.split_once(mark).unwrap_or((text, ""));
    // no longer than any shape below, before it is taken apart
    if whole.len() > 19 || part.len() > 12 || !digits(part) || (whole.is_empty() && part.is_empty())
    {
        return None;
    }
    let mut number: i128 = 0;
    let mut add = |run: &str| {
        for digit in run.bytes() {
            number = number
                .saturating_mul(10)
                .saturating_add(i128::from(digit - b'0'));
        }
    };
    if whole.contains(group) {
        let mut groups = whole.split(group);
        let lead = groups.next().unwrap_or_default();
        if !(1..=3).contains(&lead.len()) || !digits(lead) {
            return None;
        }
        add(lead);
        // the length above holds them to four
        for next in groups {
            if next.len() != 3 || !digits(next) {
                return None;
            }
            add(next);
        }
    } else {
        if whole.len() > 15 || !digits(whole) {
            return None;
        }
        add(whole);
    }
    let mut places = part.bytes().map(|b| i128::from(b - b'0'));
    for _ in 0..2 {
        number = number
            .saturating_mul(10)
            .saturating_add(places.next().unwrap_or(0));
    }
    if places.next().is_some_and(|third| third >= 5) {
        number = number.saturating_add(1);
    }
    Some(if negative {
        number.saturating_neg()
    } else {
        number
    })
}

/// Cents as a number written with two places
fn written(cents: i128) -> String {
    let sign = if cents < 0 { "-" } else { "" };
    let n = cents.unsigned_abs();
    format!("{sign}{}.{:02}", n / 100, n % 100)
}

fn too_large(cents: u128) -> bool {
    cents > MOST_CENTS
}

/// A date's text shaped as a date cell is read: the spaces Quicken pads with after a separator taken out, and a year
/// after an apostrophe, which says the 2000s, made four digits after the date's own separator
fn shaped(text: &str) -> String {
    let mut out = String::new();
    let mut padding = false;
    for c in strip(text).chars() {
        if padding && is_space(c) {
            continue;
        }
        padding = matches!(c, '/' | '.' | '-' | '\'');
        out.push(c);
    }
    let apostrophe = || {
        let number = |s: &str| (1..=2).contains(&s.len()) && digits(s);
        let (date, year) = out.split_once('\'')?;
        let (month, rest) = date.split_at_checked(date.find(['/', '.', '-'])?)?;
        let mut rest = rest.chars();
        let sep = rest.next()?;
        let day = rest.as_str();
        if !number(month) || !number(day) {
            return None;
        }
        let full = year.len() == 4 && digits(year);
        if !full && !number(year) {
            return None;
        }
        let year: u32 = year.parse().ok()?;
        let year = if full { year } else { 2000 + year };
        Some(format!("{month}{sep}{day}{sep}{year:04}"))
    };
    apostrophe().unwrap_or(out)
}

/// Whether a text has a year written with four digits below 1000
fn has_low_year(text: &str) -> bool {
    text.split(|c: char| !c.is_ascii_digit())
        .any(|run| run.len() == 4 && run.starts_with('0'))
}

/// A date that could be read either way: as written, its two numbers, year and separator
#[derive(Clone, Copy)]
struct Sample {
    a: u32,
    b: u32,
    year: u32,
    sep: char,
}

impl Sample {
    fn said(self) -> String {
        let Sample { a, b, year, sep } = self;
        format!("{a}{sep}{b}{sep}{year}")
    }
}

#[derive(Clone, Copy, PartialEq, Eq)]
enum How {
    Read,
    /// No date
    Bad,
    /// Not on the calendar
    Gone,
}

struct Day {
    day: Option<String>,
    how: How,
    /// Where nothing in the file settles which number is the day
    either: Option<Sample>,
}

impl Day {
    fn none(how: How) -> Day {
        Day {
            day: None,
            how,
            either: None,
        }
    }
}

/// One date of a file whose separators read as `order` says, those of `guessed` settled by nothing in it. A day that
/// isn't on the calendar is noted in `impossible`.
fn day(
    text: &str,
    order: &Order,
    guessed: &[char],
    answer: Option<DayMonth>,
    impossible: &mut Vec<String>,
) -> Day {
    let (parts, time) = match date_parts(text) {
        Some(DateParts::Ymd {
            year,
            month,
            day,
            time,
        }) => (Ok((year, month, day)), time),
        Some(DateParts::Either {
            a,
            b,
            year,
            sep,
            time,
        }) => (Err(Sample { a, b, year, sep }), time),
        None => return Day::none(How::Bad),
    };
    let year = match parts {
        Ok((year, ..)) => year,
        Err(sample) => sample.year,
    };
    // a year written below 1000 is none, never one by the pivot: in a run of eight digits only its number says so
    if !time.is_empty() || !(1000..10_000).contains(&year) || has_low_year(text) {
        return Day::none(How::Bad);
    }
    let mut either = None;
    let (year, month, day_of) = match parts {
        Ok(parts) => parts,
        Err(sample) => {
            let Sample { a, b, sep, .. } = sample;
            let shown = match order.get(&sep) {
                Some(Reads::As(how)) if !guessed.contains(&sep) => Some(*how),
                _ => None,
            };
            let day_first = if a > 12 || a == b {
                true
            } else if b > 12 || a == 0 || b == 0 {
                false
            } else if let Some(shown) = shown {
                shown == DayMonth::DayFirst
            } else {
                either = Some(sample);
                let Some(answer) = answer else {
                    return Day {
                        day: None,
                        how: How::Read,
                        either,
                    };
                };
                answer == DayMonth::DayFirst
            };
            let (month, day) = if day_first { (b, a) } else { (a, b) };
            (sample.year, month, day)
        }
    };
    let written = format!("{year:04}-{month:02}-{day_of:02}");
    if Date::parse(&written).is_none() {
        impossible.push(written);
        return Day::none(How::Gone);
    }
    Day {
        day: Some(written),
        how: How::Read,
        either,
    }
}

// ------------------------------------------------------------------ rows

/// How an account is shown and kept
struct Label {
    /// Without what tells it from another of the same label
    base: String,
    shown: String,
    /// As the account is offered whole: a cut label may end in a space
    whole: String,
}

/// The labels given so far, one an account name, in the order the records name them
#[derive(Default)]
struct Labels {
    of: Vec<Label>,
    /// By the account's place among the upload's
    at: HashMap<usize, usize>,
    by_name: HashMap<String, usize>,
    used: HashMap<String, usize>,
}

impl Labels {
    /// The label of the upload's account at `account`, whose name is gone over the first time only
    fn label(&mut self, account: usize, name: &str, b: &mut Budget) -> Result<usize, Stop> {
        if let Some(&at) = self.at.get(&account) {
            return Ok(at);
        }
        b.cells(1 + name.len() / 16)?;
        let name = clean(name, MAX_FIELD);
        let at = match self.by_name.get(&name) {
            Some(&at) => at,
            None => {
                let base = clean(&masked_account(&name), ACCOUNT_MAX);
                let used = self.used.entry(base.clone()).or_default();
                *used += 1;
                let tail = if *used > 1 {
                    format!(" ({used})")
                } else {
                    String::new()
                };
                let room = ACCOUNT_MAX.saturating_sub(tail.len());
                let shown = format!("{}{tail}", first(&base, room));
                let whole = clean(&shown, NAME_MAX);
                b.hold(block(name.len()) + 2 * block(base.len()) + 2 * block(shown.len()))?;
                b.hold(3 * SEEN_BYTES)?;
                let at = self.of.len();
                push_held(&mut self.of, Label { base, shown, whole }, b)?;
                self.by_name.insert(name, at);
                at
            }
        };
        b.hold(SEEN_BYTES)?;
        self.at.insert(account, at);
        Ok(at)
    }

    fn shown(&self, at: usize) -> &str {
        self.of.get(at).map_or("", |label| &label.shown)
    }

    fn whole(&self, at: usize) -> &str {
        self.of.get(at).map_or("", |label| &label.whole)
    }
}

/// A part of a split record, as read
struct Split {
    category: Category,
    memo: String,
    amount: Option<i128>,
}

/// A record read
struct Row {
    /// Its file's place among those read
    file: usize,
    /// Its place in its file, from 1
    n: usize,
    day: Option<String>,
    either: Option<Sample>,
    /// No transfer, and nothing of it warned of
    ok: bool,
    transfer: bool,
    /// An earlier file of the upload has it
    twice: bool,
    key: Option<String>,
    payee: String,
    memo: String,
    label: usize,
    /// The record's own total, money out below zero
    total: i128,
    category: String,
    parts: Vec<Split>,
}

impl Row {
    fn payable(&self) -> bool {
        self.ok && !self.twice
    }

    fn categories(&self) -> impl Iterator<Item = &str> {
        let own = self.parts.is_empty().then_some(self.category.as_str());
        let parts = self.parts.iter().filter(|p| !p.category.transfer);
        own.into_iter()
            .chain(parts.map(|p| p.category.name.as_str()))
            .filter(|name| !name.is_empty())
    }

    /// What words are looked for in
    fn text(&self) -> String {
        format!("{} {}", self.payee, self.memo)
    }
}

/// A pass over the rows, which counts each file's cells on their own
#[derive(Default)]
struct Pass(Option<usize>);

impl Pass {
    fn to(&mut self, row: &Row, b: &mut Budget) {
        if self.0.replace(row.file) != Some(row.file) {
            b.next_file();
        }
    }
}

/// Why a record is left out, and whether it is read at all
fn check(
    record: &Record,
    how: How,
    own: Option<i128>,
    spent: &[Option<i128>],
) -> Result<bool, &'static str> {
    const NO_DATE: &str = "with a date that couldn't be read";
    const UNREAD: &str = "with an amount that couldn't be read";
    const TOO_MUCH: &str = "with an amount too large to be one (at most $1,000,000,000,000)";
    if record.transfer() {
        return Ok(false);
    }
    if record.over {
        return Err("with more than 250 split lines");
    }
    match how {
        How::Bad => return Err(NO_DATE),
        How::Gone => return Ok(false),
        How::Read => {}
    }
    if record.parts.is_empty() {
        let cell = [&record.total, &record.other_total];
        if cell.iter().all(|c| c.is_empty()) || own == Some(0) {
            return Err("with no amount");
        }
        let own = own.ok_or(UNREAD)?;
        if too_large(own.unsigned_abs()) {
            return Err(TOO_MUCH);
        }
        return Ok(true);
    }
    let mut sum: u128 = 0;
    for amount in spent {
        sum = sum.saturating_add(amount.ok_or(UNREAD)?.unsigned_abs());
    }
    // no one of them is past it where all of them together aren't
    if too_large(sum) {
        return Err(TOO_MUCH);
    }
    Ok(true)
}

/// What the reading of the records keeps from one file to the next
#[derive(Default)]
struct Reading<'a> {
    /// The upload's accounts
    accounts: &'a [String],
    /// How the dates question was answered
    answer: Option<DayMonth>,
    rows: Vec<Row>,
    labels: Labels,
    impossible: Vec<String>,
    /// The keys of the files read so far
    earlier: HashSet<String>,
    skipped: Skipped,
}

impl Reading<'_> {
    /// The records of the file at `file`, read and given back
    fn file(
        &mut self,
        file: usize,
        rel: &str,
        records: Vec<Record>,
        warn: &mut Warnings,
        b: &mut Budget,
    ) -> Result<(), Stop> {
        let comma = decimal_commas(&records);
        let held = records.capacity().saturating_mul(size_of::<Record>());
        let mut dates = Vec::new();
        for record in &records {
            b.cells(1 + record.date.len() / 8)?;
            let date = shaped(&record.date);
            b.hold(block(date.len()))?;
            push_held(&mut dates, date, b)?;
        }
        let (order, guessed) = date_order(dates.iter().map(String::as_str));
        let mut keys = Keys::new(NAME);
        let mut made = Vec::new();
        for ((n, record), date) in (1..).zip(records).zip(&dates) {
            let texts: usize = record.texts().iter().map(|t| t.len()).sum();
            b.cells(1 + record.parts.len() + texts / 16)?;
            let name = self.accounts.get(record.account).map_or("", String::as_str);
            let label = self.labels.label(record.account, name, b)?;
            let said = self.impossible.len();
            let read = day(date, &order, &guessed, self.answer, &mut self.impossible);
            if self.impossible.len() > said {
                b.hold(block(10) + size_of::<String>() * 2)?;
            }
            b.hold(record.parts.len().saturating_mul(size_of::<Split>()))?;
            let mut parts = Vec::with_capacity(record.parts.len());
            let cell = if record.total.is_empty() {
                &record.other_total
            } else {
                &record.total
            };
            let own = cents(cell, comma);
            let spent: Vec<Option<i128>> = record
                .parts
                .iter()
                .filter(|p| !p.category.transfer)
                .map(|p| cents(&p.amount, comma))
                .collect();
            let checked = check(&record, read.how, own, &spent);
            let total = own.unwrap_or_else(|| {
                spent
                    .iter()
                    .flatten()
                    .fold(0, |sum, &x| sum.saturating_add(x))
            });
            if let Err(kind) = checked {
                self.skipped
                    .row(warn, kind, || format!("{rel} transaction {n}"), b)?;
            }
            let ok = checked == Ok(true);
            let transfer = record.transfer();
            let payee = if record.payee.is_empty() {
                &record.memo
            } else {
                &record.payee
            };
            let payee = masked(payee);
            let mut memo = masked(&record.memo);
            let number = &record.number;
            if memo.is_empty() && (1..=10).contains(&number.len()) && digits(number) {
                memo = format!("Check {number}");
            }
            b.hold(block(payee.len()) + block(memo.len()))?;
            let mut key = None;
            if ok && let Some(day) = &read.day {
                let base = self.labels.of.get(label).map_or("", |l| &l.base);
                let next = keys.key(&[
                    day,
                    &clean(&payee, PAYEE_MAX),
                    &written(total.saturating_neg()),
                    &clean(base, ACCOUNT_MAX),
                    &clean(&memo, MEMO_MAX),
                ]);
                // in the row, in what this file has made and in the count of repeats
                b.hold(3 * (block(next.len()) + SEEN_BYTES))?;
                made.push(next.clone());
                key = Some(next);
            }
            for part in record.parts {
                let amount = cents(&part.amount, comma);
                parts.push(Split {
                    category: part.category,
                    memo: part.memo,
                    amount,
                });
            }
            let row = Row {
                file,
                n,
                day: read.day,
                either: read.either,
                ok,
                transfer,
                twice: key.as_ref().is_some_and(|k| self.earlier.contains(k)),
                key,
                payee,
                memo,
                label,
                total,
                category: record.category.name,
                parts,
            };
            b.hold(block(10))?;
            push_held(&mut self.rows, row, b)?;
        }
        self.earlier.extend(made);
        // the file's records and shaped dates
        let shaped: usize = dates.iter().map(|d| block(d.len())).sum();
        b.release(held + shaped + dates.capacity() * size_of::<String>());
        Ok(())
    }
}

// ------------------------------------------------------------------ what is offered

fn string(s: &str) -> Value {
    Value::Str(s.to_owned())
}

fn count(n: usize) -> Value {
    Value::Int(Int::Small(i64::try_from(n).unwrap_or(i64::MAX)))
}

fn object<const N: usize>(pairs: [(&'static str, Value); N]) -> Value {
    Value::Object(pairs.into_iter().collect())
}

/// The question asked when some rows' dates could be read either way: the first such date, read both ways, with how
/// many rows each answer reads. Month first stays first.
fn question(sample: Sample, n: usize) -> Value {
    let Sample { a, b, year, .. } = sample;
    let month = |m: u32| {
        let at = usize::try_from(m.saturating_sub(1)).unwrap_or(usize::MAX);
        MONTHS.get(at).copied().unwrap_or_default()
    };
    let item = |name: &str, label: String| {
        object([
            ("name", string(name)),
            ("n", count(n)),
            ("label", Value::Str(label)),
        ])
    };
    let first = format!("{b} {} {year}, month first", month(a));
    let second = format!("{a} {} {year}, day first", month(b));
    let items = vec![item(MONTH_FIRST, first), item(DAY_FIRST, second)];
    object([
        ("key", string("dates")),
        (
            "label",
            Value::Str(format!("Dates such as {} mean", sample.said())),
        ),
        ("more", count(0)),
        ("items", Value::Array(items)),
    ])
}

/// What a first read offers, whatever was chosen
fn offered(
    rows: &[Row],
    rels: &[&Rel],
    labels: &Labels,
    with_categories: bool,
    hints: &[String],
    b: &mut Budget,
) -> Result<Value, Stop> {
    let unsure = || rows.iter().filter_map(|r| r.either.filter(|_| r.ok));
    let mut lists = Vec::new();
    if let Some(sample) = unsure().next() {
        lists.push(question(sample, unsure().count()));
    }
    let payable = || rows.iter().filter(|r| r.payable());
    let mut words = Value::Null;
    // what the counts take, given back once the lists are made
    let before = b.held();
    if with_categories {
        let mut counts: HashMap<&str, usize> = HashMap::new();
        let mut pass = Pass::default();
        for row in payable() {
            pass.to(row, b);
            let mut mine = HashSet::new();
            for name in row.categories() {
                b.cells(1 + name.len() / 4)?;
                mine.extend(levels(name));
            }
            for level in mine {
                if !counts.contains_key(level) {
                    b.hold(SEEN_BYTES)?;
                }
                *counts.entry(level).or_default() += 1;
            }
        }
        let mut parents = BTreeMap::new();
        for name in counts.keys() {
            if let Some((parent, _)) = name.rsplit_once(':') {
                let label = format!("{parent} and its subcategories");
                b.hold(block(parent.len()) + block(label.len()) + SEEN_BYTES)?;
                parents.insert(parent.to_owned(), label);
            }
        }
        let counts = counts.iter().map(|(name, n)| (*name, *n));
        lists.push(offer("categories", "Categories", counts, &parents));
    } else {
        // by account, or by file for a section with none
        let mut whole: HashMap<(usize, usize), usize> = HashMap::new();
        for row in payable().filter(|r| r.total < 0) {
            let file = if labels.shown(row.label).is_empty() {
                row.file
            } else {
                usize::MAX
            };
            if !whole.contains_key(&(row.label, file)) {
                b.hold(SEEN_BYTES)?;
            }
            *whole.entry((row.label, file)).or_default() += 1;
        }
        if !whole.is_empty() {
            let counts = whole.iter().map(|(&(label, file), &n)| {
                let shown = labels.shown(label);
                let rel = rels.get(file).map_or("", |rel| rel.as_str());
                (if shown.is_empty() { rel } else { shown }, n)
            });
            lists.push(offer(
                "whole",
                "Accounts or files where every payment is care",
                counts,
                &BTreeMap::new(),
            ));
        }
        let mut suggestions = Suggestions::new(hints);
        let mut pass = Pass::default();
        for row in payable() {
            pass.to(row, b);
            let text = row.text();
            b.cells(suggestions.words() + text.len() / 16)?;
            suggestions.text(&text);
        }
        words = suggestions.offered();
    }
    b.give_back(before);
    let unread = rows
        .iter()
        .any(|r| r.ok && r.either.is_some() && r.day.is_none());
    let days = rows
        .iter()
        .filter_map(|r| r.day.as_deref())
        .filter(|_| !unread);
    let out = choices(rows.len(), days, lists, Vec::new(), words);
    b.answer(weight(&out))?;
    Ok(out)
}

// ------------------------------------------------------------------ choosing

/// A choice's list, its texts only; anything but a list is none
fn names<'a>(choice: &'a Object, key: &str) -> impl Iterator<Item = &'a str> {
    let list = match choice.get(key) {
        Some(Value::Array(list)) => list.as_slice(),
        _ => &[],
    };
    list.iter().filter_map(|name| match name {
        Value::Str(name) => Some(name.as_str()),
        _ => None,
    })
}

/// How the dates question was answered: one of the two and not both
fn answer(choice: &Object) -> Option<DayMonth> {
    let month = names(choice, "dates").any(|x| x == MONTH_FIRST);
    let day = names(choice, "dates").any(|x| x == DAY_FIRST);
    match (month, day) {
        (true, false) => Some(DayMonth::MonthFirst),
        (false, true) => Some(DayMonth::DayFirst),
        _ => None,
    }
}

/// What the caller chose
struct Chosen<'a> {
    categories: HashSet<&'a str>,
    whole: HashSet<&'a str>,
    words: Vec<String>,
}

/// What a chosen row is paid as
struct Found<'a> {
    cents: i128,
    memo: String,
    category: &'a str,
}

impl Chosen<'_> {
    /// Whether a category or a level above it is chosen
    fn category(&self, name: &str) -> bool {
        levels(name).any(|level| self.categories.contains(level))
    }

    /// A row with a category: chosen by it, or with parts, the sum of those under a chosen category; a sum of nothing is
    /// no payment
    fn by_category<'r>(&self, row: &'r Row, b: &mut Budget) -> Result<Option<Found<'r>>, Stop> {
        if row.parts.is_empty() {
            b.cells(1 + row.category.len() / 4)?;
            return Ok(self.category(&row.category).then(|| Found {
                cents: row.total,
                memo: row.memo.clone(),
                category: &row.category,
            }));
        }
        let mut category = None;
        let mut sum: i128 = 0;
        let mut memos = String::new();
        for part in &row.parts {
            let name = &part.category.name;
            b.cells(1 + name.len() / 4 + part.memo.len() / 16)?;
            // a transfer's category has no name
            if name.is_empty() || !self.category(name) {
                continue;
            }
            category.get_or_insert(name.as_str());
            sum = sum.saturating_add(part.amount.unwrap_or(0));
            let memo = masked(&part.memo);
            if !memo.is_empty() {
                if !memos.is_empty() {
                    memos.push_str("; ");
                }
                memos.push_str(&memo);
            }
        }
        if memos.is_empty() {
            memos.clone_from(&row.memo);
        }
        Ok(category.filter(|_| sum != 0).map(|category| Found {
            cents: sum,
            memo: memos,
            category,
        }))
    }

    /// A row of an upload without categories: in an account or file ticked as all care, money out; elsewhere, one a
    /// chosen word starts a word of, money in as a refund
    fn kept<'r>(
        &self,
        row: &'r Row,
        whole: &str,
        b: &mut Budget,
    ) -> Result<Option<Found<'r>>, Stop> {
        let found = || Found {
            cents: row.total,
            memo: row.memo.clone(),
            category: "",
        };
        if self.whole.contains(whole) {
            return Ok((row.total < 0).then(found));
        }
        if self.words.is_empty() {
            return Ok(None);
        }
        let text = row.text();
        b.cells(self.words.len() + text.len() / 16)?;
        let text = spaced(&text);
        let hit = self.words.iter().any(|word| text.contains(word.as_str()));
        Ok(hit.then(found))
    }
}

/// A payment kept, with what it is put in order by
struct Paid {
    d: String,
    payee: String,
    amount: f64,
    row: Value,
}

/// A chosen row's payment, paid with its account as labelled; none where its amount is none
fn paid(
    row: &Row,
    d: &str,
    account: &str,
    found: Found,
    keys: &mut Keys,
    b: &mut Budget,
) -> Result<Option<Paid>, Stop> {
    // exact: a number of cents past what a float holds is too large to be paid
    let amount = found.cents.saturating_neg() as f64 / 100.0;
    b.cells(1 + (row.payee.len() + found.memo.len()) / 16)?;
    let made = Payment {
        d,
        payee: &row.payee,
        amount,
        account,
        memo: &found.memo,
        category: found.category,
        hsa: None,
        key: row.key.as_deref(),
    };
    let Some(made) = payment(made, keys) else {
        return Ok(None);
    };
    b.answer(weight(&made) + PAID_BYTES)?;
    let payee = lower(&clean(&row.payee, PAYEE_MAX));
    b.hold(block(d.len()) + block(payee.len()))?;
    Ok(Some(Paid {
        d: d.to_owned(),
        payee,
        amount,
        row: made,
    }))
}

// ------------------------------------------------------------------ the parse

/// The upload's payments, with what can be chosen from and what was chosen
fn parse(files: &Files, a: &Ask, b: &mut Budget) -> Result<Read, Stop> {
    let none = Object::default();
    let sent = match a.choose.as_ref().map(crate::import::Choice::value) {
        Some(Value::Object(choice)) => choice,
        _ => &none,
    };
    let mut warn = Warnings::new();
    let mut upload = Upload::new(b)?;
    let found = load(files, &mut upload, &mut warn, b)?;
    let with_categories = found
        .iter()
        .flat_map(|(_, records)| records)
        .any(|r| r.categories().next().is_some());
    let mine: &[&'static str] = if with_categories {
        &["categories"]
    } else {
        &["whole", "words"]
    };
    let chosen = mine.iter().any(|key| sent.get(key).is_some());
    let answer = if chosen { answer(sent) } else { None };

    let rels: Vec<&Rel> = found.iter().map(|(rel, _)| *rel).collect();
    let mut reading = Reading {
        accounts: &upload.accounts,
        answer,
        ..Reading::default()
    };
    for (file, (rel, records)) in found.into_iter().enumerate() {
        b.next_file();
        reading.file(file, rel, records, &mut warn, b)?;
    }
    let Reading {
        rows,
        labels,
        impossible,
        ..
    } = reading;
    let offered = offered(&rows, &rels, &labels, with_categories, &a.hints, b)?;

    let mut payments: Vec<Paid> = Vec::new();
    let mut choice = None;
    if chosen {
        let unread = || {
            rows.iter()
                .filter(|r| r.ok && r.either.is_some() && r.day.is_none())
        };
        if let Some(sample) = unread().next().and_then(|r| r.either) {
            let said = format!(
                "Dates such as {} could be month first or day first, and nothing in their file settles it. Choose \
                 which under Change to read those rows.",
                sample.said()
            );
            warn.add(Warning::Plain(said));
            for row in unread() {
                let n = row.n;
                let rel = rels.get(row.file).map_or("", |rel| rel.as_str());
                warn.row(
                    "with a date that could be month first or day first",
                    format!("{rel} transaction {n}"),
                );
            }
        }
        let chosen = Chosen {
            categories: names(sent, "categories").collect(),
            whole: names(sent, "whole").collect(),
            words: needles(sent),
        };
        // a file's name as its rows are offered by it
        let by_file: Vec<String> = rels.iter().map(|rel| clean(rel, NAME_MAX)).collect();
        let mut left = [0; 3];
        let [transfers, twice, no_category] = &mut left;
        let mut keys = Keys::new(NAME);
        let mut pass = Pass::default();
        for row in &rows {
            pass.to(row, b);
            if row.transfer {
                *transfers += 1;
                continue;
            }
            let (true, Some(d)) = (row.ok, &row.day) else {
                continue;
            };
            if row.twice {
                *twice += 1;
                continue;
            }
            if with_categories && row.categories().next().is_none() {
                *no_category += 1;
                continue;
            }
            let account = labels.shown(row.label);
            let found = if with_categories {
                chosen.by_category(row, b)?
            } else {
                let whole = if account.is_empty() {
                    by_file.get(row.file).map_or("", String::as_str)
                } else {
                    labels.whole(row.label)
                };
                chosen.kept(row, whole, b)?
            };
            let Some(found) = found else {
                continue;
            };
            let Some(paid) = paid(row, d, account, found, &mut keys, b)? else {
                continue;
            };
            push_held(&mut payments, paid, b)?;
        }
        let mut echoed = Object::default();
        let dated = rows.iter().any(|r| r.ok && r.either.is_some());
        let dates = dated.then_some("dates");
        for &key in dates.iter().chain(mine) {
            if let Some(value) = sent.get(key) {
                b.answer(weight(value))?;
                echoed.insert(key, value.clone());
            }
        }
        let left: Vec<(usize, &str)> = left.into_iter().zip(LEFT_OUT).collect();
        choice = Some(applied(
            Value::Object(echoed),
            rows.len(),
            payments.len(),
            &left,
        ));
    }
    payments.sort_by(|a, b| {
        a.d.cmp(&b.d)
            .then_with(|| a.payee.cmp(&b.payee))
            .then_with(|| a.amount.total_cmp(&b.amount))
    });
    let payments: Vec<Value> = payments.into_iter().map(|p| p.row).collect();
    let mut warnings = warn.list();
    warnings.extend(mostly_refunds(&payments));
    warnings.extend(impossible_said(&impossible));

    let paid = object([("payments", Value::Array(payments))]);
    let data = object([
        ("events", Value::Array(Vec::new())),
        ("details", Value::Object(Object::default())),
        ("labs", Value::Array(Vec::new())),
        ("costs", Value::Array(Vec::new())),
        ("outOfPocket", paid),
    ]);
    let mut out = Read {
        data: Data::Value(data),
        warnings,
        took: rels.into_iter().cloned().collect(),
        choices: Some(Offered::new(offered)),
        choice,
        ..Read::default()
    };
    out.notes.impossible = impossible;
    Ok(out)
}

#[cfg(test)]
#[path = "../../../tests/unit/payments_qif.rs"]
mod tests;

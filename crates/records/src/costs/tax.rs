//! The tax-year report: a year's out-of-pocket payments, their totals, the CSV and the summary's PDF
//! (`server/taxreport.py`). Facts only: what was paid, when, to whom, for what, and whether a receipt is on file.

use std::collections::{BTreeMap, BTreeSet};

use pycompat::json::Value;
use pycompat::number::{format_fixed, parse_float, round_to};
use pycompat::text::{first, lower};

use super::claims::{Work, said, said_or_empty, truthy};
use super::plans::{id_of, int, text};
use super::pocket::source_label;
use crate::base::money;
use crate::error::{Limit, LogicError, Refusal};
use crate::snapshot::ctx::{Attached, FileRef};
use crate::snapshot::records::{Map, Records};
use crate::snapshot::rows::Rows;
use crate::write::csv::{self, Cell};
use crate::write::pdf::{self, Color, Document, Page, Style, Watched};

const MONTHS: [&str; 12] = [
    "Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec",
];
const NOTE: &str = "These are the payments recorded in Sanguity, typed in or from a payments file you uploaded. What \
counts for a deduction or an HSA depends on where you file: check with a tax adviser.";
const FILES: &str = "Every payment is in payments.csv, its receipt (when there is one) in receipts/ under the name its \
row gives.";
const CHOOSE: Refusal = Refusal("Choose a tax year from 1900 to 2200.");

/// A payment of the tax year
pub struct Row {
    pub n: usize,
    pub date: String,
    pub payee: String,
    pub group: String,
    pub amount: f64,
    /// "HSA", "FSA" or ""
    pub hsa: String,
    pub premium: bool,
    pub source: &'static str,
    /// Its receipt's document, where its file is there
    pub receipt: Option<String>,
    /// The receipt's name in the report's zip, or ""
    pub file: String,
}

/// What the report needs, gathered
pub struct TaxPlan {
    pub year: i32,
    pub start: u8,
    pub label: String,
    pub from: String,
    pub to: String,
    pub rows: Vec<Row>,
    /// Each receipt's document: where its file is, and its extension
    pub files: BTreeMap<String, (String, String)>,
    pub total: Value,
    pub care: Value,
    pub care_count: usize,
    pub premiums: Value,
    pub premium_count: usize,
    pub receipts: usize,
    pub missing: usize,
}

/// The value of a decimal digit of any script
fn digit(c: char) -> Option<i32> {
    let value = parse_float(c.encode_utf8(&mut [0; 4]))?;
    (0..10).find(|&n| f64::from(n) == value)
}

fn number(text: &str, from: usize, count: usize) -> Option<i32> {
    let mut chars = text.chars().skip(from);
    (0..count).try_fold(0, |n, _| Some(n * 10 + digit(chars.next()?)?))
}

/// `(first day, last day)` of the tax year that starts in `year`, in month `start`
fn span(year: i32, start: u8) -> Option<(String, String)> {
    let day =
        |year: i32, month: u8| pycompat::date::Date::parse(&format!("{year:04}-{month:02}-01"));
    let from = day(year, start)?;
    let to = if start > 1 {
        pycompat::date::Date::from_ordinal(day(year + 1, start)?.ordinal() - 1)?.isoformat()
    } else {
        format!("{year:04}-12-31")
    };
    Some((from.isoformat(), to))
}

fn label(year: i32, start: u8) -> String {
    if start == 1 {
        return year.to_string();
    }
    let next = (year + 1).to_string();
    format!("{year}-{}", next.get(2..).unwrap_or_default())
}

fn payments_of(records: &Records) -> &[Value] {
    match records.rest.get("outOfPocket") {
        Some(Value::Object(held)) => match held.get("payments") {
            Some(Value::Array(payments)) => payments,
            _ => &[],
        },
        _ => &[],
    }
}

/// The tax years with a payment, newest first
pub fn years(records: &Records, start: u8) -> Vec<i32> {
    let mut out = BTreeSet::new();
    for payment in payments_of(records) {
        let Value::Object(payment) = payment else {
            continue;
        };
        let Some(Value::Str(d)) = payment.get("d") else {
            continue;
        };
        let dashes = d.chars().nth(4) == Some('-') && d.chars().nth(7) == Some('-');
        let (Some(year), Some(month), Some(_)) =
            (number(d, 0, 4), number(d, 5, 2), number(d, 8, 2))
        else {
            continue;
        };
        if dashes {
            out.insert(if month >= i32::from(start) {
                year
            } else {
                year - 1
            });
        }
    }
    out.into_iter().rev().collect()
}

/// The document a receipt's event links to: `^api/profiles/\d+/documents/([^/#?]+)`
fn document(url: &str) -> Option<&str> {
    let rest = url.strip_prefix("api/profiles/")?;
    let digits = rest.trim_start_matches(|c| digit(c).is_some());
    if digits.len() == rest.len() {
        return None;
    }
    let rest = digits.strip_prefix("/documents/")?;
    let end = rest.find(['/', '#', '?']).unwrap_or(rest.len());
    rest.get(..end).filter(|name| !name.is_empty())
}

/// The tax year's payments, by date
fn payments(
    records: &Records,
    from: &str,
    to: &str,
    work: &mut Work,
) -> Result<Vec<Row>, LogicError> {
    let mut info: BTreeMap<i64, &Map> = BTreeMap::new();
    if let Some(Value::Object(oop)) = records.rest.get("oop")
        && let Some(Value::Array(payments)) = oop.get("payments")
    {
        for payment in payments {
            if let Value::Object(payment) = payment
                && let Some(i) = id_of(payment.get("i"))
            {
                info.insert(i, payment);
            }
        }
    }
    // each receipt's link, read once
    let mut linked: BTreeMap<i64, Option<&str>> = BTreeMap::new();
    let mut out = Vec::new();
    for (i, payment) in (0_i64..).zip(payments_of(records)) {
        let Value::Object(payment) = payment else {
            continue;
        };
        work.step(1)?;
        let said_of = info.get(&i);
        let get = |key: &str| said_of.and_then(|x| x.get(key));
        if get("dup").is_some_and(|v| *v != Value::Null) {
            continue;
        }
        let Some(Value::Str(d)) = payment.get("d") else {
            continue;
        };
        let d = first(d, 10);
        if d < from || d > to {
            continue;
        }
        let mut receipt = None;
        if let Some(event) = id_of(get("receipt")) {
            let held = linked.entry(event).or_insert_with(|| {
                match records.details.get(&event.to_string()) {
                    Some(Value::Object(detail)) => match detail.get("url") {
                        Some(Value::Str(url)) => document(url),
                        _ => None,
                    },
                    _ => None,
                }
            });
            if let Some(held) = held {
                work.copy(held.len())?;
                receipt = Some((*held).to_owned());
            }
        }
        let payee = said_or_empty(payment.get("payee")).into_owned();
        let group = if truthy(payment.get("group")) {
            said(payment.get("group")).into_owned()
        } else {
            "Other".to_owned()
        };
        let hsa = said_or_empty(get("hsa"));
        // what was said of one claim stands at each payment of it
        work.copy(hsa.len())?;
        let src = match get("src") {
            Some(Value::Str(src)) => src.as_str(),
            _ => "records",
        };
        out.push(Row {
            n: 0,
            date: d.to_owned(),
            payee,
            group,
            amount: money::of(payment.get("amount")),
            hsa: hsa.into_owned(),
            premium: truthy(get("premium")),
            source: source_label(src),
            receipt,
            file: String::new(),
        });
    }
    out.sort_by_cached_key(|r| {
        let amount = r.amount + 0.0;
        let bits = amount.to_bits();
        // a float's bits in the order of its value
        let ordered = if bits >> 63 == 0 {
            bits | 1 << 63
        } else {
            !bits
        };
        (r.date.clone(), lower(&r.payee), ordered)
    });
    for (n, row) in (1..).zip(&mut out) {
        row.n = n;
    }
    Ok(out)
}

/// The report of the tax year starting in `year`, in month `start`: the records as served, the profile's documents and
/// whether each receipt's file is there
pub fn plan(
    records: &Records,
    rows: &Rows,
    files: &dyn Attached,
    year: i32,
    start: u8,
) -> Result<TaxPlan, LogicError> {
    plan_within(records, rows, files, year, start, &mut Work::default())
}

/// [`plan`], its work counted against `work`
pub fn plan_within(
    records: &Records,
    rows: &Rows,
    files: &dyn Attached,
    year: i32,
    start: u8,
    work: &mut Work,
) -> Result<TaxPlan, LogicError> {
    let (from, to) = span(year, start).ok_or(LogicError::Refused(CHOOSE))?;
    // without what was paid twice and the receipts, the report would say what isn't so
    if records.says_left_out("costs") {
        return Err(LogicError::TooMuch(Limit::Costs));
    }
    let mut payments = payments(records, &from, &to, work)?;
    let wanted: BTreeSet<&str> = payments
        .iter()
        .filter_map(|r| r.receipt.as_deref())
        .collect();
    let mut found: BTreeMap<String, (String, String)> = BTreeMap::new();
    for document in &rows.documents {
        if !wanted.contains(&*document.id) {
            continue;
        }
        let file = FileRef::Document {
            path: document.path.clone(),
            part: None,
        };
        if !files.exists(&file) {
            continue;
        }
        let mut ext: String = lower(&document.ext)
            .chars()
            .filter(|c| c.is_ascii_lowercase() || c.is_ascii_digit())
            .take(5)
            .collect();
        if ext.is_empty() {
            "bin".clone_into(&mut ext);
        }
        let path = document.path.to_string();
        found.insert(document.id.to_string(), (path, ext));
    }
    for row in &mut payments {
        let held = row.receipt.as_deref().and_then(|r| found.get(r));
        match held {
            Some((_, ext)) => {
                row.file = format!("receipts/{:03}-{}.{ext}", row.n, row.date);
            }
            None => row.receipt = None,
        }
    }
    let total = |premium: Option<bool>| {
        let of = payments
            .iter()
            .filter(|r| premium.is_none_or(|p| r.premium == p));
        money::total(of.map(|r| r.amount))
    };
    let premium_count = payments.iter().filter(|r| r.premium).count();
    let receipts = payments.iter().filter(|r| !r.file.is_empty()).count();
    Ok(TaxPlan {
        year,
        start,
        label: label(year, start),
        from,
        to,
        total: total(None),
        care: total(Some(false)),
        care_count: payments.len() - premium_count,
        premiums: total(Some(true)),
        premium_count,
        receipts,
        missing: payments.len() - receipts,
        rows: payments,
        files: found,
    })
}

fn count(n: usize) -> Value {
    int(i64::try_from(n).unwrap_or(i64::MAX))
}

/// What the page says before the report is downloaded
pub fn preview(plan: &TaxPlan) -> Value {
    let mut out = Map::new();
    out.insert("year", int(plan.year.into()));
    out.insert("start", int(plan.start.into()));
    out.insert("label", text(plan.label.as_str()));
    out.insert("from", text(plan.from.as_str()));
    out.insert("to", text(plan.to.as_str()));
    out.insert("total", plan.total.clone());
    out.insert("count", count(plan.rows.len()));
    out.insert("care", plan.care.clone());
    out.insert("careCount", count(plan.care_count));
    out.insert("premiums", plan.premiums.clone());
    out.insert("premiumCount", count(plan.premium_count));
    out.insert("receipts", count(plan.receipts));
    out.insert("missing", count(plan.missing));
    Value::Object(out)
}

/// The report's zip's name
pub fn filename(plan: &TaxPlan) -> String {
    format!("sanguity-tax-year-{}.zip", plan.label)
}

/// payments.csv, with a byte order mark so that a spreadsheet reads it as UTF-8
pub fn csv(plan: &TaxPlan) -> Vec<u8> {
    let head = [
        "Row",
        "Date",
        "Paid to",
        "For",
        "Amount",
        "HSA/FSA",
        "From",
        "Receipt file",
    ];
    let mut out = String::from("\u{feff}");
    out.push_str(&csv::row(&head.map(Cell::AsIs)));
    for r in &plan.rows {
        let (n, amount) = (r.n.to_string(), format_fixed(r.amount, 2));
        out.push_str(&csv::row(&[
            Cell::AsIs(&n),
            Cell::AsIs(&r.date),
            Cell::NoFormula(&r.payee),
            Cell::NoFormula(&r.group),
            Cell::AsIs(&amount),
            Cell::AsIs(&r.hsa),
            Cell::AsIs(r.source),
            Cell::AsIs(&r.file),
        ]));
    }
    out.into_bytes()
}

// ---------------------------------------------------------------- summary.pdf

/// A date of the report's span as the PDF says it: "Jan 1, 2026"
fn said_date(d: &str) -> String {
    let part = |from, count| number(d, from, count).unwrap_or_default();
    let month = usize::try_from(part(5, 2) - 1).ok(); // weakened: a month below 1 names none
    let month = month
        .and_then(|m| MONTHS.get(m))
        .copied()
        .unwrap_or_default();
    format!("{month} {}, {}", part(8, 2), first(d, 4))
}

/// "$1,234.50", "-$5.00"
fn usd(value: f64) -> String {
    let sign = if value < 0.0 { "-" } else { "" };
    let written = format_fixed(value.abs(), 2);
    let (whole, cents) = written.split_once('.').unwrap_or((&written, ""));
    let mut grouped = String::new();
    for (at, c) in whole.chars().enumerate() {
        if at > 0 && (whole.len() - at) % 3 == 0 {
            grouped.push(',');
        }
        grouped.push(c);
    }
    format!("{sign}${grouped}.{cents}")
}

fn amount_of(value: &Value) -> f64 {
    match value {
        Value::Float(x) => *x,
        _ => 0.0,
    }
}

fn payments_said(n: usize) -> String {
    format!("{n} payment{}", if n == 1 { "" } else { "s" })
}

const LEFT: f64 = 54.0;
const RIGHT: f64 = pdf::WIDTH - 54.0;
/// The room of a name in a table, in points, at 10 points
const NAME_ROOM: f64 = RIGHT - LEFT - 170.0;

/// The width units (per 1000 of the size) of a text alone
fn units(text: &str) -> f64 {
    pdf::width(text, 1000.0, false)
}

const SUPERSCRIPTS: &str =
    "\u{207b}\u{2070}\u{b9}\u{b2}\u{b3}\u{2074}\u{2075}\u{2076}\u{2077}\u{2078}\u{2079}";

/// A name as a table shows it: whole where it fits, else the longest start of it that does with "…" after it, which
/// leaves out two characters at least (`taxreport.table`). The width of each start is worked out from the one before:
/// a run of superscripts is written after a `^` unless it is of ¹²³ alone, and a fraction after a digit has a space.
fn cut(name: &str) -> String {
    let fits = |units: f64| units * 10.0 / 1000.0 <= NAME_ROOM;
    let chars = name.chars().count();
    if chars <= 1 || fits(units(name)) {
        return name.to_owned();
    }
    let dots = units("…");
    let digits = "-0123456789";
    // of the characters before the run of superscripts that is open, and of the run as it is and after a `^`
    let (mut before, mut kept, mut raised, mut plain) = (0.0, 0.0, 0.0, true);
    let mut digit_before = false;
    let mut end = 0;
    for (at, c) in name.char_indices().take(chars - 2) {
        if let Some(place) = SUPERSCRIPTS.chars().position(|s| s == c) {
            let mapped = digits.get(place..=place).unwrap_or_default();
            if raised == 0.0 {
                raised = units("^");
            }
            raised += units(mapped);
            if "\u{b9}\u{b2}\u{b3}".contains(c) {
                kept += units(c.encode_utf8(&mut [0; 4]));
            } else {
                plain = false;
            }
            digit_before = plain || mapped != "-";
        } else {
            before += if plain { kept } else { raised };
            (kept, raised, plain) = (0.0, 0.0, true);
            let mut held = [0; 4];
            let one = c.encode_utf8(&mut held);
            let shown = pdf::plain(one);
            let fraction =
                !c.is_ascii() && c != '\u{2044}' && pycompat::text::nfkd(one).contains('\u{2044}');
            if fraction && digit_before {
                before += units(" ");
            }
            before += if shown.is_empty() { 0.0 } else { units(&shown) };
            digit_before =
                shown.ends_with(|d: char| d.is_ascii_digit() || "\u{b9}\u{b2}\u{b3}".contains(d));
        }
        if !fits(before + if plain { kept } else { raised } + dots) {
            break;
        }
        end = at + c.len_utf8();
    }
    format!("{}…", name.get(..end).unwrap_or_default())
}

struct Sheet {
    doc: Document,
    seen: Watched,
    y: f64,
}

impl Sheet {
    fn page(&mut self) -> (&mut Watched, Option<&mut Page>) {
        (&mut self.seen, self.doc.pages_mut().last_mut())
    }

    fn room(&mut self, need: f64) {
        if self.y - need < 60.0 {
            self.doc.page();
            self.y = 740.0;
        }
    }

    fn text(&mut self, x: f64, s: &str, size: f64, bold: bool, right: bool) {
        let y = self.y;
        let style = Style {
            size,
            bold,
            color: Color::Grey(0.0),
        };
        if let (seen, Some(page)) = self.page() {
            if right {
                page.text_right(seen, x, y, s, style);
            } else {
                page.text(seen, x, y, s, style);
            }
        }
    }

    fn line(&mut self, text: &str, size: f64, bold: bool, gap: f64) {
        let mut parts = pdf::wrap(text, size, RIGHT - LEFT, bold);
        if parts.is_empty() {
            parts.push(String::new());
        }
        for part in parts {
            self.room(gap);
            self.text(LEFT, &part, size, bold, false);
            self.y -= gap;
        }
    }

    fn table(&mut self, title: &str, rows: &[Row], key: impl Fn(&Row) -> &str) {
        let mut groups: BTreeMap<&str, (usize, f64)> = BTreeMap::new();
        let mut order = Vec::new();
        for row in rows {
            let name = key(row);
            let held = groups.entry(name).or_insert_with(|| {
                order.push(name);
                (0, 0.0)
            });
            *held = (held.0 + 1, round_to(held.1 + row.amount, 2));
        }
        let mut sorted: Vec<(f64, String, &str, usize, f64)> = order
            .into_iter()
            .filter_map(|name| {
                let &(n, v) = groups.get(name)?;
                Some((-v + 0.0, lower(name), name, n, v))
            })
            .collect();
        sorted.sort_by(|a, b| a.0.total_cmp(&b.0).then_with(|| a.1.cmp(&b.1)));

        self.y -= 8.0;
        self.line(title, 12.0, true, 18.0);
        self.room(16.0);
        self.text(RIGHT - 90.0, "Payments", 9.0, true, true);
        self.text(RIGHT, "Amount", 9.0, true, true);
        self.y -= 4.0;
        let y = self.y;
        if let (_, Some(page)) = self.page() {
            page.line((LEFT, y), (RIGHT, y), 0.5, Color::Grey(0.0), None);
        }
        self.y -= 12.0;
        for (_, _, name, n, v) in sorted {
            self.room(14.0);
            self.text(LEFT, &cut(name), 10.0, false, false);
            self.text(RIGHT - 90.0, &n.to_string(), 10.0, false, true);
            self.text(RIGHT, &usd(v), 10.0, false, true);
            self.y -= 14.0;
        }
    }
}

/// summary.pdf: the totals of the year, for care and for premiums apart, by kind and by who was paid
pub fn pdf(plan: &TaxPlan) -> Result<Vec<u8>, LogicError> {
    let title = format!("Payments for care and premiums, tax year {}", plan.label);
    let mut sheet = Sheet {
        doc: Document::new(&title),
        seen: Watched::default(),
        y: 740.0,
    };
    sheet.doc.page();
    sheet.line(&title, 16.0, true, 22.0);
    let span = format!("{} to {}", said_date(&plan.from), said_date(&plan.to));
    sheet.line(&span, 10.0, false, 20.0);
    let care = usd(amount_of(&plan.care));
    let care = format!(
        "Paid for care: {care} in {}",
        payments_said(plan.care_count)
    );
    sheet.line(&care, 12.0, true, 18.0);
    let premiums = usd(amount_of(&plan.premiums));
    let premiums = format!(
        "Insurance premiums: {premiums} in {}",
        payments_said(plan.premium_count)
    );
    sheet.line(&premiums, 12.0, true, 18.0);
    let both = usd(amount_of(&plan.total));
    let both = format!(
        "Total of both: {both} in {}",
        payments_said(plan.rows.len())
    );
    sheet.line(&both, 10.0, false, 14.0);
    let receipts = format!(
        "Receipts on file: {} · without a receipt: {}",
        plan.receipts, plan.missing
    );
    sheet.line(&receipts, 10.0, false, 14.0);
    let summed = |which: &dyn Fn(&Row) -> bool| {
        let amounts: Vec<f64> = plan
            .rows
            .iter()
            .filter(|r| which(r))
            .map(|r| r.amount)
            .collect();
        let n = amounts.len();
        (n, round_to(money::sum(amounts), 2))
    };
    for tag in ["HSA", "FSA"] {
        let (n, sum) = summed(&|r| r.hsa == tag);
        if n > 0 {
            let said = format!("Paid with an {tag}: {} in {}", usd(sum), payments_said(n));
            sheet.line(&said, 10.0, false, 14.0);
        }
    }
    let (n, sum) = summed(&|r| r.amount < 0.0);
    if n > 0 {
        let said = format!(
            "Refunds and adjustments, counted as they are: {} in {}",
            usd(sum),
            payments_said(n)
        );
        sheet.line(&said, 10.0, false, 14.0);
    }
    if !plan.rows.is_empty() {
        sheet.table("By kind", &plan.rows, |r| &r.group);
        sheet.table("By who was paid", &plan.rows, |r| {
            if r.payee.is_empty() {
                "(no payee)"
            } else {
                &r.payee
            }
        });
    }
    sheet.y -= 10.0;
    sheet.line(NOTE, 9.0, false, 12.0);
    sheet.line(FILES, 9.0, false, 12.0);
    sheet.doc.finish()
}

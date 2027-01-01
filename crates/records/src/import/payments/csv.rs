//! Payments from a spreadsheet: one row a payment, columns for the date, who was paid and the amount, and more (0.4.2's
//! `payments_csv`).
//!
//! Files are read one after another. A file's rows are held while its signs are settled, which is decided for each
//! file as a whole; then its payments are kept and the rest given back.

use std::collections::{BTreeSet, HashMap, HashSet};
use std::sync::LazyLock;

use pycompat::json::{Object, Value};
use pycompat::number::{format_fixed, format_g, round_to};
use pycompat::repr::repr;
use pycompat::text::{decimal, first, is_word, lower, strip};

use crate::Edition;
use crate::import::claims::amount;
use crate::import::claims::csv as claims;
use crate::import::claims::shared::{currency_said, push_held, sum, weight};
use crate::import::csv::header::{SPELLINGS as LAB_SPELLINGS, bare_header, spreadsheets};
use crate::import::csv::rows::{
    Broken, Buffer, Columns, Head, Mapped, Skipped, body, date_order, ends_in_cents, head_columns,
    header, mapped, next_row, none_took, say_not_read, with_text,
};
use crate::import::csv::text::head_text;
use crate::import::csv::warnings::Warnings;
use crate::import::{
    Ask, Budget, Data, Field, Files, Flags, Importer, Offered, Question, Read, Refusal, Rel, Signs,
    Stop, Warning,
};
use crate::labs::dates::{Order, timestamp};
use crate::labs::number::DecimalComma;
use crate::labs::row::{block, norm};
use pycompat::csv::{Reader, Row as Cells};

use super::{
    ACCOUNT_MAX, ALL, BEFORE, Keys, MEMO_MAX, NAME_MAX, PAYEE_MAX, PaymentsRefusal, REREAD,
    Suggestions, applied, choices, clean, group_of, listed, masked, masked_account, needles, offer,
    spaced, words,
};

const NAME: &str = "payments-csv";

/// An amount nearer nothing than this is no payment
const NOTHING: f64 = 0.005;

/// The rows left out that the review counts
const LEFT_OUT: [&str; 3] = [
    "with an amount of zero",
    "listed twice in the upload",
    "that say contribution or deposit",
];

/// A column a payments spreadsheet can have
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Col {
    Date,
    Payee,
    Amount,
    Refund,
    Direction,
    Account,
    Memo,
    Group,
    Hsa,
}

/// The columns a file can't be read without
const REQUIRED: [Col; 3] = [Col::Date, Col::Payee, Col::Amount];

impl Col {
    const ALL: [Col; 9] = [
        Col::Date,
        Col::Payee,
        Col::Amount,
        Col::Refund,
        Col::Direction,
        Col::Account,
        Col::Memo,
        Col::Group,
        Col::Hsa,
    ];

    /// The name the column has in a mapping
    fn name(self) -> &'static str {
        match self {
            Col::Date => "date",
            Col::Payee => "payee",
            Col::Amount => "amount",
            Col::Refund => "refund",
            Col::Direction => "direction",
            Col::Account => "account",
            Col::Memo => "memo",
            Col::Group => "group",
            Col::Hsa => "hsa",
        }
    }

    /// The column as a sentence names it
    pub(super) fn described(self) -> &'static str {
        match self {
            Col::Date => "the date",
            Col::Payee => "who was paid",
            Col::Amount => "the amount",
            other => other.name(),
        }
    }

    /// The headers that name the column, as compared
    #[rustfmt::skip]
    fn spellings(self) -> &'static [&'static str] {
        match self {
            Col::Date => &[
                "date", "payment date", "date paid", "paid on", "transaction date", "trans date", "posted date",
                "post date", "posting date", "posted", "date of payment", "date of service", "service date",
            ],
            Col::Payee => &[
                "payee", "paid to", "pay to", "merchant", "merchant name", "vendor", "provider", "description", "name",
                "recipient", "paid to provider", "who was paid", "to",
            ],
            // not "deposit": an HSA's deposits are contributions
            Col::Amount => &[
                "amount", "payment amount", "amount paid", "paid amount", "payment", "debit", "debit amount",
                "withdrawal", "withdrawal amount", "charge", "charge amount", "total", "transaction amount",
                "amount usd", "outflow", "money out", "paid out",
            ],
            Col::Refund => &["inflow", "credit", "credit amount", "money in", "refund", "refund amount"],
            Col::Direction => &[
                "transaction type", "debit credit", "credit debit", "dr cr", "cr dr", "debit or credit", "direction",
            ],
            Col::Account => &[
                "paid with", "paid from", "account", "account name", "payment method", "method", "card", "paid by",
                "source", "funding source", "from account", "pay method",
            ],
            Col::Memo => &["memo", "note", "notes", "comment", "comments", "reference", "details"],
            Col::Group => &["for", "category", "type", "expense type", "expense category", "kind", "purpose"],
            Col::Hsa => &["hsa", "fsa", "hsa fsa", "hsa or fsa", "account type", "tax advantaged"],
        }
    }
}

static LOOKUP: LazyLock<HashMap<&str, Col>> = LazyLock::new(|| {
    let each = Col::ALL.into_iter();
    each.flat_map(|col| col.spellings().iter().map(move |&s| (s, col)))
        .collect()
});

/// Column names that only a claims or a lab spreadsheet has
static OTHERS: LazyLock<HashSet<&str>> = LazyLock::new(|| {
    let claims = [claims::Col::Billed, claims::Col::Owe];
    let claims = claims
        .into_iter()
        .flat_map(|c| c.spellings().iter().copied());
    let labs = LAB_SPELLINGS.iter().filter(|(_, field)| {
        matches!(
            field,
            Field::Unit | Field::Range | Field::Flag | Field::Loinc
        )
    });
    claims.chain(labs.map(|&(name, _)| name)).collect()
});

/// The column a header names: as it stands, else without its notes in brackets
fn field(header: &str) -> Option<Col> {
    LOOKUP
        .get(norm(header).as_str())
        .or_else(|| LOOKUP.get(bare_header(header).as_str()))
        .copied()
}

#[derive(Clone, Copy, Default)]
struct Cols {
    /// Where each column is, by its place in [`Col::ALL`]
    at: [Option<usize>; 9],
    /// Another kind of spreadsheet's column was seen
    other: bool,
}

impl Cols {
    fn get(&self, col: Col) -> Option<usize> {
        self.at.get(col as usize).copied().flatten()
    }

    fn has(&self, col: Col) -> bool {
        self.get(col).is_some()
    }

    fn required(&self) -> usize {
        REQUIRED.iter().filter(|&&col| self.has(col)).count()
    }

    fn taken(&self) -> impl Iterator<Item = usize> {
        self.at.iter().copied().flatten()
    }
}

impl Columns for Cols {
    /// The first column of each field a header row names
    fn of<'a>(cells: impl Iterator<Item = &'a str>) -> Cols {
        let mut out = Cols::default();
        for (at, cell) in cells.enumerate() {
            match field(cell) {
                Some(col) if !out.has(col) => out.set(col, at),
                Some(_) => {}
                None => out.other |= OTHERS.contains(norm(cell).as_str()),
            }
        }
        out
    }

    fn score(&self) -> usize {
        self.required() * 10 + self.taken().count()
    }

    fn all_required(&self) -> bool {
        self.required() == REQUIRED.len()
    }
}

impl Mapped for Cols {
    type Col = Col;

    fn col(name: &str) -> Option<Col> {
        Col::ALL.into_iter().find(|c| c.name() == name)
    }

    fn set(&mut self, col: Col, at: usize) {
        if let Some(place) = self.at.get_mut(col as usize) {
            *place = Some(at);
        }
    }

    fn not_in_file(at: usize, column: Col) -> Refusal {
        Refusal::Payments(PaymentsRefusal::ColumnNotInFile { at, column })
    }
}

/// A row's cell for a column, trimmed; "" where it has none
fn cell<'a>(row: &'a Cells, cols: &Cols, col: Col) -> &'a str {
    cols.get(col).and_then(|at| row.get(at)).map_or("", strip)
}

// ------------------------------------------------------------------ what a row's words say

/// What follows "refund", or "return" where a word starts with it
fn says_refund(text: &str) -> bool {
    words::has(text, &["refund"]) || words::starts_word(text, &["return"])
}

/// Money paid back: a refund, a return or a reimbursement
fn says_back(text: &str) -> bool {
    words::has(text, &["refund", "reimburs"]) || words::starts_word(text, &["return"])
}

/// A word by which a file of even signs tells which rows are refunds
fn says_refund_word(text: &str) -> bool {
    words::has(text, &["refund", "return", "reimburs", "revers", "credit"])
}

/// No money left: the payment was declined, failed, cancelled, voided or rejected
fn says_not_made(text: &str) -> bool {
    const SAID: [&str; 6] = [
        "declined",
        "failed",
        "canceled",
        "cancelled",
        "voided",
        "rejected",
    ];
    words::anywhere(text, |rest, starts| {
        starts
            && SAID
                .iter()
                .any(|w| words::after(rest, w).is_some_and(words::ends))
    })
}

fn says_contribution(text: &str) -> bool {
    words::starts_word(text, &["contribution"])
}

fn says_deposit(text: &str) -> bool {
    words::starts_word(text, &["deposit"])
}

/// Words by which money in is put by, not paid back by a payee
fn says_put_by(text: &str) -> bool {
    const SAID: [&str; 6] = [
        "hsa",
        "fsa",
        "payroll",
        "employer",
        "employee",
        "direct deposit",
    ];
    words::anywhere(text, |rest, starts| {
        starts
            && SAID
                .iter()
                .any(|w| words::after(rest, w).is_some_and(words::ends))
    })
}

/// A contribution, or a deposit of an account that is no payee's
fn says_funds(text: &str) -> bool {
    const BY: [&str; 6] = ["hsa", "fsa", "payroll", "employer", "employee", "direct"];
    words::anywhere(text, |rest, starts| {
        starts
            && (words::after(rest, "contribution").is_some()
                || words::after_any(rest, &BY)
                    .and_then(|rest| words::after(rest, " deposit"))
                    .is_some())
    })
}

/// What follows `who`'s contribution where `rest` starts with it: "patient's contribution", "employer  contribution"
fn contribution_of<'a>(rest: &'a str, who: &str) -> Option<&'a str> {
    let rest = words::after(rest, who)?;
    let rest = ["'s", "\u{2019}s", "s"]
        .iter()
        .find_map(|tail| words::after(rest, tail))
        .unwrap_or(rest);
    let between = rest.trim_start_matches([' ', '-']);
    let gap = rest.len() - between.len();
    if !(1..=3).contains(&gap) {
        return None;
    }
    words::after(between, "contribution")
}

fn says_employers_contribution(text: &str) -> bool {
    words::anywhere(text, |rest, starts| {
        starts && contribution_of(rest, "employer").is_some()
    })
}

/// `text` with each "patient contribution" one space: what a patient pays is a payment
fn without_patients(text: &str) -> String {
    let mut out = String::with_capacity(text.len());
    let mut rest = text;
    let mut starts = true;
    while let Some(c) = rest.chars().next() {
        if starts && let Some(after) = contribution_of(rest, "patient") {
            out.push(' ');
            rest = after;
            // what was replaced ends in a letter
            starts = false;
            continue;
        }
        out.push(c);
        starts = !is_word(c);
        rest = rest.get(c.len_utf8()..).unwrap_or_default();
    }
    out
}

/// A payee as told from others: its words, without "deposit" and the numbers a bank adds
fn payee_key(payee: &str) -> String {
    let lowered = lower(payee);
    let words = lowered
        .split(|c| !is_word(c) || c == '_' || decimal(c).is_some())
        .filter(|w| !matches!(*w, "" | "deposit" | "deposits"));
    let mut out = String::new();
    for word in words {
        if !out.is_empty() {
            out.push(' ');
        }
        out.push_str(word);
    }
    out
}

/// A Transaction Type as money out (`Some(true)`) or in, where it has a known debit or credit word; none for a blank,
/// an unknown value or one with words of both
fn direction(value: &str) -> Option<bool> {
    const DEBIT: [&str; 9] = [
        "debit",
        "dr",
        "withdrawal",
        "payment",
        "purchase",
        "sale",
        "charge",
        "out",
        "outflow",
    ];
    const CREDIT: [&str; 7] = [
        "credit", "cr", "refund", "return", "deposit", "in", "inflow",
    ];
    let lowered = lower(value);
    let (mut out, mut back) = (false, false);
    for word in lowered.split(|c: char| !c.is_ascii_lowercase()) {
        let word = word
            .strip_suffix('s')
            .filter(|_| word.len() > 3)
            .unwrap_or(word);
        out |= DEBIT.contains(&word);
        back |= CREDIT.contains(&word);
    }
    (out != back).then_some(out)
}

/// "HSA" or "FSA", where a cell has one as a word
fn tax_advantaged(text: &str) -> Option<&'static str> {
    let mut found = None;
    words::anywhere(text, |rest, starts| {
        found = [("hsa", "HSA"), ("fsa", "FSA")]
            .into_iter()
            .find(|(word, _)| starts && words::after(rest, word).is_some_and(words::ends))
            .map(|(_, tag)| tag);
        found.is_some()
    });
    found
}

// ------------------------------------------------------------------ a file's rows

/// A row that was read, while its file's signs are settled
struct Row {
    d: String,
    payee: String,
    memo: String,
    group: String,
    account: String,
    hsa: Option<&'static str>,
    kind: String,
    /// The payee and memo with long numbers masked, where that changed them
    masked_payee: Option<String>,
    masked_memo: Option<String>,
    amount: f64,
    /// The amount cell as written, where it reads
    written: Option<f64>,
    /// Whether the row's own columns say which way the money went
    settled: bool,
    chosen: bool,
    /// The amount as the row's key holds it, without its sign
    was: f64,
}

impl Row {
    fn shown_payee(&self) -> &str {
        self.masked_payee.as_deref().unwrap_or(&self.payee)
    }

    fn shown_memo(&self) -> &str {
        self.masked_memo.as_deref().unwrap_or(&self.memo)
    }

    /// The payee, Transaction Type, memo and category
    fn texts(&self) -> [&str; 4] {
        [&self.payee, &self.kind, &self.memo, &self.group]
    }

    fn joined(&self) -> String {
        self.texts().join(" ")
    }

    /// The memo, payee and category, whose words a file's signs are read by
    fn said(&self) -> String {
        [&self.memo, &self.payee, &self.group]
            .map(String::as_str)
            .join(" ")
    }

    fn money_in(&self) -> bool {
        if self.settled {
            self.amount < 0.0
        } else {
            self.amount > 0.0
        }
    }

    /// Whether the amount as written is one a file's sign is read from
    fn signed(&self) -> Option<f64> {
        self.written.filter(|x| x.abs() >= NOTHING)
    }

    /// Whether a row of money in is money put into an account: by its payee and Transaction Type; by its memo and
    /// category too where its own columns or the file's sign say it is money in (`settled`)
    fn put_in(&self, settled: bool) -> bool {
        let texts: Vec<String> = self
            .texts()
            .into_iter()
            .enumerate()
            .filter(|&(n, t)| settled || n < 2 || says_employers_contribution(t))
            .map(|(_, t)| without_patients(t))
            .collect();
        let said = texts.join(" ");
        if says_back(&said) {
            return false;
        }
        says_contribution(&said)
            || says_deposit(&said)
                && (settled
                    || says_put_by(&said)
                    || texts
                        .iter()
                        .any(|t| matches!(lower(strip(t)).as_str(), "deposit" | "deposits")))
    }

    fn bytes(&self) -> usize {
        let texts = [
            &self.d,
            &self.payee,
            &self.memo,
            &self.group,
            &self.account,
            &self.kind,
        ];
        let masked = [&self.masked_payee, &self.masked_memo];
        texts
            .into_iter()
            .chain(masked.into_iter().flatten())
            .map(|t| block(t.len()))
            .sum()
    }
}

/// What the amounts of a file read by its sign say of which sign is money paid out
#[derive(Default)]
struct Tally {
    n: usize,
    negative: usize,
    /// Whether a row that says refund is negative, and whether one is positive
    said_negative: bool,
    said_positive: bool,
}

impl Tally {
    fn add(&mut self, amount: f64, says_refund: bool) {
        self.n += 1;
        self.negative += usize::from(amount < 0.0);
        self.said_negative |= says_refund && amount < 0.0;
        self.said_positive |= says_refund && amount >= 0.0;
    }

    /// Whether negative is money out, and whether that was the person's choice: else the sign most amounts have; even,
    /// the sign opposite the rows that say refund
    fn negative_is_out(&self, chosen: Option<&str>) -> (bool, bool) {
        match chosen {
            Some("negative") => return (true, true),
            Some("positive") => return (false, true),
            _ => {}
        }
        let positive = self.n - self.negative;
        if self.negative != positive {
            return (self.negative > positive, false);
        }
        (self.said_positive && !self.said_negative, false)
    }
}

/// Whether Python takes a choice of sign for one that was made
fn truthy(v: &Value) -> bool {
    match v {
        Value::Null => false,
        Value::Bool(b) => *b,
        Value::Float(x) | Value::Decimal(x, _) => *x != 0.0,
        Value::Int(n) => n.to_f64() != Some(0.0),
        Value::Str(s) => !s.is_empty(),
        Value::Array(items) => !items.is_empty(),
        Value::Object(map) => !map.is_empty(),
    }
}

/// What the caller chose, as each row asks it
struct Chosen<'a> {
    choice: &'a Object,
    every_row: bool,
    needles: Vec<String>,
}

impl Chosen<'_> {
    fn row(&self, group: &str, text: impl FnOnce() -> String) -> bool {
        if self.every_row || listed(self.choice, &[("categories", &[&clean(group, NAME_MAX)])]) {
            return true;
        }
        if self.needles.is_empty() {
            return false;
        }
        let text = spaced(&text());
        self.needles.iter().any(|needle| text.contains(needle))
    }
}

/// A payment kept, with what it is put in order by
struct Paid {
    d: String,
    payee: String,
    amount: f64,
    row: Value,
}

/// What the files read so far have given
struct Gathered {
    warn: Warnings,
    skipped: Skipped,
    /// Said after every file's columns: how each file's dates and signs were read
    later: Vec<Warning>,
    dates: Vec<(Rel, Vec<Question>)>,
    took: Vec<Rel>,
    signs: Object,
    payments: Vec<Paid>,
    /// The keys of the files read so far
    seen: HashSet<String>,
    currencies: BTreeSet<String>,
    counts: HashMap<String, usize>,
    suggestions: Suggestions,
    /// The first and last day of the rows offered
    days: Option<(String, String)>,
    anything: bool,
    total: usize,
    zero: usize,
    twice: usize,
    /// Rows left out as money put in, and deposits counted as refunds
    put_in: usize,
    paid_back: usize,
}

/// One spreadsheet under its header row
struct Sheet<'t> {
    rel: &'t str,
    text: &'t str,
    head: &'t Head<Cols>,
    cols: Cols,
}

/// What the first pass over a file's rows finds of all of them together
struct Survey {
    /// Which of the header's columns hold something
    filled: Vec<bool>,
    status: Option<usize>,
    currency: Option<usize>,
    /// Whether every cell of the Currency column is a code or a sign, so that it counts as read
    currency_read: bool,
    comma: DecimalComma,
    /// Whether the money-in column holds a number in some row
    inflow: bool,
    /// Each row's date, one after another in one text, where it has one
    dates: String,
    ends: Vec<usize>,
}

impl<'t> Sheet<'t> {
    fn reader(&self) -> Reader<'t> {
        Reader::new(body(self.text, self.head.line), self.head.delimiter)
    }

    /// The lines up to the first of the reader's
    fn before(&self) -> usize {
        self.head.line.saturating_add(1)
    }

    fn survey(&self, b: &mut Budget) -> Result<Result<Survey, Broken>, Stop> {
        let width = self.head.cells.len();
        b.hold(width)?;
        let mut filled = vec![false; width];
        let taken: Vec<usize> = self.cols.taken().collect();
        let currency = amount::currency_column(&self.head.cells, &taken);
        let status = self.head.cells.iter().enumerate().position(|(at, h)| {
            !taken.contains(&at)
                && matches!(
                    norm(h).as_str(),
                    "status" | "payment status" | "transaction status"
                )
        });
        let mut currency_read = currency.is_some();
        let (mut commas, mut points) = (false, false);
        // by either reading of the commas, which every row settles
        let mut inflow = [false; 2];
        let mut dates = String::new();
        let mut ends = Vec::new();
        let mut reader = self.reader();
        let mut buffer = Buffer::default();
        loop {
            match next_row(&mut reader, &mut buffer, self.before(), b)? {
                Ok(true) => {}
                Ok(false) => break,
                Err(broken) => return Ok(Err(broken)),
            }
            let row = &buffer.row;
            b.cells(row.len().max(1))?;
            let mut any = false;
            for (at, cell) in row.iter().enumerate() {
                if !strip(cell).is_empty() {
                    any = true;
                    if let Some(filled) = filled.get_mut(at) {
                        *filled = true;
                    }
                }
            }
            if any {
                b.row()?;
            }
            if let Some(at) = currency {
                let said = [row.get(at).unwrap_or_default().to_owned()];
                currency_read &= amount::currency_read(Some(0), [said.as_slice()]).is_some();
            }
            let paid = cell(row, &self.cols, Col::Amount);
            commas = commas || ends_in_cents(paid, ',');
            points = points || ends_in_cents(paid, '.');
            let back = cell(row, &self.cols, Col::Refund);
            for (held, comma) in inflow.iter_mut().zip([DecimalComma::No, DecimalComma::Yes]) {
                *held = *held || amount::cell(back, comma, false).is_some_and(|x| x != 0.0);
            }
            let date = cell(row, &self.cols, Col::Date);
            if !date.is_empty() {
                let room = dates.capacity();
                dates.push_str(date);
                b.hold(dates.capacity() - room)?;
                push_held(&mut ends, dates.len(), b)?;
            }
        }
        b.release(buffer.held);
        let decimal_comma = commas && !points;
        let [points_inflow, commas_inflow] = inflow;
        Ok(Ok(Survey {
            filled,
            status,
            currency,
            currency_read,
            comma: if decimal_comma {
                DecimalComma::Yes
            } else {
                DecimalComma::No
            },
            inflow: self.cols.has(Col::Refund)
                && if decimal_comma {
                    commas_inflow
                } else {
                    points_inflow
                },
            dates,
            ends,
        }))
    }

    /// How the file's dates read, with what is asked and said of them
    fn order(
        &self,
        survey: &Survey,
        a: &Ask,
        all: &mut Gathered,
        b: &mut Budget,
    ) -> Result<Order, Stop> {
        let bytes = survey.ends.len() * size_of::<[&str; 1]>();
        b.hold(bytes)?;
        let mut from = 0;
        let pairs: Vec<[&str; 1]> = survey
            .ends
            .iter()
            .map(|&end| {
                let date = survey.dates.get(from..end).unwrap_or_default();
                from = end;
                [date]
            })
            .collect();
        date_order(self.rel, pairs, bytes, a, &mut all.later, &mut all.dates, b)
    }

    /// The rows that can be payments; the chosen ones of the rest said
    fn rows(
        &self,
        survey: &Survey,
        order: &Order,
        chosen: &Chosen,
        all: &mut Gathered,
        b: &mut Budget,
    ) -> Result<Vec<Row>, Stop> {
        // the text is gone over again
        b.cells(self.text.len() / 16)?;
        let mut out = Vec::new();
        let mut reader = self.reader();
        let mut buffer = Buffer::default();
        while let Ok(true) = next_row(&mut reader, &mut buffer, self.before(), b)? {
            let cells = &buffer.row;
            if cells.iter().all(|c| strip(c).is_empty()) {
                continue;
            }
            all.total += 1;
            let line = self.before().saturating_add(reader.line());
            let at = || format!("{} line {line}", self.rel);
            let said = |cell: &str| format!("{} ({})", at(), repr(cell));
            let get = |col| cell(cells, &self.cols, col);
            let (payee, memo, group) = (get(Col::Payee), get(Col::Memo), get(Col::Group));
            let (shown_payee, shown_memo) = (masked(payee), masked(memo));
            // each chosen word is looked for in the row's text
            b.cells(chosen.needles.len())?;
            let picked = chosen.row(group, || format!("{shown_payee} {shown_memo}"));
            // a row not chosen is never warned about
            macro_rules! skip {
                ($kind:expr, $at:expr) => {{
                    if picked {
                        all.skipped.row(&mut all.warn, $kind, $at, b)?;
                    }
                    continue;
                }};
            }
            let status = survey.status.and_then(|i| cells.get(i));
            if status.is_some_and(says_not_made) {
                skip!("marked declined, failed or cancelled", at);
            }
            let raw = get(Col::Date);
            if raw.is_empty() {
                skip!("with no date", at);
            }
            let Some(t) = timestamp(raw, "", order) else {
                skip!("with a date that couldn't be read", || said(raw));
            };
            let paid = get(Col::Amount);
            let mut amount = amount::cell(paid, survey.comma, false);
            let written = amount;
            let mut was = amount::cell(paid, survey.comma, true);
            let back_cell = get(Col::Refund);
            let back = survey
                .inflow
                .then(|| amount::cell(back_cell, survey.comma, false))
                .flatten();
            let mut big = [amount, back].into_iter().flatten();
            if let Some(big) = big.find(|&x| amount::too_much(x)) {
                skip!(
                    "with an amount too large to be one (at most $1,000,000,000,000)",
                    || format!("{} ({})", at(), format_g(big, 6))
                );
            }
            let way = self
                .cols
                .has(Col::Direction)
                .then(|| direction(get(Col::Direction)))
                .flatten();
            let refunded = back.filter(|&x| x != 0.0 && amount.is_none_or(|a| a == 0.0));
            let mut settled = true;
            let value = match (refunded, amount) {
                // money in, in a column of its own: a refund
                (Some(back), _) => {
                    was = amount::cell(back_cell, survey.comma, true);
                    -back.abs()
                }
                (None, Some(x)) if !paid.is_empty() => {
                    if survey.inflow {
                        // money out, in its own column, however it's written
                        x.abs()
                    } else if let Some(out) = way {
                        if out { x.abs() } else { -x.abs() }
                    } else {
                        settled = false;
                        x
                    }
                }
                _ => skip!("with no amount that could be read", || said(paid)),
            };
            amount = Some(value);
            if clean(payee, PAYEE_MAX).is_empty() {
                skip!("with no payee", at);
            }
            if picked {
                let column: Vec<String> = survey
                    .currency
                    .and_then(|i| cells.get(i))
                    .map(str::to_owned)
                    .into_iter()
                    .collect();
                let amounts = [paid, back_cell];
                all.currencies
                    .extend(amount::row_currencies(&column, Some(0), &amounts));
            }
            let (payee_masked, memo_masked) = (shown_payee != payee, shown_memo != memo);
            let row = Row {
                d: first(&t, 10).to_owned(),
                payee: payee.to_owned(),
                memo: memo.to_owned(),
                group: group.to_owned(),
                account: get(Col::Account).to_owned(),
                hsa: tax_advantaged(get(Col::Hsa)),
                kind: get(Col::Direction).to_owned(),
                masked_payee: payee_masked.then_some(shown_payee),
                masked_memo: memo_masked.then_some(shown_memo),
                amount: amount.unwrap_or_default(),
                written,
                settled,
                chosen: picked,
                was: was.unwrap_or_default().abs(),
            };
            b.hold(row.bytes())?;
            push_held(&mut out, row, b)?;
        }
        b.release(buffer.held);
        Ok(out)
    }
}

/// How a file's amounts were read
struct Reading {
    /// Whether amounts not settled by their row are turned round: negative is money paid out
    flip: bool,
    /// Each row: money in that is a payee's money coming back
    back: Vec<bool>,
    /// Each row: money that is neither a payment nor a refund
    added: Vec<bool>,
}

/// What a file's money in and out by payee is made of
#[derive(Default)]
struct Flows<'a> {
    into: HashMap<&'a str, Vec<f64>>,
    out: HashMap<&'a str, Vec<f64>>,
}

impl Flows<'_> {
    /// The payees whose deposits are their money coming back: those the file also has money out to, where the deposit
    /// is the only one or they add up to no more than that
    fn came_back(&self) -> HashSet<&str> {
        let mut back = HashSet::new();
        for (&payee, into) in &self.into {
            let Some(out) = self.out.get(payee) else {
                continue;
            };
            let no_more =
                into.len() == 1 || sum(into.iter().copied()) <= sum(out.iter().copied()) + NOTHING;
            if !payee.is_empty() && no_more {
                back.insert(payee);
            }
        }
        back
    }

    /// Whether nobody is paid but those the money in is from
    fn alone(&self) -> bool {
        self.out.keys().all(|payee| self.into.contains_key(payee))
    }
}

/// Which sign is money out in a file, for the file as a whole: its own columns, else most of its amounts as written.
/// Every row read decides, chosen or not; what is said is said of the chosen ones.
fn read_signs(
    rel: &str,
    rows: &[Row],
    money_out: Option<&Value>,
    all: &mut Gathered,
    b: &mut Budget,
) -> Result<Reading, Stop> {
    let chosen = match money_out {
        Some(Value::Object(map)) => map.get(rel),
        other => other,
    };
    let said_chosen = match chosen {
        Some(Value::Str(s)) => Some(s.as_str()),
        _ => None,
    };
    // what is held of each row here: its payee's key, its amount and two flags
    let text: usize = rows.iter().map(|r| r.payee.len()).sum();
    b.hold(text * 2 + rows.len() * 160)?;
    let keys: Vec<String> = rows.iter().map(|r| payee_key(&r.payee)).collect();
    let mut flows = Flows::default();
    let mut rest = Tally::default();
    for (row, key) in rows.iter().zip(&keys) {
        let text: usize = row.texts().iter().map(|t| t.len()).sum();
        b.cells(text / 16)?;
        if row.amount != 0.0 {
            let joined = row.joined();
            let (side, ruled_out) = if row.money_in() {
                (&mut flows.into, says_funds(&joined))
            } else {
                (&mut flows.out, says_contribution(&joined))
            };
            if !ruled_out {
                side.entry(key.as_str()).or_default().push(row.amount.abs());
            }
        }
        if let Some(x) = row.signed()
            && !row.put_in(true)
        {
            let said = row.said();
            let x = if says_refund(&said) { x.abs() } else { x };
            rest.add(x, says_refund_word(&said));
        }
    }
    let came_back = flows.came_back();
    let back: Vec<bool> = rows
        .iter()
        .zip(&keys)
        .map(|(r, key)| {
            r.money_in()
                && came_back.contains(key.as_str())
                && !says_funds(&without_patients(&r.joined()))
        })
        .collect();
    let minus =
        (chosen.is_some_and(truthy) || !flows.alone()) && rest.negative_is_out(said_chosen).0;
    let added: Vec<bool> = rows
        .iter()
        .zip(&back)
        .map(|(r, &back)| {
            if r.money_in() {
                !back && r.put_in(r.settled || minus)
            } else {
                !r.settled
                    && r.amount < 0.0
                    && (says_contribution(&without_patients(&r.payee))
                        || says_employers_contribution(&format!("{} {}", r.memo, r.group)))
            }
        })
        .collect();
    let mut flip = false;
    if !rows.iter().all(|r| r.settled) {
        let mut every = Tally::default();
        // the rows read by the file's sign, and those of them chosen, by sign
        let (mut loose, mut negative, mut positive) = (0, 0, 0);
        let (mut mine, mut mine_negative, mut mine_positive) = (0, 0, 0);
        for (r, _) in rows.iter().zip(&added).filter(|(_, added)| !**added) {
            if let Some(x) = r.signed() {
                every.add(x, says_refund_word(&r.said()));
            }
            if !r.settled && r.amount.abs() >= NOTHING {
                let (below, above) = (usize::from(r.amount < 0.0), usize::from(r.amount > 0.0));
                loose += 1;
                negative += below;
                positive += above;
                if r.chosen {
                    mine += 1;
                    mine_negative += below;
                    mine_positive += above;
                }
            }
        }
        let (minus_out, picked) = every.negative_is_out(said_chosen);
        flip = minus_out;
        let out = if flip { "negative" } else { "positive" };
        let n = if flip { mine_positive } else { mine_negative };
        let others = if flip { positive } else { negative };
        // some rows' Transaction Type said which they are
        let some = loose < every.n;
        let said = rows.iter().any(|r| r.chosen);
        if said && (others > 0 || picked || some) {
            let sign: Object = [
                ("out", Value::Str(out.to_owned())),
                ("payments", super::count(mine - n)),
                ("refunds", super::count(n)),
                ("chosen", Value::Bool(picked)),
            ]
            .into_iter()
            .collect();
            b.hold(block(rel.len()) + 512)?;
            all.signs.insert(rel.to_owned(), Value::Object(sign));
        }
        let refunds = if n == 1 {
            "the other one as a refund".to_owned()
        } else {
            format!("the other {n} as refunds")
        };
        let and_refunds = if n > 0 {
            format!(", and {refunds}.")
        } else {
            ".".to_owned()
        };
        let chosen_words = ", as chosen in the review";
        let warning = if !said {
            None
        } else if some {
            let (s, were) = if mine == 1 {
                ("", "was")
            } else {
                ("s", "were")
            };
            let same = if flip {
                every.negative
            } else {
                every.n - every.negative
            };
            let why = if picked {
                chosen_words.to_owned()
            } else if 2 * same != every.n {
                format!(", as most of the file's amounts are {out}")
            } else {
                String::new()
            };
            Some(format!(
                "{rel}: {mine} row{s} with a blank or unknown Transaction Type {were} read by the file's signs, {out} \
                 amounts as money paid out{why}{and_refunds}"
            ))
        } else if picked {
            Some(format!(
                "{rel}: {out} amounts were read as money paid out{chosen_words}{and_refunds}"
            ))
        } else if flip && others == 0 {
            let other = if added.contains(&true) { "other " } else { "" };
            Some(format!(
                "{rel}: every {other}amount is negative, as a bank or budgeting app writes money paid out, so they \
                 were read as payments."
            ))
        } else if n > 0 && flip {
            let positive = if n == 1 {
                "one positive as a refund".to_owned()
            } else {
                format!("other {n} positive as refunds")
            };
            Some(format!(
                "{rel}: most amounts are negative, as a bank or budgeting app writes money paid out, so they were \
                 read as payments and the {positive}."
            ))
        } else if flip {
            Some(format!(
                "{rel}: most amounts are negative, as a bank or budgeting app writes money paid out, so they were \
                 read as payments."
            ))
        } else if n > 0 {
            Some(if n == 1 {
                format!("{rel}: 1 amount is negative, read as a refund.")
            } else {
                format!("{rel}: {n} amounts are negative, read as refunds.")
            })
        } else {
            None
        };
        if let Some(warning) = warning {
            b.hold(block(warning.len()))?;
            all.later.push(Warning::Plain(warning));
        }
    }
    b.release(text * 2 + rows.len() * 160);
    Ok(Reading { flip, back, added })
}

/// What a set takes for one key beside the key's own block
const SEEN_BYTES: usize = 64;

/// A payment's object and its places in the lists it is put in order and answered by
const PAID_BYTES: usize = 160;

/// The payments of one file's rows
fn keep(
    rows: &[Row],
    reading: &Reading,
    chosen: &Chosen,
    all: &mut Gathered,
    b: &mut Budget,
) -> Result<(), Stop> {
    // counted file by file: ":2" is a second one within a file
    let (mut keys, mut olds) = (Keys::new(NAME), Keys::new(NAME));
    let mut mine: Vec<String> = Vec::new();
    let mut counted = 0;
    for ((r, &back), &added) in rows.iter().zip(&reading.back).zip(&reading.added) {
        let turned = reading.flip && !r.settled;
        let amount = round_to(if turned { -r.amount } else { r.amount }, 2);
        let payee = r.shown_payee();
        let account = masked_account(&r.account);
        let memo = r.shown_memo();
        // as a version before this one read it
        let read_as = round_to(if amount < 0.0 { -r.was } else { r.was }, 2);
        let was = format_fixed(read_as, 2);
        // what the two counts of keys hold until the file is done
        b.hold(2 * (block(40) + SEEN_BYTES))?;
        counted += 2 * (block(40) + SEEN_BYTES);
        let key = keys.key(&[&r.d, payee, &was, &account, memo]);
        let old = olds.key(&[&r.d, &r.payee, &was, &r.account, &r.memo]);
        if amount.abs() < NOTHING {
            // a split's own row in Actual Budget, a $0 line
            all.zero += usize::from(r.chosen);
            continue;
        }
        if all.seen.contains(&key) {
            all.twice += usize::from(r.chosen);
            continue;
        }
        b.hold(block(key.len()) + SEEN_BYTES)?;
        mine.push(key.clone());
        let group = clean(&r.group, NAME_MAX);
        match &mut all.days {
            Some((from, to)) => {
                if r.d < *from {
                    from.clone_from(&r.d);
                }
                if r.d > *to {
                    to.clone_from(&r.d);
                }
            }
            None => all.days = Some((r.d.clone(), r.d.clone())),
        }
        let text = format!("{payee} {memo}");
        b.cells(all.suggestions.words() + text.len() / 16)?;
        all.suggestions.text(&text);
        if !group.is_empty() {
            if let Some(n) = all.counts.get_mut(&group) {
                *n += 1;
            } else {
                b.hold(block(group.len()) + SEEN_BYTES)?;
                all.counts.insert(group.clone(), 1);
            }
        }
        if !r.chosen {
            continue;
        }
        if chosen.every_row && added {
            all.put_in += 1;
            continue;
        }
        all.paid_back += usize::from(chosen.every_row && amount < 0.0 && back && r.put_in(true));
        let shown = clean(payee, PAYEE_MAX);
        let mut row: Object = [
            ("d", Value::Str(r.d.clone())),
            ("payee", Value::Str(shown.clone())),
            ("group", Value::Str(group_of(&group, &[memo, payee]))),
            ("amount", Value::Float(amount)),
            ("account", Value::Str(clean(&account, ACCOUNT_MAX))),
            ("memo", Value::Str(clean(memo, MEMO_MAX))),
            ("est", Value::Bool(false)),
            ("key", Value::Str(key.clone())),
        ]
        .into_iter()
        .collect();
        if old != key {
            row.insert(BEFORE, Value::Str(old));
        }
        if was != format_fixed(amount, 2) {
            let reread: Object = [("amount", Value::Float(read_as))].into_iter().collect();
            row.insert(REREAD, Value::Object(reread));
        }
        if let Some(tag) = r.hsa {
            row.insert("hsa", Value::Str(tag.to_owned()));
        }
        let row = Value::Object(row);
        b.answer(weight(&row) + PAID_BYTES)?;
        let paid = Paid {
            d: r.d.clone(),
            payee: lower(&shown),
            amount,
            row,
        };
        b.hold(block(paid.d.len()) + block(paid.payee.len()))?;
        push_held(&mut all.payments, paid, b)?;
    }
    all.seen.extend(mine);
    b.release(counted);
    Ok(())
}

fn read_sheet(
    rel: &Rel,
    text: &str,
    a: &Ask,
    chosen: &Chosen,
    all: &mut Gathered,
    b: &mut Budget,
) -> Result<Option<Refusal>, Stop> {
    let head = match header::<Cols>(text, b)? {
        // Python fails on the whole upload here
        Err(broken) => return Err(broken.refusal(rel).into()),
        Ok(None) => return Ok(Some(Refusal::Empty { rel: rel.clone() })),
        Ok(Some(head)) => head,
    };
    let cols = match mapped(&head, &a.named, b)? {
        Ok(cols) => cols,
        Err(refusal) => {
            b.release(head.held);
            return Ok(Some(refusal));
        }
    };
    if !cols.all_required() {
        let missing = REQUIRED.into_iter().filter(|&c| !cols.has(c));
        // the header's cells stay held, in the refusal
        return Ok(Some(Refusal::Payments(PaymentsRefusal::MissingColumns {
            rel: rel.clone(),
            missing: missing.collect(),
            cells: head.cells,
        })));
    }
    let before = b.held();
    let sheet = Sheet {
        rel,
        text,
        head: &head,
        cols,
    };
    let survey = match sheet.survey(b)? {
        Ok(survey) => survey,
        Err(broken) => {
            b.give_back(before);
            b.release(head.held);
            return Ok(Some(broken.refusal(rel)));
        }
    };
    let mut read: HashSet<usize> = cols.taken().collect();
    read.extend(survey.status);
    read.extend(survey.currency.filter(|_| survey.currency_read));
    // Actual Budget's own columns, which change no payment
    read.extend(head.cells.iter().enumerate().filter_map(|(at, h)| {
        let kept = matches!(
            norm(h).as_str(),
            "cleared" | "reconciled" | "category group" | "split amount"
        );
        kept.then_some(at)
    }));
    claims::not_read(&mut all.warn, rel, &head.cells, &survey.filled, &read);
    // the sentence of the columns not read
    b.hold(3 * 1024 + rel.len())?;
    let order = sheet.order(&survey, a, all, b)?;
    let rows = sheet.rows(&survey, &order, chosen, all, b)?;
    // what the survey held: a mark for each column, and the dates
    let ends = survey.ends.capacity() * size_of::<usize>();
    b.release(head.cells.len() + survey.dates.capacity() + ends);
    b.release(head.held);
    all.anything |= !rows.is_empty();
    let money_out = a.money_out.as_ref().map(crate::import::MoneyOut::value);
    let reading = read_signs(rel, &rows, money_out, all, b)?;
    keep(&rows, &reading, chosen, all, b)?;
    b.release(rows.iter().map(Row::bytes).sum::<usize>() + rows.capacity() * size_of::<Row>());
    all.took.push(rel.clone());
    Ok(None)
}

pub const IMPORTER: Importer = Importer {
    name: NAME,
    label: "Payments spreadsheet (CSV)",
    detect,
    parse,
    reads: Some(reads),
    refusal: None,
    own: None,
    exports: None,
    flags: Flags {
        asks_dates: true,
        money_out: true,
        chooses: Some("csv"),
        all_first: true,
        remembers: Some(&["categories", "words"]),
        ..Flags::NONE
    },
    brings: Some(&["outOfPocket"]),
    kinds: Some(&[]),
};

/// 0.85 with a date, payee and amount column and none of a claims or lab spreadsheet's; 0.1 with the amount and one
/// of the other two, to offer the choosing of columns
fn detect(files: &Files, a: &Ask, b: &mut Budget) -> Result<f64, Stop> {
    let mut best: f64 = 0.0;
    for (_, file) in spreadsheets(files) {
        b.next_file();
        let text = match head_text(file, b) {
            Err(Stop::Unreadable) if a.edition == Edition::Server => continue,
            other => other?,
        };
        // what is read to recognise a file is too short to hold a cell the reader fails on
        let Ok(Some(cols)) = head_columns::<Cols>(&text, b)? else {
            continue;
        };
        let score = match cols.required() {
            _ if cols.other => 0.0,
            3 => 0.85,
            2 if cols.has(Col::Amount) => 0.1,
            _ => 0.0,
        };
        best = best.max(score);
    }
    Ok(best)
}

/// The files parse reads: those whose column names it knows
fn reads(files: &Files, a: &Ask, b: &mut Budget) -> Result<Vec<Rel>, Stop> {
    let mut out = Vec::new();
    for (rel, file) in spreadsheets(files) {
        b.next_file();
        let text = match head_text(file, b) {
            Err(Stop::Unreadable) if a.edition == Edition::Server => continue,
            Err(Stop::Refused(Refusal::NotText { .. })) => continue,
            other => other?,
        };
        if let Ok(Some(cols)) = head_columns::<Cols>(&text, b)?
            && cols.all_required()
        {
            out.push(rel.clone());
        }
    }
    Ok(out)
}

fn said(w: Warning) -> String {
    match w {
        Warning::Plain(text)
        | Warning::Check(text)
        | Warning::NotRead { text, .. }
        | Warning::LeftOut { text, .. } => text,
    }
}

/// The upload's payments, with what can be chosen from and what was chosen
fn parse(files: &Files, a: &Ask, b: &mut Budget) -> Result<Read, Stop> {
    let none = Object::default();
    let sent = match a.choose.as_ref().map(crate::import::Choice::value) {
        Some(Value::Object(choice)) => choice,
        _ => &none,
    };
    let chosen = Chosen {
        choice: sent,
        every_row: sent.get(ALL) != Some(&Value::Bool(false)),
        needles: needles(sent),
    };
    let mut all = Gathered {
        warn: Warnings::new(),
        skipped: Skipped::default(),
        later: Vec::new(),
        dates: Vec::new(),
        took: Vec::new(),
        signs: Object::default(),
        payments: Vec::new(),
        seen: HashSet::new(),
        currencies: BTreeSet::new(),
        counts: HashMap::new(),
        suggestions: Suggestions::new(&a.hints),
        days: None,
        anything: false,
        total: 0,
        zero: 0,
        twice: 0,
        put_in: 0,
        paid_back: 0,
    };
    let mut refused: Vec<(Rel, Refusal)> = Vec::new();
    for (rel, file) in spreadsheets(files) {
        b.next_file();
        let refusal = with_text(rel, file, b, |text, b| {
            read_sheet(rel, text, a, &chosen, &mut all, b)
        })?;
        if let Some(refusal) = refusal {
            refused.push((rel.clone(), refusal));
        }
    }
    if all.took.is_empty() {
        let none = || Refusal::Payments(PaymentsRefusal::NoSpreadsheet);
        return Err(none_took(refused, none).into());
    }
    say_not_read(refused, a.edition, &mut all.warn, b)?;
    for warning in all.later {
        all.warn.add(warning);
    }
    if !all.anything {
        let said = all.warn.list().into_iter().map(said).collect();
        return Err(Refusal::Payments(PaymentsRefusal::NoneRead { said }).into());
    }
    if let Some(said) = currency_said(&all.currencies) {
        all.warn.add(said);
    }
    if all.twice > 0 {
        let s = if all.twice == 1 { "" } else { "s" };
        all.warn.add(Warning::Plain(format!(
            "Left out {} payment{s} that another file of this upload has too.",
            all.twice
        )));
    }
    if all.put_in > 0 {
        let (s, says) = if all.put_in == 1 {
            ("", "s")
        } else {
            ("s", "")
        };
        all.warn.add(Warning::Check(format!(
            "Left out {} row{s} that say{says} contribution or deposit, as money put into an HSA or another account, \
             or taken back from it, isn't a payment for care. If one is a payment, choose Change, untick Every row is \
             care and choose its words.",
            all.put_in
        )));
    }
    if all.paid_back > 0 {
        let (s, them) = if all.paid_back == 1 {
            ("", "it")
        } else {
            ("s", "them")
        };
        all.warn.add(Warning::Check(format!(
            "Counted {} deposit{s} as money paid back, as the file also has money paid to the same payee. Check \
             {them}: money put into an account isn't a refund.",
            all.paid_back
        )));
    }
    let mut payments = all.payments;
    payments.sort_by(|a, b| {
        a.d.cmp(&b.d)
            .then_with(|| a.payee.cmp(&b.payee))
            .then_with(|| a.amount.total_cmp(&b.amount))
    });
    let kept = payments.len();
    let payments: Vec<Value> = payments.into_iter().map(|p| p.row).collect();
    let lists = if !all.counts.is_empty() {
        let counts = all.counts.iter().map(|(name, n)| (name.as_str(), *n));
        vec![offer(
            "categories",
            "Categories",
            counts,
            &Default::default(),
        )]
    } else {
        Vec::new()
    };
    let every_row: Object = [
        ("key", Value::Str(ALL.to_owned())),
        ("label", Value::Str("Every row is care".to_owned())),
        ("on", Value::Bool(true)),
    ]
    .into_iter()
    .collect();
    let days = all.days.iter().flat_map(|(from, to)| [from, to]);
    let offered = choices(
        all.total,
        days.map(String::as_str),
        lists,
        vec![Value::Object(every_row)],
        all.suggestions.offered(),
    );
    let mut echoed = Object::default();
    for key in ["categories", "words"] {
        if let Some(value) = sent.get(key) {
            echoed.insert(key, value.clone());
        }
    }
    echoed.insert(ALL, Value::Bool(chosen.every_row));
    let left_out = [all.zero, all.twice, all.put_in];
    let left_out: Vec<(usize, &str)> = left_out.into_iter().zip(LEFT_OUT).collect();
    let choice = applied(Value::Object(echoed), all.total, kept, &left_out);
    let paid: Object = [("payments", Value::Array(payments))].into_iter().collect();
    let data: Object = [
        ("events", Value::Array(Vec::new())),
        ("details", Value::Object(Object::default())),
        ("labs", Value::Array(Vec::new())),
        ("costs", Value::Array(Vec::new())),
        ("outOfPocket", Value::Object(paid)),
    ]
    .into_iter()
    .collect();
    Ok(Read {
        data: Data::Value(Value::Object(data)),
        warnings: all.warn.list(),
        dates: all.dates,
        took: all.took,
        choices: Some(Offered::new(offered)),
        choice: Some(choice),
        signs: (!all.signs.is_empty()).then(|| Signs::new(Value::Object(all.signs))),
        ..Read::default()
    })
}

#[cfg(test)]
#[path = "../../../tests/unit/payments_csv.rs"]
mod tests;

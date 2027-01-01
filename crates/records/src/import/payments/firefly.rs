//! Payments from a Firefly III transactions export (0.4.2's `payments_firefly`): one row a transaction, whose type says
//! which way the money went. A withdrawal is a payment and a deposit a refund; the amount's sign isn't read, and
//! transfers and balance entries are never payments.
//!
//! A file's text is gone over twice, first for how many rows it has and which currency most of them are in, then for
//! the rows themselves. No row is held: what is kept is its key, the names offered and the payments chosen.

use std::collections::{BTreeMap, BTreeSet, HashMap, HashSet};

use pycompat::csv::{Reader, Row as Cells};
use pycompat::json::{Object, Value};
use pycompat::text::{first, join_words, lower, strip, upper};

use crate::Edition;
use crate::import::claims::shared::{currency_said, push_held, truthy, weight};
use crate::import::csv::header::spreadsheets;
use crate::import::csv::rows::{Broken, Buffer, Skipped, next_row};
use crate::import::csv::text::{head_text, read_text};
use crate::import::csv::warnings::Warnings;
use crate::import::{
    Ask, Budget, Data, Files, Flags, Importer, Offered, Open, Read, Refusal, Rel, Stop, Warning,
};
use crate::keys::source::{Field, hash_a};
use crate::labs::days::{impossible_said, says_a_date, ymd};
use crate::labs::row::block;

use super::{
    Keys, MAX_ROWS, NAME_MAX, Payment, PaymentsRefusal, applied, choices, clean, masked,
    masked_account, offer, payment,
};

const NAME: &str = "payments-firefly";

/// The names offered to choose rows by: each list's key and label
const LISTS: [(&str, &str); 3] = [
    ("categories", "Categories"),
    ("tags", "Tags"),
    ("budgets", "Budgets"),
];

/// The switch by which deposits under the names chosen are refunds
const DEPOSITS: (&str, &str) = ("deposits", "Count deposits in these as refunds");

/// The rows left out that the review counts
const LEFT_OUT: [&str; 5] = [
    "transfers",
    "balance entries",
    "in another currency",
    "of another type",
    "listed twice in the upload",
];
const TRANSFERS: usize = 0;
const BALANCE_ENTRIES: usize = 1;
const OTHER_CURRENCY: usize = 2;
const OTHER_TYPE: usize = 3;
const TWICE: usize = 4;

/// The types that are balance entries
const BALANCES: [&str; 3] = ["opening balance", "reconciliation", "liability credit"];

/// The largest amount that is money, in cents
const MAX_CENTS: u64 = 100_000_000_000_000;

/// What a set or map takes for one entry beside its texts
const ENTRY_BYTES: usize = 64;

/// What one name offered takes beside its text, while it is counted and while the list is made
const NAME_BYTES: usize = 200;

/// A payment's object and its places in the lists it is put in order and answered by
const PAID_BYTES: usize = 160;

/// The columns that are read
#[derive(Clone, Copy)]
enum Col {
    Journal,
    Group,
    Type,
    Currency,
    Amount,
    Date,
    Description,
    Source,
    Destination,
    Category,
    Tags,
    Budget,
}

impl Col {
    const ALL: [Col; 12] = [
        Col::Journal,
        Col::Group,
        Col::Type,
        Col::Currency,
        Col::Amount,
        Col::Date,
        Col::Description,
        Col::Source,
        Col::Destination,
        Col::Category,
        Col::Tags,
        Col::Budget,
    ];

    /// The column's name in the header row, as compared
    fn name(self) -> &'static str {
        match self {
            Col::Journal => "journal_id",
            Col::Group => "group_id",
            Col::Type => "type",
            Col::Currency => "currency_code",
            Col::Amount => "amount",
            Col::Date => "date",
            Col::Description => "description",
            Col::Source => "source_name",
            Col::Destination => "destination_name",
            Col::Category => "category",
            Col::Tags => "tags",
            Col::Budget => "budget",
        }
    }

    /// Whether a file is a Firefly III export only with this column
    fn needed(self) -> bool {
        !matches!(self, Col::Currency | Col::Budget)
    }
}

/// Where each column is: the first of its name in the header row
#[derive(Default)]
struct Cols([Option<usize>; 12]);

impl Cols {
    /// The columns of a header row; each cell's name is counted
    fn of(header: &Cells, b: &mut Budget) -> Result<Cols, Stop> {
        let mut out = Cols::default();
        for (at, cell) in header.iter().enumerate() {
            b.cells(1 + cell.len() / 16)?;
            let name = lower(strip(cell));
            let col = Col::ALL.into_iter().find(|c| c.name() == name);
            if let Some(place) = col.and_then(|c| out.0.get_mut(c as usize))
                && place.is_none()
            {
                *place = Some(at);
            }
        }
        Ok(out)
    }

    fn has(&self, col: Col) -> bool {
        self.0.get(col as usize).is_some_and(Option::is_some)
    }

    /// A row's cell for a column as written; "" where it has none
    fn cell<'a>(&self, row: &'a Cells, col: Col) -> &'a str {
        let at = self.0.get(col as usize).copied().flatten();
        at.and_then(|at| row.get(at)).unwrap_or_default()
    }
}

/// Whether the first line of `text` is the header row of a Firefly III export
fn is_header(text: &str, b: &mut Budget) -> Result<bool, Stop> {
    let line = text.split('\n').next().unwrap_or_default();
    let mut row = Cells::default();
    // a line the reader fails on names no column
    if !matches!(Reader::new(line, ',').read(&mut row, usize::MAX), Ok(true)) {
        return Ok(false);
    }
    let cols = Cols::of(&row, b)?;
    Ok(Col::ALL.into_iter().all(|c| !c.needed() || cols.has(c)))
}

/// Whether a file starts as a Firefly III export does. One that isn't text doesn't; one that can't be read is passed
/// over on the server and stops the read on the phone.
fn is_export(file: &dyn Open, edition: Edition, b: &mut Budget) -> Result<bool, Stop> {
    let text = match head_text(file, b) {
        Err(Stop::Unreadable) if edition == Edition::Server => return Ok(false),
        Err(Stop::Refused(Refusal::NotText { .. })) => return Ok(false),
        other => other?,
    };
    is_header(&text, b)
}

/// 0.95, above a payments spreadsheet's, where a spreadsheet's first line is a Firefly III export's header
fn detect(files: &Files, a: &Ask, b: &mut Budget) -> Result<f64, Stop> {
    for (_, file) in spreadsheets(files) {
        b.next_file();
        if is_export(file, a.edition, b)? {
            return Ok(0.95);
        }
    }
    Ok(0.0)
}

// ------------------------------------------------------------------ amounts

/// The cents of an amount written as an optional sign, up to 13 digits and, after a point, up to 12 more, without its
/// sign and rounded half up; none for anything else
fn cents(text: &str) -> Option<u64> {
    let unsigned = text.strip_prefix(['-', '+']).unwrap_or(text);
    let (whole, part) = match unsigned.split_once('.') {
        Some((whole, part)) => (whole, Some(part)),
        None => (unsigned, None),
    };
    let digits = |s: &str, most: usize| {
        (1..=most).contains(&s.len()) && s.bytes().all(|b| b.is_ascii_digit())
    };
    if !digits(whole, 13) || !part.is_none_or(|p| digits(p, 12)) {
        return None;
    }
    let mut part = part
        .unwrap_or_default()
        .bytes()
        .map(|b| u64::from(b - b'0'));
    let mut out = whole.parse::<u64>().ok()?;
    for _ in 0..2 {
        out = out * 10 + part.next().unwrap_or_default();
    }
    Some(out + u64::from(part.next().is_some_and(|next| next >= 5)))
}

/// Cents as the number a payment holds, the nearest there is
fn dollars(cents: u64, refund: bool) -> f64 {
    let sign = if refund { "-" } else { "" };
    let written = format!("{sign}{}.{:02}", cents / 100, cents % 100);
    written.parse().unwrap_or_default()
}

// ------------------------------------------------------------------ what was chosen

struct Chosen<'a> {
    /// The choice as it was sent
    sent: Value,
    /// The names chosen from each of [`LISTS`]
    names: [HashSet<&'a str>; 3],
    deposits: bool,
}

impl<'a> Chosen<'a> {
    fn new(sent: &'a Value) -> Chosen<'a> {
        let none = || Value::Object(Object::default());
        let map = match sent {
            Value::Object(map) => Some(map),
            _ => None,
        };
        let names = LISTS.map(|(key, _)| match map.and_then(|m| m.get(key)) {
            Some(Value::Array(names)) => names
                .iter()
                .filter_map(|name| match name {
                    Value::Str(name) => Some(name.as_str()),
                    _ => None,
                })
                .collect(),
            _ => HashSet::new(),
        });
        Chosen {
            sent: map.map_or_else(none, |m| Value::Object(m.clone())),
            names,
            deposits: map.and_then(|m| m.get(DEPOSITS.0)).is_some_and(truthy),
        }
    }

    /// Whether a name of the row is in a chosen list
    fn picks(&self, names: &Names) -> bool {
        let [categories, tags, budgets] = &self.names;
        categories.contains(names.category.as_str())
            || names.tags.iter().any(|tag| tags.contains(tag.as_str()))
            || budgets.contains(names.budget.as_str())
    }
}

/// A row's category, tags and budget, cleaned as they are offered, so that a name chosen matches its own row
struct Names {
    category: String,
    tags: BTreeSet<String>,
    budget: String,
    /// What the tags hold of the budget
    held: usize,
}

impl Names {
    fn of(cols: &Cols, row: &Cells, b: &mut Budget) -> Result<Names, Stop> {
        let written = cols.cell(row, Col::Tags);
        let (category, budget) = (cols.cell(row, Col::Category), cols.cell(row, Col::Budget));
        let bytes = category.len() + written.len() + budget.len();
        b.cells(bytes / 16)?;
        b.copies(4 * bytes)?;
        let mut held = 0;
        let mut tags = BTreeSet::new();
        for tag in written.split(',') {
            b.cells(1)?;
            let tag = clean(tag, NAME_MAX);
            if !tag.is_empty() {
                let more = block(tag.len()) + ENTRY_BYTES;
                if tags.insert(tag) {
                    b.hold(more)?;
                    held += more;
                }
            }
        }
        Ok(Names {
            category: clean(category, NAME_MAX),
            tags,
            budget: clean(budget, NAME_MAX),
            held,
        })
    }
}

/// How many rows have each name of one list
#[derive(Default)]
struct Counts(HashMap<String, usize>);

impl Counts {
    fn add(&mut self, name: &str, b: &mut Budget) -> Result<(), Stop> {
        if let Some(n) = self.0.get_mut(name) {
            *n += 1;
        } else {
            b.hold(2 * block(name.len()) + NAME_BYTES)?;
            self.0.insert(name.to_owned(), 1);
        }
        Ok(())
    }

    fn offered(self, (key, label): (&str, &str)) -> Value {
        let counts = self.0.iter().map(|(name, n)| (name.as_str(), *n));
        offer(key, label, counts, &BTreeMap::new())
    }
}

// ------------------------------------------------------------------ a file's rows

/// A payment chosen, with what it is put in order by
struct Paid {
    d: String,
    payee: String,
    amount: f64,
    row: Value,
}

/// What the files read so far have given
struct Gathered<'c> {
    chosen: Option<Chosen<'c>>,
    warn: Warnings,
    skipped: Skipped,
    impossible: Vec<String>,
    /// The keys of the rows read so far
    seen: HashSet<String>,
    counts: [Counts; 3],
    /// Rows of every file
    total: usize,
    /// The first and last day of the rows
    days: Option<(String, String)>,
    left: [usize; 5],
    payments: Vec<Paid>,
    currencies: BTreeSet<String>,
    took: Vec<Rel>,
}

/// A row's currency code, as compared
fn code(cols: &Cols, row: &Cells) -> String {
    upper(strip(cols.cell(row, Col::Currency)))
}

fn blank(row: &Cells) -> bool {
    row.iter().all(|c| strip(c).is_empty())
}

/// A row the reader fails on, in this importer's words
fn broken(rel: &str, row: Broken) -> Stop {
    match row.refusal(rel) {
        Refusal::BrokenRow { rel, line, words } => {
            Refusal::Payments(PaymentsRefusal::FireflyBroken { rel, line, words }).into()
        }
        other => other.into(),
    }
}

/// One export's text
struct Sheet<'t> {
    rel: &'t str,
    text: &'t str,
}

impl<'t> Sheet<'t> {
    /// Gives `each` the columns and every row under the header row that holds something, with the line it ends on. The
    /// `first` time the text is gone over, its cells are counted.
    fn rows(
        &self,
        first: bool,
        b: &mut Budget,
        mut each: impl FnMut(&Cols, &Cells, usize, &mut Budget) -> Result<(), Stop>,
    ) -> Result<(), Stop> {
        let mut reader = Reader::new(self.text, ',');
        let mut buffer = Buffer::default();
        let mut next = |buffer: &mut Buffer, b: &mut Budget| {
            let read = next_row(&mut reader, buffer, 0, b)?;
            let line = reader.line();
            read.map(|read| read.then_some(line))
                .map_err(|row| broken(self.rel, row))
        };
        if next(&mut buffer, b)?.is_some() {
            let cols = Cols::of(&buffer.row, b)?;
            while let Some(line) = next(&mut buffer, b)? {
                if first {
                    b.cells(buffer.row.len().max(1))?;
                }
                if !blank(&buffer.row) {
                    each(&cols, &buffer.row, line, b)?;
                }
            }
        }
        b.release(buffer.held);
        Ok(())
    }

    /// The first pass: the rows counted against the most an upload may have, and the file's currency, which is the code
    /// most rows give, of those given as often the one that sorts first
    fn survey(&self, all: &mut Gathered, b: &mut Budget) -> Result<Option<String>, Stop> {
        let mut codes: HashMap<String, usize> = HashMap::new();
        let mut held = 0;
        self.rows(true, b, |cols, row, _, b| {
            if all.total >= MAX_ROWS {
                let rel = self.rel.to_owned();
                return Err(Refusal::Payments(PaymentsRefusal::FireflyTooMany { rel }).into());
            }
            all.total += 1;
            b.row()?;
            b.cells(cols.cell(row, Col::Currency).len() / 16)?;
            let code = code(cols, row);
            if code.is_empty() {
                return Ok(());
            }
            if let Some(n) = codes.get_mut(&code) {
                *n += 1;
            } else {
                let more = block(code.capacity()) + ENTRY_BYTES;
                b.hold(more)?;
                held += more;
                codes.insert(code, 1);
            }
            Ok(())
        })?;
        let most = codes
            .into_iter()
            .min_by(|a, b| b.1.cmp(&a.1).then_with(|| a.0.cmp(&b.0)));
        b.release(held);
        Ok(most.map(|(code, _)| code))
    }

    /// The second pass: each row read, and where it was chosen, made a payment
    fn read(&self, currency: Option<&str>, all: &mut Gathered, b: &mut Budget) -> Result<(), Stop> {
        // the text is gone over again
        b.cells(self.text.len() / 16)?;
        self.rows(false, b, |cols, row, line, b| {
            self.row(cols, row, line, currency, all, b)
        })
    }

    fn row(
        &self,
        cols: &Cols,
        row: &Cells,
        line: usize,
        currency: Option<&str>,
        all: &mut Gathered,
        b: &mut Budget,
    ) -> Result<(), Stop> {
        let at = || format!("{} line {line}", self.rel);
        let written = cols.cell(row, Col::Date);
        let cell = cols.cell(row, Col::Amount);
        b.cells((written.len() + cell.len()) / 16)?;
        let raw = strip(written);
        let noted = all.impossible.len();
        let day = ymd(raw, Some(&mut all.impossible));
        if let Some(date) = all.impossible.get(noted) {
            b.hold(block(date.len()) + size_of::<String>() * 2)?;
        }
        if let Some(day) = &day {
            match &mut all.days {
                Some((from, to)) => {
                    if day < from {
                        from.clone_from(day);
                    }
                    if day > to {
                        to.clone_from(day);
                    }
                }
                None => all.days = Some((day.clone(), day.clone())),
            }
        }
        let cell = strip(cell);
        let amount = cents(cell);
        let mut left_out = |kind| all.skipped.row(&mut all.warn, kind, at, b);
        let (day, amount) = match (day, amount) {
            // a date not on the calendar is said once for the upload
            (None, _) if says_a_date(raw) => return Ok(()),
            (None, _) => return left_out("with a date that couldn't be read"),
            (Some(_), _) if cell.is_empty() || amount == Some(0) => {
                return left_out("with no amount");
            }
            (Some(_), None) => return left_out("with an amount that couldn't be read"),
            (Some(_), Some(amount)) if amount > MAX_CENTS => {
                return left_out("with an amount too large to be one (at most $1,000,000,000,000)");
            }
            (Some(day), Some(amount)) => (day, amount),
        };

        let (group, journal) = (cols.cell(row, Col::Group), cols.cell(row, Col::Journal));
        let (kind, currency_cell) = (cols.cell(row, Col::Type), cols.cell(row, Col::Currency));
        let texts = group.len() + journal.len() + kind.len() + currency_cell.len();
        b.cells(texts / 16)?;
        b.copies(4 * texts)?;
        let key = hash_a(
            NAME,
            &[Field::Text(group), Field::Text(journal), Field::Text(&day)],
        );
        let twice = all.seen.contains(&key);
        if !twice {
            b.hold(block(key.len()) + ENTRY_BYTES)?;
            all.seen.insert(key.clone());
        }
        let kind = join_words(&lower(kind));
        let own = code(cols, row);
        let same = own.is_empty() || currency == Some(own.as_str());
        let out = kind == "withdrawal";
        if !(out || kind == "deposit") || !same || twice {
            if all.chosen.is_some() {
                let why = if kind == "transfer" {
                    TRANSFERS
                } else if BALANCES.contains(&kind.as_str()) {
                    BALANCE_ENTRIES
                } else if !(out || kind == "deposit") {
                    OTHER_TYPE
                } else if !same {
                    OTHER_CURRENCY
                } else {
                    TWICE
                };
                if let Some(n) = all.left.get_mut(why) {
                    *n += 1;
                }
            }
            return Ok(());
        }

        let names = Names::of(cols, row, b)?;
        let [categories, tags, budgets] = &mut all.counts;
        categories.add(&names.category, b)?;
        for tag in &names.tags {
            tags.add(tag, b)?;
        }
        budgets.add(&names.budget, b)?;
        let picked = all
            .chosen
            .as_ref()
            .is_some_and(|c| (out || c.deposits) && c.picks(&names));
        b.release(names.held);
        if !picked {
            return Ok(());
        }
        let own = first(&own, 3);
        if !all.currencies.contains(own) {
            b.hold(block(own.len()) + ENTRY_BYTES)?;
            all.currencies.insert(own.to_owned());
        }
        let amount = dollars(amount, !out);
        match paid_to(cols, row, out, b)?.payment(&day, amount, &key) {
            Some(payment) => keep(day, amount, payment, all, b),
            None => Ok(()),
        }
    }
}

/// Who a chosen row pays or is paid by: a withdrawal goes to its destination and is paid with its source, a deposit
/// comes from its source into its destination; a blank payee is the description
struct Parties<'a> {
    payee: String,
    account: String,
    memo: String,
    category: &'a str,
}

fn paid_to<'a>(
    cols: &Cols,
    row: &'a Cells,
    out: bool,
    b: &mut Budget,
) -> Result<Parties<'a>, Stop> {
    let (source, destination) = (
        cols.cell(row, Col::Source),
        cols.cell(row, Col::Destination),
    );
    let (payee, account) = if out {
        (destination, source)
    } else {
        (source, destination)
    };
    let (description, category) = (
        cols.cell(row, Col::Description),
        cols.cell(row, Col::Category),
    );
    let texts = [payee, account, description, category];
    let bytes: usize = texts.iter().map(|t| t.len()).sum();
    // each is cleaned, masked and searched for the kind of payment
    b.cells(bytes / 16)?;
    b.copies(8 * bytes)?;
    let memo = masked(description);
    let payee = masked(strip(payee));
    Ok(Parties {
        payee: if payee.is_empty() {
            memo.clone()
        } else {
            payee
        },
        account: masked_account(account),
        memo,
        category,
    })
}

impl Parties<'_> {
    fn payment(&self, d: &str, amount: f64, key: &str) -> Option<Value> {
        let row = Payment {
            d,
            payee: &self.payee,
            amount,
            account: &self.account,
            memo: &self.memo,
            category: self.category,
            hsa: None,
            key: Some(key),
        };
        // the key is Firefly III's own, so none is made of the row
        payment(row, &mut Keys::new(NAME))
    }
}

fn keep(
    d: String,
    amount: f64,
    row: Value,
    all: &mut Gathered,
    b: &mut Budget,
) -> Result<(), Stop> {
    let payee = match &row {
        Value::Object(payment) => match payment.get("payee") {
            Some(Value::Str(payee)) => lower(payee),
            _ => String::new(),
        },
        _ => String::new(),
    };
    b.answer(weight(&row) + PAID_BYTES)?;
    b.hold(block(d.len()) + block(payee.len()))?;
    let paid = Paid {
        d,
        payee,
        amount,
        row,
    };
    push_held(&mut all.payments, paid, b)
}

// ------------------------------------------------------------------ the upload

/// The files of the upload that are exports, and what is said of each of the rest
fn exports<'f>(
    files: &'f Files,
    a: &Ask,
    warn: &mut Warnings,
    b: &mut Budget,
) -> Result<Vec<(&'f Rel, &'f dyn Open)>, Stop> {
    let mut out = Vec::new();
    for (rel, file) in spreadsheets(files) {
        b.next_file();
        if is_export(file, a.edition, b)? {
            out.push((rel, file));
        }
    }
    let read: HashSet<&Rel> = out.iter().map(|(rel, _)| *rel).collect();
    let mut rest: Vec<&Rel> = files
        .iter()
        .map(|(rel, _)| rel)
        .filter(|rel| !read.contains(rel))
        .collect();
    rest.sort();
    for rel in rest {
        let text = format!("Not read: {rel} isn't a Firefly III transactions export.");
        b.hold(block(text.len()) + block(rel.len()) + size_of::<Warning>() * 2)?;
        warn.add(Warning::NotRead {
            text,
            file: rel.clone(),
            why: false,
        });
    }
    Ok(out)
}

fn read_export(rel: &Rel, file: &dyn Open, all: &mut Gathered, b: &mut Budget) -> Result<(), Stop> {
    let most = b.limits().file_bytes;
    if file.size().map_err(|_| Stop::Unreadable)? > most {
        return Err(Refusal::TooLarge {
            rel: rel.clone(),
            most,
        }
        .into());
    }
    b.next_file();
    let text = read_text(file, b)?;
    let sheet = Sheet { rel, text: &text };
    let currency = sheet.survey(all, b)?;
    sheet.read(currency.as_deref(), all, b)?;
    b.release(text.len());
    b.hold(block(rel.len()) + size_of::<Rel>() * 2)?;
    all.took.push(rel.clone());
    Ok(())
}

/// The upload's exports: what there is to choose from and, where a choice was made, the payments chosen
fn parse(files: &Files, a: &Ask, b: &mut Budget) -> Result<Read, Stop> {
    let sent = a
        .choose
        .as_ref()
        .map(crate::import::Choice::value)
        .filter(|sent| **sent != Value::Null);
    let mut all = Gathered {
        chosen: sent.map(Chosen::new),
        warn: Warnings::new(),
        skipped: Skipped::default(),
        impossible: Vec::new(),
        seen: HashSet::new(),
        counts: Default::default(),
        total: 0,
        days: None,
        left: [0; 5],
        payments: Vec::new(),
        currencies: BTreeSet::new(),
        took: Vec::new(),
    };
    let found = exports(files, a, &mut all.warn, b)?;
    if found.is_empty() {
        return Err(Refusal::Payments(PaymentsRefusal::NoFirefly).into());
    }
    for (rel, file) in found {
        read_export(rel, file, &mut all, b)?;
    }
    b.copies_done();

    let lists: Vec<Value> = all
        .counts
        .into_iter()
        .zip(LISTS)
        .map(|(counts, list)| counts.offered(list))
        .collect();
    let deposits: Object = [
        ("key", Value::Str(DEPOSITS.0.to_owned())),
        ("label", Value::Str(DEPOSITS.1.to_owned())),
        ("on", Value::Bool(true)),
    ]
    .into_iter()
    .collect();
    let days = all.days.iter().flat_map(|(from, to)| [from, to]);
    let offered = choices(
        all.total,
        days.map(String::as_str),
        lists,
        vec![Value::Object(deposits)],
        Value::Null,
    );

    let mut warnings = all.warn.list();
    let mut payments = all.payments;
    payments.sort_by(|a, b| {
        a.d.cmp(&b.d)
            .then_with(|| a.payee.cmp(&b.payee))
            .then_with(|| a.amount.total_cmp(&b.amount))
    });
    let kept = payments.len();
    let payments: Vec<Value> = payments.into_iter().map(|p| p.row).collect();
    let choice = all.chosen.map(|chosen| {
        warnings.extend(currency_said(&all.currencies));
        let left: Vec<(usize, &str)> = all.left.into_iter().zip(LEFT_OUT).collect();
        applied(chosen.sent, all.total, kept, &left)
    });
    warnings.extend(impossible_said(&all.impossible));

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
    let mut read = Read {
        data: Data::Value(Value::Object(data)),
        warnings,
        took: all.took,
        choices: Some(Offered::new(offered)),
        choice,
        ..Read::default()
    };
    read.notes.impossible = all.impossible;
    Ok(read)
}

pub const IMPORTER: Importer = Importer {
    name: NAME,
    label: "Firefly III",
    detect,
    parse,
    reads: None,
    refusal: None,
    own: None,
    exports: None,
    flags: Flags {
        chooses: Some("firefly"),
        ..Flags::NONE
    },
    brings: Some(&["outOfPocket"]),
    kinds: Some(&[]),
};

#[cfg(test)]
#[path = "../../../tests/unit/payments_firefly.rs"]
mod tests;

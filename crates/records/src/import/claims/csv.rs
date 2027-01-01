//! Claims from a spreadsheet: one row a claim or a line of one, columns for the date of service, the provider, the
//! amount billed, what the plan paid and what is owed, and more (0.4.2's `claims_csv`).
//!
//! Rows that share a claim number are one claim. Files are read one after another and a file's text is given back once
//! its rows are read; what is kept of each row stays held until the claims are made.

use std::collections::{BTreeSet, HashMap, HashSet};
use std::sync::LazyLock;

use indexmap::IndexMap;
use pycompat::csv::{Reader, Row as Cells};
use pycompat::json::{Value, py_str};
use pycompat::number::round_to;
use pycompat::repr::repr;
use pycompat::text::{first, join_words, split, strip, title, upper};

use crate::Edition;
use crate::import::csv::header::{bare_header, spreadsheets};
use crate::import::csv::rows::{
    Broken, Buffer, Columns, Head, Skipped, body, date_order, ends_in_cents, head_columns, header,
    next_row, none_took, say_not_read, with_text,
};
use crate::import::csv::text::head_text;
use crate::import::csv::warnings::Warnings;
use crate::import::{
    Ask, Budget, Column, Data, Files, Flags, Importer, Open, Question, Read, Refusal, Rel, Stop,
    Warning,
};
use crate::keys::source::{Field, hash_a};
use crate::labs::dates::{Order, timestamp};
use crate::labs::number::DecimalComma;
use crate::labs::row::{block, norm};

use super::amount;
use super::refusal::ClaimsRefusal;
use super::shared::{
    Claims, Cost, Entry, Row, TAKEN_BACK_BYTES, care_category, currency_said, int, nice_drug,
    push_held, row_bytes, says_denied, stage, sum,
};

const NAME: &str = "claims-csv";

/// The plan's name where neither the file nor the caller gives one
const INSURER: &str = "Insurance";

/// Columns named of those not read, and the characters of each name
const NAMED: usize = 12;
const NAME_CHARS: usize = 60;

/// A column a claims spreadsheet can have
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Col {
    Date,
    End,
    Provider,
    Billed,
    Paid,
    Owe,
    Ded,
    Status,
    Claim,
    Desc,
    Code,
    Kind,
    Insurer,
}

/// The columns a file can't be read without, as a refusal names them
const REQUIRED: [Col; 5] = [Col::Date, Col::Provider, Col::Billed, Col::Paid, Col::Owe];

impl Col {
    pub(crate) const ALL: [Col; 13] = [
        Col::Date,
        Col::End,
        Col::Provider,
        Col::Billed,
        Col::Paid,
        Col::Owe,
        Col::Ded,
        Col::Status,
        Col::Claim,
        Col::Desc,
        Col::Code,
        Col::Kind,
        Col::Insurer,
    ];

    /// The name the column has in a mapping
    pub(crate) fn name(self) -> &'static str {
        match self {
            Col::Date => "date",
            Col::End => "end",
            Col::Provider => "provider",
            Col::Billed => "billed",
            Col::Paid => "paid",
            Col::Owe => "owe",
            Col::Ded => "ded",
            Col::Status => "status",
            Col::Claim => "claim",
            Col::Desc => "desc",
            Col::Code => "code",
            Col::Kind => "kind",
            Col::Insurer => "insurer",
        }
    }

    /// The column as a sentence names it
    pub(crate) fn described(self) -> &'static str {
        match self {
            Col::Date => "the date of service",
            Col::Provider => "the provider",
            Col::Billed => "the amount billed",
            Col::Paid => "what the plan paid",
            Col::Owe => "what you owe",
            other => other.name(),
        }
    }

    /// The headers that name the column, as compared
    #[rustfmt::skip]
    pub(crate) fn spellings(self) -> &'static [&'static str] {
        match self {
            Col::Date => &[
                "date", "date of service", "service date", "dos", "date s of service", "service from",
                "service from date", "from date", "service start date", "start date", "date of visit", "visit date",
                "service begin date", "first date of service", "claim date", "date received", "date of care",
            ],
            Col::End => &[
                "to date", "service to", "service to date", "service end date", "end date", "last date of service",
                "through date", "thru date",
            ],
            Col::Provider => &[
                "provider", "provider name", "doctor", "physician", "facility", "rendering provider",
                "billing provider", "servicing provider", "provider facility", "paid to", "payee", "seen by",
                "pharmacy", "vendor", "provider or facility", "doctor facility",
            ],
            Col::Billed => &[
                "billed", "amount billed", "billed amount", "total billed", "billed charges", "charges", "charge",
                "total charges", "total charge", "amount charged", "charged", "provider charges", "provider billed",
                "submitted", "submitted charges", "amount submitted", "billed charge", "charge amount",
            ],
            Col::Paid => &[
                "plan paid", "insurance paid", "paid by plan", "health plan paid", "plan pays", "plan paid amount",
                "paid", "paid amount", "amount paid", "insurer paid", "benefit paid", "benefits paid",
                "paid by insurance", "insurance payment", "plan payment", "plan responsibility", "your plan paid",
                "plan paid provider", "amount plan paid", "insurance paid amount", "plan discount and payment",
            ],
            Col::Owe => &[
                "member owes", "you owe", "your share", "patient responsibility", "your responsibility",
                "member responsibility", "amount you owe", "patient owes", "you may owe", "what you owe",
                "member liability", "patient pays", "your cost", "out of pocket", "patient balance", "member pays",
                "your total cost", "member cost", "patient responsibility amount", "patient share", "member share",
                "you pay", "amount owed", "your portion", "patient portion", "total you owe", "you may be billed",
                "member responsibility amount",
            ],
            Col::Ded => &[
                "deductible", "toward deductible", "toward the deductible", "applied to deductible",
                "applied to the deductible", "deductible applied", "deductible amount", "amount applied to deductible",
                "your deductible", "member deductible", "deductible paid", "paid toward deductible", "deductible met",
            ],
            Col::Status => &["status", "claim status", "claim state", "processing status"],
            Col::Claim => &[
                "claim", "claim id", "claim number", "claim no", "claim ref", "claim reference", "claim num",
                "claim nbr", "claim identifier", "reference number", "eob number",
            ],
            Col::Desc => &[
                "description", "service", "services", "service description", "procedure", "procedure description",
                "description of service", "type of service", "service type", "details", "drug", "drug name",
                "medication", "item", "service provided", "treatment",
            ],
            Col::Code => &[
                "code", "cpt", "cpt code", "procedure code", "hcpcs", "hcpcs code", "service code", "revenue code",
                "cpt hcpcs", "cpt hcpcs code", "billing code",
            ],
            Col::Kind => &["claim type", "type", "kind", "type of claim", "benefit type", "coverage type"],
            Col::Insurer => &[
                "insurer", "insurance", "plan", "payer", "payor", "health plan", "carrier", "plan name",
                "insurance company", "insurance plan",
            ],
        }
    }
}

static LOOKUP: LazyLock<HashMap<&str, Col>> = LazyLock::new(|| {
    let each = Col::ALL.into_iter();
    each.flat_map(|col| col.spellings().iter().map(move |&s| (s, col)))
        .collect()
});

fn looked_up(name: &str) -> Option<Col> {
    LOOKUP.get(name).copied()
}

/// The column a header names: as it stands, else without its notes in brackets, else without the words that say it is
/// an amount
pub(crate) fn field(header: &str) -> Option<Col> {
    looked_up(&norm(header)).or_else(|| {
        let bare = bare_header(header);
        looked_up(&bare).or_else(|| {
            let words: Vec<&str> = split(&bare)
                .filter(|w| !matches!(*w, "amount" | "amt" | "total"))
                .collect();
            looked_up(&words.join(" "))
        })
    })
}

/// Where each column is, by its place in [`Col::ALL`]
#[derive(Clone, Copy, Default)]
struct Cols([Option<usize>; 13]);

impl Cols {
    fn get(&self, col: Col) -> Option<usize> {
        self.0.get(col as usize).copied().flatten()
    }

    fn set(&mut self, col: Col, at: usize) {
        if let Some(place) = self.0.get_mut(col as usize) {
            *place = Some(at);
        }
    }

    fn taken(&self) -> impl Iterator<Item = usize> {
        self.0.iter().copied().flatten()
    }
}

/// The columns with those chosen by hand over them; each name looked up in the header is counted
fn mapped(
    head: &Head<Cols>,
    named: &[(String, Column)],
    b: &mut Budget,
) -> Result<Result<Cols, Refusal>, Stop> {
    let mut cols = head.cols;
    for (name, column) in named {
        let Some(col) = Col::ALL.into_iter().find(|c| c.name() == name) else {
            continue;
        };
        let at = match column {
            Column::At(at) if *at < head.cells.len() => *at,
            Column::At(at) => {
                let column = ClaimsRefusal::ColumnNotInFile {
                    at: *at,
                    column: col,
                };
                return Ok(Err(Refusal::Claims(column)));
            }
            Column::Named(said) if said.is_empty() => continue,
            Column::Named(said) => {
                b.cells(head.cells.len())?;
                let exact = head.cells.iter().position(|c| strip(c) == strip(said));
                let found = exact.or_else(|| {
                    let said = norm(said);
                    head.cells.iter().position(|c| norm(c) == said)
                });
                let Some(found) = found else {
                    let name = said.clone();
                    return Ok(Err(Refusal::NoSuchColumn { name }));
                };
                found
            }
        };
        cols.set(col, at);
    }
    Ok(Ok(cols))
}

impl Columns for Cols {
    /// The first column of each field a header row names
    fn of<'a>(cells: impl Iterator<Item = &'a str>) -> Cols {
        let mut out = Cols::default();
        for (at, cell) in cells.enumerate() {
            if let Some(col) = field(cell)
                && out.get(col).is_none()
            {
                out.set(col, at);
            }
        }
        out
    }

    fn all_required(&self) -> bool {
        REQUIRED.iter().all(|&col| self.get(col).is_some())
    }

    /// How well a row names the columns
    fn score(&self) -> usize {
        let required = REQUIRED.iter().filter(|&&col| self.get(col).is_some());
        required.count() * 10 + self.0.iter().flatten().count()
    }
}

/// A row's cell for a column, trimmed; "" where it has none
fn cell<'a>(row: &'a Cells, cols: &Cols, col: Col) -> &'a str {
    cols.get(col).and_then(|at| row.get(at)).map_or("", strip)
}

/// Says which of a spreadsheet's columns weren't read: those that hold something (`filled`, by place) and are none of
/// those `read`. The first few are named.
pub(crate) fn not_read(
    warn: &mut Warnings,
    rel: &str,
    header: &[String],
    filled: &[bool],
    read: &HashSet<usize>,
) {
    let mut names = header
        .iter()
        .zip(filled)
        .enumerate()
        .filter(|&(at, (name, &filled))| filled && !read.contains(&at) && !strip(name).is_empty())
        .map(|(_, (name, _))| name);
    let shown: Vec<String> = names
        .by_ref()
        .take(NAMED)
        .map(|name| first(&join_words(name), NAME_CHARS).to_owned())
        .collect();
    if shown.is_empty() {
        return;
    }
    let more = names.count();
    let s = if shown.len() + more == 1 { "" } else { "s" };
    let mut said = shown.join(", ");
    if more > 0 {
        said.push_str(&format!(" and {more} more"));
    }
    warn.add(Warning::Plain(format!(
        "{rel}: column{s} not read: {said}."
    )));
}

/// Whether a row's kind says it is a pharmacy's: "pharm", "drug", "prescription", or "rx" as a word, in any case
fn says_pharmacy(kind: &str) -> bool {
    // ignoring case as Python's patterns do: the long s is an s, and the dotted and dotless i are an i
    let folded: String = kind
        .chars()
        .map(|c| match c {
            'ſ' => 's',
            'İ' | 'ı' => 'i',
            other => other.to_ascii_lowercase(),
        })
        .collect();
    let word = |c: Option<char>| c.is_some_and(pycompat::text::is_word);
    ["pharm", "drug", "prescription"]
        .iter()
        .any(|w| folded.contains(w))
        || folded.match_indices("rx").any(|(at, _)| {
            let (before, from) = folded.split_at_checked(at).unwrap_or_default();
            !word(before.chars().next_back()) && !word(from.chars().nth(2))
        })
}

/// What is kept of a row that counts
struct Kept {
    /// The file it is in, by its place among those read
    file: usize,
    line: usize,
    row: Row,
    end: Option<String>,
    provider: String,
    kind: String,
    insurer: String,
    claim: String,
    ded: Option<f64>,
    /// Billed, paid, owe and the deductible as releases up to 0.4.0 read them
    was: [Option<f64>; 4],
}

const AMOUNTS: [(Col, &str); 4] = [
    (Col::Billed, "billed"),
    (Col::Paid, "paid"),
    (Col::Owe, "owe"),
    (Col::Ded, "ded"),
];

/// The row as Python writes the list of its values, by which of two files that tie is chosen
fn written(k: &Kept) -> String {
    let text = |s: &str| Value::Str(s.to_owned());
    let number = |x: Option<f64>| x.map_or(Value::Null, Value::Float);
    let was = AMOUNTS.iter().zip(k.was);
    let was = was.filter_map(|(&(_, name), x)| Some((name, Value::Float(x?))));
    let values = vec![
        text(&k.row.t),
        k.end.as_deref().map_or(Value::Null, text),
        text(&k.provider),
        text(&k.row.desc),
        text(&k.row.code),
        k.row.status.clone(),
        text(&k.kind),
        text(&k.insurer),
        text(&k.claim),
        number(k.row.billed),
        number(k.row.paid),
        number(k.row.owe),
        number(k.ded),
        Value::Object(was.collect()),
    ];
    py_str(&Value::Array(values))
}

/// What the files read so far have given
#[derive(Default)]
struct Gathered {
    warn: Warnings,
    skipped: Skipped,
    /// Said after every file's columns: how each file's dates were read
    checks: Vec<Warning>,
    rows: Vec<Kept>,
    dates: Vec<(Rel, Vec<Question>)>,
    took: Vec<Rel>,
    currencies: BTreeSet<String>,
}

/// What the first pass over a file's rows finds of all of them together
struct Survey {
    /// Which of the header's columns hold something
    filled: Vec<bool>,
    /// The Currency column
    currency: Option<usize>,
    /// Whether every cell of it is a code or a sign, so that it counts as read
    currency_read: bool,
    comma: DecimalComma,
    /// Each row's date and last date, where it has either, one after another in one text
    dates: String,
    ends: Vec<(usize, usize)>,
}

/// One spreadsheet under its header row
struct Sheet<'t> {
    rel: &'t str,
    text: &'t str,
    head: &'t Head<Cols>,
    cols: Cols,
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
        let currency =
            amount::currency_column(&self.head.cells, &self.cols.taken().collect::<Vec<_>>());
        let mut currency_read = currency.is_some();
        let (mut commas, mut points) = (false, false);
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
            for (col, _) in AMOUNTS {
                let text = cell(row, &self.cols, col);
                commas = commas || ends_in_cents(text, ',');
                points = points || ends_in_cents(text, '.');
            }
            let date = cell(row, &self.cols, Col::Date);
            let end = cell(row, &self.cols, Col::End);
            if !date.is_empty() || !end.is_empty() {
                let room = dates.capacity();
                dates.push_str(date);
                let middle = dates.len();
                dates.push_str(end);
                b.hold(dates.capacity() - room)?;
                push_held(&mut ends, (middle, dates.len()), b)?;
            }
        }
        b.release(buffer.held);
        let comma = if commas && !points {
            DecimalComma::Yes
        } else {
            DecimalComma::No
        };
        Ok(Ok(Survey {
            filled,
            currency,
            currency_read,
            comma,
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
        let bytes = survey.ends.len() * size_of::<[&str; 2]>();
        b.hold(bytes)?;
        let mut from = 0;
        let pairs: Vec<[&str; 2]> = survey
            .ends
            .iter()
            .map(|&(middle, end)| {
                let pair = [
                    survey.dates.get(from..middle).unwrap_or_default(),
                    survey.dates.get(middle..end).unwrap_or_default(),
                ];
                from = end;
                pair
            })
            .collect();
        date_order(
            self.rel,
            pairs,
            bytes,
            a,
            &mut all.checks,
            &mut all.dates,
            b,
        )
    }

    /// Every row that counts, kept; the rest said
    fn rows(
        &self,
        survey: &Survey,
        order: &Order,
        several: bool,
        all: &mut Gathered,
        b: &mut Budget,
    ) -> Result<(), Stop> {
        // the text is gone over again
        b.cells(self.text.len() / 16)?;
        let file = all.took.len();
        let mut reader = self.reader();
        let mut buffer = Buffer::default();
        while let Ok(true) = next_row(&mut reader, &mut buffer, self.before(), b)? {
            let row = &buffer.row;
            if row.iter().all(|c| strip(c).is_empty()) {
                continue;
            }
            let line = self.before().saturating_add(reader.line());
            let at = || format!("{} line {line}", self.rel);
            let said = |cell: &str| format!("{} ({})", at(), repr(cell));
            let get = |col| cell(row, &self.cols, col);
            let raw = get(Col::Date);
            if raw.is_empty() {
                let kind = "with no date of service";
                all.skipped.row(&mut all.warn, kind, at, b)?;
                continue;
            }
            let Some(t) = timestamp(raw, "", order) else {
                let kind = "with a date that couldn't be read";
                all.skipped.row(&mut all.warn, kind, || said(raw), b)?;
                continue;
            };
            // an empty deductible says none, where the others are $0
            let read = |before| {
                AMOUNTS.map(|(col, _)| {
                    let text = get(col);
                    (col != Col::Ded || !text.is_empty())
                        .then(|| amount::cell(text, survey.comma, before))
                })
            };
            let now = read(false);
            let unread = AMOUNTS.iter().zip(now).find(|(_, x)| *x == Some(None));
            if let Some((&(col, _), _)) = unread {
                let kind = "with an amount that couldn't be read";
                all.skipped.row(&mut all.warn, kind, || said(get(col)), b)?;
                continue;
            }
            let now = now.map(Option::flatten);
            let big = AMOUNTS.iter().zip(now);
            let mut big = big.filter(|(_, x)| x.is_some_and(amount::too_much));
            if let Some((&(col, _), _)) = big.next() {
                let kind = "with an amount too large to be one (at most $1,000,000,000,000)";
                all.skipped.row(&mut all.warn, kind, || said(get(col)), b)?;
                continue;
            }
            let column: Vec<String> = survey
                .currency
                .and_then(|i| row.get(i))
                .map(str::to_owned)
                .into_iter()
                .collect();
            let amounts = AMOUNTS.map(|(col, _)| get(col));
            let currencies = amount::row_currencies(&column, Some(0), &amounts);
            all.currencies.extend(currencies);
            let end = get(Col::End);
            let [billed, paid, owe, ded] = now;
            let mut kept = Kept {
                file,
                line,
                row: Row {
                    t,
                    status: Value::Str(get(Col::Status).to_owned()),
                    billed,
                    paid,
                    owe,
                    desc: get(Col::Desc).to_owned(),
                    code: get(Col::Code).to_owned(),
                    denied: false,
                    written: String::new(),
                },
                end: timestamp(end, "", order).filter(|_| !end.is_empty()),
                provider: get(Col::Provider).to_owned(),
                kind: get(Col::Kind).to_owned(),
                insurer: get(Col::Insurer).to_owned(),
                claim: get(Col::Claim).to_owned(),
                ded,
                was: read(true).map(Option::flatten),
            };
            // files are compared only where there are several
            if several {
                kept.row.written = written(&kept);
            }
            let texts = [&kept.provider, &kept.kind, &kept.insurer];
            let mut bytes = row_bytes(&kept.claim, &kept.row);
            bytes += texts.iter().map(|t| block(t.len())).sum::<usize>();
            bytes += kept.end.as_ref().map_or(0, |e| block(e.len()));
            b.hold(bytes)?;
            push_held(&mut all.rows, kept, b)?;
        }
        b.release(buffer.held);
        Ok(())
    }
}

/// Reads one file into `all`; why it wasn't, where that is the file's alone
fn read_file(
    rel: &Rel,
    file: &dyn Open,
    several: bool,
    a: &Ask,
    all: &mut Gathered,
    b: &mut Budget,
) -> Result<Option<Refusal>, Stop> {
    with_text(rel, file, b, |text, b| {
        read_sheet(rel, text, several, a, all, b)
    })
}

fn read_sheet(
    rel: &Rel,
    text: &str,
    several: bool,
    a: &Ask,
    all: &mut Gathered,
    b: &mut Budget,
) -> Result<Option<Refusal>, Stop> {
    let head = match header(text, b)? {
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
        let missing = REQUIRED.into_iter().filter(|&c| cols.get(c).is_none());
        // the header's cells stay held, in the refusal
        return Ok(Some(Refusal::Claims(ClaimsRefusal::MissingColumns {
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
    read.extend(survey.currency.filter(|_| survey.currency_read));
    not_read(&mut all.warn, rel, &head.cells, &survey.filled, &read);
    b.hold(NAMED * 4 * NAME_CHARS + rel.len())?;
    let order = sheet.order(&survey, a, all, b)?;
    sheet.rows(&survey, &order, several, all, b)?;
    // what the survey held: a mark for each column, and the dates
    let ends = survey.ends.capacity() * size_of::<(usize, usize)>();
    b.release(head.cells.len() + survey.dates.capacity() + ends);
    b.release(head.held);
    all.took.push(rel.clone());
    Ok(None)
}

/// What a row takes while the claims are told apart and put in order: its places in their lists and tables
const GROUPED_BYTES: usize = 220;

/// Which claim a row is of
#[derive(PartialEq, Eq, Hash)]
enum Group<'a> {
    Claim(&'a str, &'a str),
    Row(usize, usize),
}

/// What tells one claim without a number from another
type Same<'a> = (&'a str, &'a str, &'a str, &'a str, [u64; 3]);

fn same(k: &Kept) -> Same<'_> {
    // 0.0 and -0.0 are one
    let bits = |x: Option<f64>| (x.unwrap_or_default() + 0.0).to_bits();
    (
        &k.row.t,
        &k.provider,
        &k.row.desc,
        &k.row.code,
        [bits(k.row.billed), bits(k.row.paid), bits(k.row.owe)],
    )
}

fn dead(out: &Claims, k: &Kept) -> bool {
    out.dead(&k.row.status, &k.row.t, k.row.billed, k.row.owe)
}

/// The claims of the rows kept, each settled and added: claim numbers first, then rows without one, a voided one after
/// those that count
fn claims(
    rows: &[Kept],
    files: &[Rel],
    default_insurer: &str,
    b: &mut Budget,
) -> Result<Claims, Stop> {
    b.hold(rows.len().saturating_mul(GROUPED_BYTES))?;
    let negative = |x: Option<f64>| x.unwrap_or_default() < 0.0;
    let taken_back = rows
        .iter()
        .filter(|k| negative(k.row.billed) || negative(k.row.owe));
    b.hold(taken_back.count().saturating_mul(TAKEN_BACK_BYTES))?;
    let file = |k: &Kept| files.get(k.file).map_or("", String::as_str);
    let mut groups: IndexMap<Group, Vec<&Kept>> = IndexMap::new();
    for k in rows {
        let group = if k.claim.is_empty() {
            Group::Row(k.file, k.line)
        } else {
            Group::Claim(&k.insurer, &k.claim)
        };
        groups.entry(group).or_default().push(k);
    }
    let mut out = Claims::new(NAME, ("row", "rows"));
    let every: Vec<(&str, &Row)> = groups
        .values()
        .flatten()
        .map(|k| (file(k), &k.row))
        .collect();
    out.over(&every);
    drop(every);
    // (whether a number's, the rows that count)
    let mut settled: Vec<(bool, Vec<&Kept>)> = Vec::with_capacity(groups.len());
    for (group, came) in groups {
        let pairs: Vec<(&str, &Row)> = came.iter().map(|k| (file(k), &k.row)).collect();
        let kept = out.settled(&pairs, false, b)?;
        let kept = kept.into_iter().filter_map(|at| came.get(at).copied());
        settled.push((matches!(group, Group::Claim(..)), kept.collect()));
    }
    // a claim with no number goes by its content, and the first added has it: the furthest along, but not a voided one
    // that a file has live as well, sent again
    let mut live = HashSet::new();
    let mut void = HashSet::new();
    for (numbered, rows) in &settled {
        if let (false, Some(k)) = (numbered, rows.first()) {
            let of = if dead(&out, k) { &mut void } else { &mut live };
            of.insert((k.file, same(k)));
        }
    }
    let resent: HashSet<Same> = live.intersection(&void).map(|&(_, same)| same).collect();
    let mut turns: Vec<(u8, Vec<&Kept>)> = settled
        .into_iter()
        .filter_map(|(numbered, rows)| {
            let k = *rows.first()?;
            let turn = if numbered {
                if dead(&out, k) { 3 } else { 1 }
            } else if dead(&out, k) && resent.contains(&same(k)) {
                3
            } else {
                2 - stage(&k.row.status)
            };
            Some((turn, rows))
        })
        .collect();
    turns.sort_by_key(|&(turn, _)| turn);
    for (_, rows) in turns {
        add(&mut out, &rows, default_insurer, b)?;
    }
    Ok(out)
}

/// A text, or null where it is empty
fn or_null(s: &str) -> Value {
    if s.is_empty() {
        Value::Null
    } else {
        Value::Str(s.to_owned())
    }
}

fn joined<'a>(parts: impl IntoIterator<Item = &'a str>) -> String {
    let given: Vec<&str> = parts.into_iter().filter(|p| !p.is_empty()).collect();
    given.join(" · ")
}

/// The characters of a line's words that are kept
const LINE_CHARS: usize = 140;
/// A line's words shorter than this can be the claim's title
const TITLE_CHARS: usize = 70;
/// What a line takes beside its texts, while the claim is made
const LINE_BYTES: usize = 700;

/// Adds the claim of one claim number's rows, or of one row without a number
fn add(
    out: &mut Claims,
    rows: &[&Kept],
    default_insurer: &str,
    b: &mut Budget,
) -> Result<(), Stop> {
    let Some(&head) = rows.first() else {
        return Ok(());
    };
    let voided = dead(out, head);
    let t = rows
        .iter()
        .map(|k| k.row.t.as_str())
        .min()
        .unwrap_or_default();
    let date = first(t, 10);
    let last = rows
        .iter()
        .map(|k| k.end.as_deref().unwrap_or(&k.row.t))
        .max()
        .map_or("", |t| first(t, 10));
    let total = |of: &dyn Fn(&Kept) -> Option<f64>| {
        round_to(sum(rows.iter().map(|k| of(k).unwrap_or_default())), 2)
    };
    let mut billed = total(&|k| k.row.billed);
    let mut paid = total(&|k| k.row.paid);
    let mut owe = total(&|k| k.row.owe);
    // the key without a claim number is made of these, the same once the claim is voided
    let was: [f64; 3] = [
        total(&|k| k.was.first().copied().flatten()),
        total(&|k| k.was.get(1).copied().flatten()),
        total(&|k| k.was.get(2).copied().flatten()),
    ];
    let mut ded = rows
        .iter()
        .any(|k| k.ded.is_some())
        .then(|| total(&|k| k.ded));
    if voided {
        (billed, paid, owe) = (0.0, 0.0, 0.0);
        ded = ded.map(|_| 0.0);
    }
    let insurer = if head.insurer.is_empty() {
        default_insurer
    } else {
        &head.insurer
    };
    let provider = head.provider.as_str();
    // a voided row or a reversal speaks for the claim only where nothing else does
    let mut says = rows.iter().filter(|k| truthy_status(k)).peekable();
    let fallback = says.peek().copied();
    let positive = |x: Option<f64>| x.unwrap_or_default() >= 0.0;
    let said = says
        .find(|k| stage(&k.row.status) < 2 && positive(k.row.billed) && positive(k.row.owe))
        .or(fallback);
    let status = said.map_or_else(|| Value::Str(String::new()), |k| k.row.status.clone());
    let denied = says_denied(&status);
    let claim = head.claim.as_str();
    let key = if claim.is_empty() {
        let [billed, paid, owe] = was.map(Value::Float);
        let fields = [
            Field::Text(date),
            Field::Text(provider),
            Field::Text(&head.row.desc),
            Field::Text(&head.row.code),
            Field::Json(&billed),
            Field::Json(&paid),
            Field::Json(&owe),
        ];
        out.key(&[Some(hash_a(NAME, &fields))])
    } else {
        let numbered = format!("{NAME}:{claim}");
        let dated = format!("{numbered}|{date}");
        out.key(&[Some(numbered), Some(dated)])
    };
    let Some(key) = key else {
        return Ok(());
    };
    out.voided += u64::from(voided);

    // without a number a claim is one row; a voided one's $0 corrects nothing
    let mut extra = vec![("abn", if denied { int(1) } else { Value::Null })];
    if claim.is_empty() && !voided {
        let read = reread(head);
        if !read.is_empty() {
            extra.push(("reread", Value::Object(read.into_iter().collect())));
        }
    }

    let money = |claim_id: &str| {
        [
            ("claimId", or_null(claim_id)),
            ("billed", Value::Float(billed)),
            ("paid", Value::Float(paid)),
            ("owe", Value::Float(owe)),
            ("status", status.clone()),
        ]
    };
    let pharmacy = rows.iter().any(|k| says_pharmacy(&k.kind));
    let text = |s: &str| Value::Str(s.to_owned());
    let (id, kind, category, name) = if pharmacy {
        let name = head.row.desc.as_str();
        let drug = if name.is_empty() {
            "Prescription".to_owned()
        } else if upper(name) == name {
            nice_drug(name)
        } else {
            name.to_owned()
        };
        let mut detail = vec![
            ("type", text("claim")),
            ("insurer", text(insurer)),
            ("kind", text("Pharmacy")),
            ("drug", or_null(name)),
            ("provider", or_null(provider)),
        ];
        detail.extend(money(claim));
        detail.extend(ded.map(|d| ("deductible", Value::Float(d))));
        let name = Value::Str(drug);
        let entry = Entry {
            t: t.to_owned(),
            kind: "rx",
            title: name.clone(),
            sub: joined(["Pharmacy fill", provider, insurer]),
            detail,
            key,
            end: None,
            extra,
        };
        (out.add(entry, b)?, "pharmacy", "Pharmacy", name)
    } else {
        let written = rows
            .iter()
            .filter(|k| !k.row.desc.is_empty() || !k.row.code.is_empty());
        let held: usize = written
            .clone()
            .map(|k| LINE_BYTES + first(&k.row.desc, LINE_CHARS).len() + k.row.code.len())
            .fold(0, usize::saturating_add);
        b.hold(held)?;
        let lines: Vec<Value> = written
            .clone()
            .map(|k| {
                let day = first(k.end.as_deref().unwrap_or(&k.row.t), 10);
                let line = [
                    ("date", text(day)),
                    ("desc", text(first(&k.row.desc, LINE_CHARS))),
                    ("code", text(&k.row.code)),
                    ("billed", k.row.billed.map_or(Value::Null, Value::Float)),
                    ("denied", Value::Array(Vec::new())),
                ];
                Value::Object(line.into_iter().collect())
            })
            .collect();
        let short = written
            .map(|k| first(&k.row.desc, LINE_CHARS))
            .find(|d| !d.is_empty() && d.chars().nth(TITLE_CHARS - 1).is_none());
        let words = match short {
            Some(words) => words.to_owned(),
            None if provider.is_empty() => title("Medical claim"),
            None => title(provider),
        };
        let words = Value::Str(words);
        let category = care_category("medical", &words, &lines, &text(provider), date, &[])?;
        let mut detail = vec![
            ("type", text("claim")),
            ("insurer", text(insurer)),
            ("kind", text("Medical")),
            ("provider", or_null(provider)),
        ];
        detail.extend(money(claim));
        detail.push(("lines", Value::Array(lines)));
        detail.extend(ded.map(|d| ("deductible", Value::Float(d))));
        if last != date {
            detail.push(("end", text(last)));
        }
        let mut sub = joined([title(provider).as_str(), insurer]);
        if denied {
            sub.push_str(" · denied");
        }
        // counted by the answer from here
        b.release(held);
        let entry = Entry {
            t: t.to_owned(),
            kind: "claim",
            title: words.clone(),
            sub,
            detail,
            key,
            end: (last != date).then(|| format!("{last}T12:00:00")),
            extra,
        };
        (out.add(entry, b)?, "medical", category, words)
    };
    out.cost(
        Cost {
            id,
            date,
            insurer,
            billed: Some(billed),
            paid: Some(paid),
            owe: Some(owe),
            status: &status,
            kind,
            category,
            provider,
            title: &name,
            ded,
        },
        b,
    )
}

fn truthy_status(k: &Kept) -> bool {
    matches!(&k.row.status, Value::Str(s) if !s.is_empty())
}

/// The amounts of a row that an earlier release read otherwise, by the names a record holds them under
fn reread(k: &Kept) -> Vec<(&'static str, Value)> {
    let now = [k.row.billed, k.row.paid, k.row.owe, k.ded];
    let names: [&[&str]; 4] = [&["billed"], &["paid"], &["owe"], &["ded", "deductible"]];
    let read = k.was.into_iter().zip(now).zip(names);
    read.filter_map(|((was, now), names)| Some((was.filter(|&was| Some(was) != now)?, names)))
        .flat_map(|(was, names)| names.iter().map(move |&name| (name, Value::Float(was))))
        .collect()
}

pub const IMPORTER: Importer = Importer {
    name: NAME,
    label: "Insurance claims spreadsheet (EOB CSV)",
    detect,
    parse,
    reads: Some(reads),
    refusal: None,
    own: None,
    exports: None,
    flags: Flags {
        asks_dates: true,
        ..Flags::NONE
    },
    brings: Some(&[]),
    kinds: Some(&["claim", "rx"]),
};

/// 0.8 with every required column, above the lab spreadsheet importer's best; 0.5 without a provider column; 0.1 where
/// it is close enough to offer matching the columns by hand
fn detect(files: &Files, a: &Ask, b: &mut Budget) -> Result<f64, Stop> {
    let mut best: f64 = 0.0;
    for (_, file) in spreadsheets(files) {
        b.next_file();
        let text = match head_text(file, b) {
            Err(Stop::Unreadable) if a.edition == Edition::Server => continue,
            other => other?,
        };
        let cols = match head_columns::<Cols>(&text, b)? {
            Ok(Some(cols)) => cols,
            Ok(None) => continue,
            // Python fails on the whole upload here
            Err(_) => return Ok(0.0),
        };
        let has = |col| cols.get(col).is_some();
        let money = [Col::Billed, Col::Paid, Col::Owe];
        let money = money.into_iter().filter(|&c| has(c)).count();
        let score = if cols.all_required() {
            0.8
        } else if has(Col::Date) && has(Col::Billed) && money >= 2 {
            0.5
        } else if has(Col::Date) && money >= 2 {
            0.1
        } else {
            0.0
        };
        best = best.max(score);
    }
    Ok(best)
}

/// The spreadsheets whose column names are known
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

/// The upload's claims
fn parse(files: &Files, a: &Ask, b: &mut Budget) -> Result<Read, Stop> {
    let mut all = Gathered::default();
    let mut refused: Vec<(Rel, Refusal)> = Vec::new();
    let found = spreadsheets(files);
    let several = found.len() > 1;
    for (rel, file) in found {
        b.next_file();
        if let Some(refusal) = read_file(rel, file, several, a, &mut all, b)? {
            refused.push((rel.clone(), refusal));
        }
    }
    if all.took.is_empty() {
        let none = || Refusal::Claims(ClaimsRefusal::NoSpreadsheet);
        return Err(none_took(refused, none).into());
    }
    say_not_read(refused, a.edition, &mut all.warn, b)?;
    for check in all.checks {
        all.warn.add(check);
    }
    if let Some(said) = currency_said(&all.currencies) {
        all.warn.add(said);
    }
    let insurer = a.org.as_deref().filter(|o| !o.is_empty());
    let mut out = claims(&all.rows, &all.took, insurer.unwrap_or(INSURER), b)?;
    if out.repeated > 0 {
        let s = if out.repeated == 1 { "" } else { "s" };
        all.warn.add(Warning::Plain(format!(
            "Left out {} claim{s} listed twice (same date, provider and amounts).",
            out.repeated
        )));
        out.repeated = 0;
    }
    if out.is_empty() {
        let said = all.warn.list().into_iter().map(said).collect();
        return Err(Refusal::Claims(ClaimsRefusal::NoneRead { said }).into());
    }
    let (data, more) = out.result(0);
    let mut warnings = all.warn.list();
    warnings.extend(more);
    Ok(Read {
        data: Data::Value(data),
        warnings,
        dates: all.dates,
        took: all.took,
        ..Read::default()
    })
}

#[cfg(test)]
#[path = "../../../tests/unit/claims_csv.rs"]
mod tests;

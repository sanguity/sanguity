//! Payments from OFX and QFX files, what a bank's, card's or HSA provider's website offers as a download for Quicken,
//! Money or other software (0.4.2's `payments_ofx`).
//!
//! Files are read one after another, by path. Each file's transactions are gone over once: what can be chosen from is
//! counted, and with a choice the chosen payments are made.
//!
//! No account number is kept or given back: an account is offered and remembered by a lookup, keyed by the profile's
//! own key, and shown by its type and the last four of its id. A payment's key is made of the lookup and the bank's
//! transaction id (FITID), or, without either, of the payment's own texts.

use std::collections::{BTreeMap, BTreeSet, HashMap, HashSet};
use std::io::Read as _;

use pycompat::json::{Object, Value};
use pycompat::text::{first, lower, strip, upper};

use crate::Edition;
use crate::import::claims::shared::{currency_said, push_held, weight};
use crate::import::csv::rows::Skipped;
use crate::import::csv::warnings::Warnings;
use crate::import::{
    AccountKey, Ask, Budget, Choice, Data, Files, Flags, Importer, Offered, Open, OpenError, Read,
    Refusal, Rel, Stop, Warning,
};
use crate::keys::source::{Field, hash_a, ofx_account};
use crate::labs::days::{impossible_said, says_a_date, ymd};
use crate::labs::row::block;

use super::ofx_read::{self, FIRST, HEAD, MAX_BYTES, OfxRefusal, Row, Statement};
use super::{
    ACCOUNT_MAX, CARE_CODES, Keys, MAX_ROWS, MEMO_MAX, PAYEE_MAX, Payment, PaymentsRefusal,
    Suggestions, applied, choices, clean, masked, mostly_refunds, needles, offer, payment, spaced,
};

const NAME: &str = "payments-ofx";

/// The rows left out that the review counts
const LEFT_OUT: [&str; 4] = [
    "transfers",
    "fees and interest",
    "in another currency",
    "listed twice in the upload",
];

/// An amount past this many cents is too large to be one
const MOST_CENTS: i64 = 100_000_000_000_000;

/// What a set or a map takes for one entry beside the entry's own blocks
const ENTRY_BYTES: usize = 64;

/// A payment's object and its places in the lists it is put in order and answered by
const PAID_BYTES: usize = 160;

pub const IMPORTER: Importer = Importer {
    name: NAME,
    label: "OFX or QFX",
    detect,
    parse,
    reads: None,
    refusal: None,
    own: None,
    exports: None,
    flags: Flags {
        chooses: Some("ofx"),
        account_lookups: true,
        ..Flags::NONE
    },
    brings: Some(&["outOfPocket"]),
    kinds: Some(&[]),
};

/// An account's lookup: 16 hex digits made of its bank and account ids under the profile's key, the same in every
/// upload of one profile. None where the key is not 64 lower-case hex digits: the file is then read with no lookups.
pub fn lookup(key: &AccountKey, bank: &str, account: &str) -> Option<String> {
    ofx_account(key.as_str(), bank, account)
}

/// The files the upload has, by path
fn listed(files: &Files) -> Vec<(&Rel, &dyn Open)> {
    let mut out: Vec<_> = files
        .iter()
        .filter(|(_, file)| !matches!(file.size(), Err(OpenError::Missing)))
        .collect();
    out.sort_by(|a, b| a.0.cmp(b.0));
    out
}

/// What is read to recognise a file: more of one named as an OFX file is
fn head(rel: &str, file: &dyn Open) -> Result<Vec<u8>, Stop> {
    let name = lower(rel);
    let suffixed = [".ofx", ".qfx", ".qbo"].iter().any(|s| name.ends_with(s));
    let most = if suffixed { HEAD } else { FIRST };
    let mut out = Vec::new();
    let reader = file.open().map_err(|_| Stop::Unreadable)?;
    reader
        .take(most)
        .read_to_end(&mut out)
        .map_err(|_| Stop::Unreadable)?;
    Ok(out)
}

/// 0.98 where a file of the upload is OFX
fn detect(files: &Files, a: &Ask, b: &mut Budget) -> Result<f64, Stop> {
    for (rel, file) in listed(files) {
        b.next_file();
        let head = match head(rel, file) {
            Err(Stop::Unreadable) if a.edition == Edition::Server => continue,
            other => other?,
        };
        b.cells(1 + head.len() / 16)?;
        if ofx_read::kind(rel, &head).is_some() {
            return Ok(0.98);
        }
    }
    Ok(0.0)
}

/// An amount as OFX writes it (a sign, digits, a decimal point or comma), in cents, rounded half away from zero; none
/// where it isn't one
fn cents(text: &str) -> Option<i64> {
    let text = strip(text);
    let (minus, digits) = match text.strip_prefix('-') {
        Some(rest) => (true, rest),
        None => (false, text.strip_prefix('+').unwrap_or(text)),
    };
    let (whole, part) = digits.split_once(['.', ',']).unwrap_or((digits, ""));
    let digital = |s: &str, most: usize| s.len() <= most && s.bytes().all(|b| b.is_ascii_digit());
    if !digital(whole, 13) || !digital(part, 12) || (whole.is_empty() && part.is_empty()) {
        return None;
    }
    let whole = whole
        .bytes()
        .fold(0_i64, |n, d| n * 10 + i64::from(d - b'0'));
    let mut places = part.bytes().map(|d| i64::from(d - b'0')).chain([0, 0, 0]);
    let tens = places.next()?;
    let ones = places.next()?;
    let up = i64::from(places.next()? >= 5);
    let n = whole * 100 + tens * 10 + ones + up;
    Some(if minus { -n } else { n })
}

/// Cents as a number of dollars written with two places
fn written(cents: i64) -> String {
    let sign = if cents < 0 { "-" } else { "" };
    let n = cents.unsigned_abs();
    format!("{sign}{}.{:02}", n / 100, n % 100)
}

/// An account as it's shown: its type in words, and " …" with the last four of its id's letters and digits when it has
/// at least 8 of them
fn label(statement: &Statement) -> String {
    let kind = match upper(strip(&statement.kind)).as_str() {
        "CHECKING" => "Checking",
        "SAVINGS" => "Savings",
        "MONEYMRKT" => "Money market",
        "CREDITLINE" => "Credit line",
        "CD" => "CD",
        "CARD" => "Card",
        _ => "Other",
    };
    let of_id = || statement.acct.chars().filter(char::is_ascii_alphanumeric);
    match of_id().count().checked_sub(8) {
        Some(over) => {
            let last: String = of_id().skip(over + 4).collect();
            format!("{kind} …{last}")
        }
        None => kind.to_owned(),
    }
}

/// A file's currency: the code most of its rows are under, a tie to the code that sorts first; none where no statement
/// gives one
fn currency(statements: &[Statement], b: &mut Budget) -> Result<Option<String>, Stop> {
    let mut codes: BTreeMap<String, usize> = BTreeMap::new();
    let mut held = 0;
    for s in statements {
        b.cells(1 + s.currency.len() / 16)?;
        let code = upper(strip(&s.currency));
        if code.is_empty() {
            continue;
        }
        if !codes.contains_key(&code) {
            let bytes = block(code.len()) + ENTRY_BYTES;
            b.hold(bytes)?;
            held += bytes;
        }
        *codes.entry(code).or_default() += s.rows.len();
    }
    let most = codes
        .into_iter()
        .reduce(|best, next| if next.1 > best.1 { next } else { best });
    b.release(held);
    Ok(most.map(|(code, _)| code))
}

struct Account {
    /// The label as the key of a row without a transaction id holds it
    base: String,
    /// The label as shown and kept, numbered for a second account of one label in the upload
    shown: String,
    lookup: Option<String>,
}

/// What the caller chose
struct Chosen<'a> {
    choice: &'a Object,
    /// The lookups of the accounts where every payment is care
    whole: HashSet<&'a str>,
    codes: bool,
    needles: Vec<String>,
}

impl<'a> Chosen<'a> {
    fn of(choice: &'a Object) -> Chosen<'a> {
        let whole = match choice.get("whole") {
            Some(Value::Array(items)) => items.as_slice(),
            _ => &[],
        };
        let whole = whole.iter().filter_map(|x| match x {
            Value::Str(x) => Some(x.as_str()),
            _ => None,
        });
        Chosen {
            choice,
            whole: whole.collect(),
            codes: matches!(choice.get("codes"), None | Some(Value::Bool(true))),
            needles: needles(choice),
        }
    }

    /// Whether a row that can be a payment is chosen: in an account ticked as all care, money out; elsewhere, money
    /// out or in whose payee or memo a chosen word starts a word of, or money out whose merchant code says care
    fn keeps(
        &self,
        out: bool,
        lookup: Option<&str>,
        care: bool,
        text: &str,
        b: &mut Budget,
    ) -> Result<bool, Stop> {
        if lookup.is_some_and(|x| self.whole.contains(x)) {
            return Ok(out);
        }
        if !self.needles.is_empty() {
            b.cells(self.needles.len().saturating_mul(1 + text.len() / 64))?;
            let text = spaced(text);
            if self.needles.iter().any(|needle| text.contains(needle)) {
                return Ok(true);
            }
        }
        Ok(out && self.codes && care)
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
    impossible: Vec<String>,
    keys: Keys,
    accounts: Vec<Account>,
    /// An account's place among them, by its bank and account ids
    by_ids: HashMap<(String, String), usize>,
    /// How many accounts have each label
    labels: HashMap<String, usize>,
    /// The transaction ids read, by account
    seen: HashSet<(usize, String)>,
    /// Rows of money out that can be payments, by lookup
    spent: BTreeMap<String, usize>,
    coded: usize,
    suggestions: Suggestions,
    /// The first and last day read
    days: Option<(String, String)>,
    total: usize,
    left: [usize; 4],
    payments: Vec<Paid>,
    currencies: BTreeSet<String>,
}

/// What is the same for each row of a statement
struct Under<'a> {
    rel: &'a str,
    account: usize,
    /// The statement's currency code
    own: &'a str,
    /// The file's
    main: Option<&'a str>,
}

impl Gathered {
    /// The place of the statement's account, which is added where it is new
    fn account(
        &mut self,
        s: &Statement,
        key: Option<&AccountKey>,
        b: &mut Budget,
    ) -> Result<usize, Stop> {
        let (bank, acct) = (strip(&s.bank), strip(&s.acct));
        b.cells(1 + (s.bank.len() + s.acct.len() + s.kind.len()) / 16)?;
        let ids = (bank.to_owned(), acct.to_owned());
        if let Some(&at) = self.by_ids.get(&ids) {
            return Ok(at);
        }
        let base = label(s);
        let lookup = key.and_then(|key| lookup(key, bank, acct));
        // the ids, the label as it is, as it is shown and as it is counted, the lookup and its entry among those offered
        b.hold(
            block(bank.len()) + block(acct.len()) + 4 * block(base.len() + 8) + 4 * ENTRY_BYTES,
        )?;
        let used = self.labels.entry(base.clone()).or_default();
        *used += 1;
        let shown = if *used == 1 {
            base.clone()
        } else {
            format!("{base} ({used})")
        };
        let at = self.accounts.len();
        push_held(
            &mut self.accounts,
            Account {
                base,
                shown,
                lookup,
            },
            b,
        )?;
        self.by_ids.insert(ids, at);
        Ok(at)
    }

    fn day(&mut self, day: &str) {
        match &mut self.days {
            Some((from, to)) => {
                if day < from.as_str() {
                    day.clone_into(from);
                }
                if day > to.as_str() {
                    day.clone_into(to);
                }
            }
            None => self.days = Some((day.to_owned(), day.to_owned())),
        }
    }

    fn row(
        &mut self,
        row: Row,
        n: usize,
        under: &Under,
        chosen: Option<&Chosen>,
        b: &mut Budget,
    ) -> Result<(), Stop> {
        self.total += 1;
        let text = |field: &Option<String>| field.as_deref().map_or(0, str::len);
        let long = [
            &row.posted,
            &row.amount,
            &row.trntype,
            &row.cursym,
            &row.memo,
            &row.name,
            &row.payee,
            &row.fitid,
            &row.checknum,
            &row.sic,
        ];
        let long: usize = long.into_iter().map(text).sum();
        // each field is gone over, the payee and memo several times
        b.cells(1 + long / 4)?;
        let posted = first(row.posted.as_deref().unwrap_or_default(), 8);
        let amount_cell = row.amount.as_deref().unwrap_or_default();
        let noted = self.impossible.len();
        let day = ymd(posted, Some(&mut self.impossible));
        if self.impossible.len() > noted {
            b.hold(block(10) + 2 * size_of::<String>())?;
        }
        if let Some(day) = &day {
            self.day(day);
        }
        let amount = cents(amount_cell);
        let rel = under.rel;
        let at = || format!("{rel} transaction {n}");
        let (warn, skipped) = (&mut self.warn, &mut self.skipped);
        let mut skip = |kind, b: &mut Budget| skipped.row(warn, kind, at, b);
        let Some(day) = day else {
            if says_a_date(posted) {
                return Ok(());
            }
            return skip("with a date that couldn't be read", b);
        };
        if strip(amount_cell).is_empty() || amount == Some(0) {
            return skip("with no amount", b);
        }
        let Some(amount) = amount else {
            return skip("with an amount that couldn't be read", b);
        };
        if amount.abs() > MOST_CENTS {
            return skip(
                "with an amount too large to be one (at most $1,000,000,000,000)",
                b,
            );
        }

        let kind = match upper(strip(row.trntype.as_deref().unwrap_or_default())).as_str() {
            "XFER" => Some(0),
            "INT" | "DIV" | "FEE" | "SRVCHG" => Some(1),
            _ => None,
        };
        let symbol = upper(strip(row.cursym.as_deref().unwrap_or_default()));
        let own = under.own;
        // its statement's currency, and its own where it has one, are the file's
        let same = (own.is_empty() || Some(own) == under.main)
            && (symbol.is_empty() || Some(symbol.as_str()) == under.main);
        let code = if symbol.is_empty() { own } else { &symbol };
        let memo_cell = row.memo.as_deref().unwrap_or_default();
        let mut memo = masked(memo_cell);
        if memo.is_empty()
            && let Some(number) = row.checknum.as_deref().filter(|c| !c.is_empty())
        {
            memo = format!("Check {number}");
        }
        let given = |field: &Option<String>| field.as_deref().is_some_and(|f| !f.is_empty());
        let payee_cell = [&row.name, &row.payee].into_iter().find(|f| given(f));
        // masked before any key is made of it
        let payee = masked(payee_cell.and_then(|f| f.as_deref()).unwrap_or(memo_cell));
        let fitid = row.fitid.as_deref().unwrap_or_default();
        let mut twice = false;
        if !fitid.is_empty() {
            let id = lower(fitid);
            b.hold(block(id.len()) + ENTRY_BYTES)?;
            twice = !self.seen.insert((under.account, id));
        }
        let Some(account) = self.accounts.get(under.account) else {
            return Ok(());
        };
        let key = match &account.lookup {
            Some(look) if !fitid.is_empty() => {
                hash_a(NAME, &[Field::Text(look), Field::Text(fitid)])
            }
            _ => {
                // the count of rows of one key
                b.hold(block(40) + ENTRY_BYTES)?;
                self.keys.key(&[
                    &day,
                    &clean(&payee, PAYEE_MAX),
                    &written(-amount),
                    &clean(&account.base, ACCOUNT_MAX),
                    &clean(&memo, MEMO_MAX),
                ])
            }
        };
        let care = CARE_CODES.contains(&strip(row.sic.as_deref().unwrap_or_default()));
        let joined = format!("{payee} {memo}");
        let out = amount < 0;
        if kind.is_none() && same && !twice {
            if out {
                if let Some(look) = &account.lookup {
                    *self.spent.entry(look.clone()).or_default() += 1;
                }
                self.coded += usize::from(care);
            }
            b.cells(
                self.suggestions
                    .words()
                    .saturating_mul(1 + joined.len() / 64),
            )?;
            self.suggestions.text(&joined);
        }
        let Some(chosen) = chosen else {
            return Ok(());
        };
        let left = match kind {
            Some(kind) => Some(kind),
            None if !same => Some(2),
            None if twice => Some(3),
            None => None,
        };
        if let Some(left) = left {
            if let Some(n) = self.left.get_mut(left) {
                *n += 1;
            }
            return Ok(());
        }
        if !chosen.keeps(out, account.lookup.as_deref(), care, &joined, b)? {
            return Ok(());
        }
        let made = payment(
            Payment {
                d: &day,
                payee: &payee,
                // rounded to the cent already: a float only now
                amount: -amount as f64 / 100.0,
                account: &account.shown,
                memo: &memo,
                key: Some(&key),
                ..Payment::default()
            },
            &mut self.keys,
        );
        let Some(made) = made else {
            return Ok(());
        };
        let (shown, amount) = match &made {
            Value::Object(p) => (
                match p.get("payee") {
                    Some(Value::Str(payee)) => lower(payee),
                    _ => String::new(),
                },
                match p.get("amount") {
                    Some(Value::Float(amount)) => *amount,
                    _ => 0.0,
                },
            ),
            _ => return Ok(()),
        };
        let code = first(code, 3);
        if !self.currencies.contains(code) {
            b.hold(block(code.len()) + ENTRY_BYTES)?;
            self.currencies.insert(code.to_owned());
        }
        b.answer(weight(&made) + PAID_BYTES)?;
        let paid = Paid {
            d: day,
            payee: shown,
            amount,
            row: made,
        };
        b.hold(block(paid.d.len()) + block(paid.payee.len()))?;
        push_held(&mut self.payments, paid, b)
    }

    fn file(
        &mut self,
        rel: &str,
        statements: Vec<Statement>,
        key: Option<&AccountKey>,
        chosen: Option<&Chosen>,
        b: &mut Budget,
    ) -> Result<(), Stop> {
        let main = currency(&statements, b)?;
        let mut n = 0;
        for mut statement in statements {
            let account = self.account(&statement, key, b)?;
            let own = upper(strip(&statement.currency));
            let under = Under {
                rel,
                account,
                own: &own,
                main: main.as_deref(),
            };
            for row in std::mem::take(&mut statement.rows) {
                n += 1;
                self.row(row, n, &under, chosen, b)?;
            }
        }
        Ok(())
    }
}

/// The whole file, no further than a byte past the most that is read of one. What it takes is held in `b`.
fn whole(file: &dyn Open, b: &mut Budget) -> Result<Vec<u8>, Stop> {
    let most = MAX_BYTES + 1;
    let size = file.size().map_err(|_| Stop::Unreadable)?;
    let room = usize::try_from(size).map_or(most, |n| n.min(most));
    b.hold(room)?;
    let mut raw = Vec::with_capacity(room);
    let reader = file.open().map_err(|_| Stop::Unreadable)?;
    reader
        .take(u64::try_from(most).unwrap_or(u64::MAX))
        .read_to_end(&mut raw)
        .map_err(|_| Stop::Unreadable)?;
    // a file longer than its size said
    b.hold(raw.capacity().saturating_sub(room))?;
    Ok(raw)
}

/// What the choice applied remembers of its accounts' labels, for Settings to show: "<lookup> <label>" for each account
/// ticked as all care, sorted, its label this upload's, else the one remembered with it
fn remembered<'a>(choice: &'a Object, mine: &'a BTreeMap<String, String>) -> Value {
    let list = |key| match choice.get(key) {
        Some(Value::Array(items)) => items.as_slice(),
        _ => &[],
    };
    let texts = |key| {
        list(key).iter().filter_map(|x| match x {
            Value::Str(x) => Some(x.as_str()),
            _ => None,
        })
    };
    // a lookup is 16 characters, then a space
    let mut known: HashMap<&str, &str> = HashMap::new();
    for entry in texts("labels") {
        let mut chars = entry.char_indices();
        if let Some((at, ' ')) = chars.nth(16)
            && let Some((next, _)) = chars.next()
            && let Some((look, label)) = entry.get(..at).zip(entry.get(next..))
        {
            known.entry(look).or_insert(label);
        }
    }
    let each: BTreeSet<String> = texts("whole")
        .filter_map(|look| {
            let label = mine.get(look).map(String::as_str);
            let label = label.or_else(|| known.get(look).copied())?;
            Some(format!("{look} {label}"))
        })
        .collect();
    Value::Array(each.into_iter().map(Value::Str).collect())
}

/// The upload's payments, with what can be chosen from and what was chosen
fn parse(files: &Files, a: &Ask, b: &mut Budget) -> Result<Read, Stop> {
    let none = Object::default();
    let sent = match a.choose.as_ref().map(Choice::value) {
        None | Some(Value::Null) => None,
        Some(Value::Object(choice)) => Some(choice),
        Some(_) => Some(&none),
    };
    let chosen = sent.map(Chosen::of);
    let mut all = Gathered {
        warn: Warnings::new(),
        skipped: Skipped::default(),
        impossible: Vec::new(),
        keys: Keys::new(NAME),
        accounts: Vec::new(),
        by_ids: HashMap::new(),
        labels: HashMap::new(),
        seen: HashSet::new(),
        spent: BTreeMap::new(),
        coded: 0,
        suggestions: Suggestions::new(&a.hints),
        days: None,
        total: 0,
        left: [0; 4],
        payments: Vec::new(),
        currencies: BTreeSet::new(),
    };
    let mut took: Vec<Rel> = Vec::new();
    for (rel, file) in listed(files) {
        b.next_file();
        let start = head(rel, file)?;
        b.cells(1 + start.len() / 16)?;
        let Some(how) = ofx_read::kind(rel, &start) else {
            let text = format!("Not read: {rel} isn't an OFX or QFX file.");
            b.hold(block(text.len()) + block(rel.len()) + 2 * size_of::<Warning>())?;
            all.warn.add(Warning::NotRead {
                text,
                file: rel.clone(),
                why: false,
            });
            continue;
        };
        let raw = whole(file, b)?;
        let room = MAX_ROWS.saturating_sub(all.total);
        let statements = ofx_read::statements(rel, &raw, how, room, b)?;
        b.release(raw.capacity());
        drop(raw);
        let held = ofx_read::held(&statements);
        all.file(rel, statements, a.account_key.as_ref(), chosen.as_ref(), b)?;
        b.release(held);
        b.hold(block(rel.len()) + size_of::<Rel>())?;
        took.push(rel.clone());
    }
    if took.is_empty() {
        return Err(Refusal::Payments(PaymentsRefusal::Ofx(OfxRefusal::NoOfx)).into());
    }
    answer(all, took, chosen.as_ref(), b)
}

fn answer(
    mut all: Gathered,
    took: Vec<Rel>,
    chosen: Option<&Chosen>,
    b: &mut Budget,
) -> Result<Read, Stop> {
    let mine: BTreeMap<String, String> = all
        .accounts
        .iter()
        .filter_map(|x| Some((x.lookup.clone()?, x.shown.clone())))
        .collect();
    let mut lists = Vec::new();
    if !all.spent.is_empty() {
        let counts = all.spent.iter().map(|(look, n)| (look.as_str(), *n));
        lists.push(offer(
            "whole",
            "Accounts where every payment is care",
            counts,
            &mine,
        ));
    }
    let mut flags = Vec::new();
    if all.coded > 0 {
        let label = format!("Merchants whose code says health care ({})", all.coded);
        let flag: Object = [
            ("key", Value::Str("codes".to_owned())),
            ("label", Value::Str(label)),
            ("on", Value::Bool(true)),
        ]
        .into_iter()
        .collect();
        flags.push(Value::Object(flag));
    }
    let days = all.days.iter().flat_map(|(from, to)| [from, to]);
    let offered = choices(
        all.total,
        days.map(String::as_str),
        lists,
        flags,
        all.suggestions.offered(),
    );
    b.answer(weight(&offered))?;

    let mut warnings = all.warn.list();
    let kept = all.payments.len();
    all.payments.sort_by(|a, b| {
        a.d.cmp(&b.d)
            .then_with(|| a.payee.cmp(&b.payee))
            .then_with(|| a.amount.total_cmp(&b.amount))
    });
    let payments: Vec<Value> = all.payments.into_iter().map(|p| p.row).collect();
    let mut choice = None;
    if let Some(chosen) = chosen {
        warnings.extend(currency_said(&all.currencies));
        warnings.extend(mostly_refunds(&payments));
        let sent = chosen.choice;
        let mut read: Object = sent
            .iter()
            .filter(|(key, _)| key.as_str() != "labels")
            .map(|(key, value)| (key.clone(), value.clone()))
            .collect();
        if sent.get("whole").is_some() {
            read.insert("labels", remembered(sent, &mine));
        }
        let read = Value::Object(read);
        b.answer(weight(&read))?;
        let left = all.left.into_iter().zip(LEFT_OUT);
        let left: Vec<(usize, &str)> = left.collect();
        choice = Some(applied(read, all.total, kept, &left));
    }
    warnings.extend(impossible_said(&all.impossible));

    let paid: Object = [("payments", Value::Array(payments))].into_iter().collect();
    let empty = || Value::Array(Vec::new());
    let data: Object = [
        ("events", empty()),
        ("details", Value::Object(Object::default())),
        ("labs", empty()),
        ("costs", empty()),
        ("outOfPocket", Value::Object(paid)),
    ]
    .into_iter()
    .collect();
    let mut out = Read {
        data: Data::Value(Value::Object(data)),
        warnings,
        took,
        choices: Some(Offered::new(offered)),
        choice,
        ..Read::default()
    };
    out.notes.impossible = all.impossible;
    Ok(out)
}

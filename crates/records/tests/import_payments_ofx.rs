//! OFX and QFX statements, against what 0.4.2 gives (`python3 tools/pycompat_data.py payments_ofx`), and the rules that
//! keep a payment's key, amount and what leaves the file

use std::sync::Arc;

use pycompat::date::{Date, DateTime, Offset};
use pycompat::json::{self, Int, Object, Options, Style, Value, write};
use records::Edition;
use records::import::payments::ofx::{IMPORTER, lookup};
use records::import::payments::ofx_read::{Kind, MAX_BYTES, Row, Statement, kind, statements};
use records::import::{
    AccountKey, Ask, Budget, Choice, Data, Files, Limits, Open, OpenError, Read, Refusal, Rel,
    Stop, Warning,
};
use records::keys::source::{Field, hash_a};

const TABLE: &str = include_str!("data/payments_ofx.tsv");
const KEY: &str = "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef";
const HEADER: &str = "OFXHEADER:100\nDATA:OFXSGML\nVERSION:102\nENCODING:USASCII\nCHARSET:1252\n\n";
const XML: &str = "<?xml version=\"1.0\" encoding=\"UTF-8\"?>\n<?OFX OFXHEADER=\"200\"?>\n";

fn read(text: &str) -> Option<Value> {
    let options = Options {
        max_depth: 32,
        keep_decimals: false,
    };
    json::read(text, &options).ok().map(|read| read.value)
}

fn list(v: &Value) -> Option<&[Value]> {
    match v {
        Value::Array(items) => Some(items),
        _ => None,
    }
}

fn text(v: &Value) -> Option<&str> {
    match v {
        Value::Str(s) => Some(s),
        _ => None,
    }
}

fn object(v: &Value) -> Option<&Object> {
    match v {
        Value::Object(map) => Some(map),
        _ => None,
    }
}

struct Bytes(Vec<u8>);

impl Open for Bytes {
    fn open(&self) -> Result<Box<dyn std::io::Read + '_>, OpenError> {
        Ok(Box::new(self.0.as_slice()))
    }

    fn size(&self) -> Result<u64, OpenError> {
        u64::try_from(self.0.len()).map_err(|_| OpenError::Unreadable)
    }

    fn read_at(&self, _at: u64, _buf: &mut [u8]) -> Result<usize, OpenError> {
        Err(OpenError::Unreadable)
    }
}

fn files(of: &[(&str, &[u8])]) -> Files {
    let each = of.iter().map(|(rel, bytes)| {
        let file: Arc<dyn Open> = Arc::new(Bytes(bytes.to_vec()));
        ((*rel).to_owned(), file)
    });
    Files::new(each.collect())
}

fn one(text: &str) -> Files {
    files(&[("s.ofx", text.as_bytes())])
}

fn ask() -> Ask {
    let now = DateTime {
        date: Date {
            year: 2026,
            month: 1,
            day: 1,
        },
        hour: 0,
        minute: 0,
        second: 0,
        micro: 0,
        offset: Some(Offset(0, 0)),
    };
    let mut a = Ask::new(Edition::Server, now);
    a.account_key = Some(AccountKey::new(KEY.to_owned()));
    a
}

fn choosing(choice: &str) -> Ask {
    let mut a = ask();
    a.choose = read(choice).map(Choice::new);
    a
}

fn words() -> Ask {
    choosing(r#"{"words":["clinic"]}"#)
}

fn parse_with(files: &Files, a: &Ask, limits: Limits) -> Result<Read, Stop> {
    (IMPORTER.parse)(files, a, &mut Budget::new(limits))
}

fn parsed(files: &Files, a: &Ask) -> Option<Read> {
    parse_with(files, a, Limits::default()).ok()
}

fn refusal_of(files: &Files, limits: Limits) -> Option<Refusal> {
    match parse_with(files, &words(), limits) {
        Err(Stop::Refused(refusal)) => Some(refusal),
        _ => None,
    }
}

/// The payments of a read
fn payments(read: &Read) -> Vec<&Object> {
    let Data::Value(data) = &read.data else {
        return Vec::new();
    };
    let paid = object(data)
        .and_then(|d| d.get("outOfPocket"))
        .and_then(object);
    match paid.and_then(|p| p.get("payments")) {
        Some(Value::Array(items)) => items.iter().filter_map(object).collect(),
        _ => Vec::new(),
    }
}

fn field<'a>(map: &'a Object, key: &str) -> &'a str {
    map.get(key).and_then(text).unwrap_or_default()
}

fn each<'a>(read: Option<&'a Read>, key: &str) -> Vec<&'a str> {
    let all = read.map(payments).unwrap_or_default();
    all.into_iter().map(|p| field(p, key)).collect()
}

fn json(v: &Value) -> String {
    let style = Style {
        ascii: true,
        sort_keys: false,
        compact: true,
    };
    write(v, style)
}

fn sorted(v: &Value) -> String {
    let style = Style {
        ascii: true,
        sort_keys: true,
        compact: true,
    };
    write(v, style)
}

fn string_of(s: &str) -> Value {
    Value::Str(s.to_owned())
}

fn pairs(of: Vec<(&str, Value)>) -> Value {
    Value::Object(of.into_iter().map(|(k, v)| (k.to_owned(), v)).collect())
}

fn warning(w: &Warning) -> Value {
    let of: Vec<&str> = match w {
        Warning::Plain(text) => vec!["plain", text],
        Warning::Check(text) => vec!["check", text],
        Warning::NotRead { text, file, why } => {
            vec![if *why { "why" } else { "notread" }, text, file]
        }
        Warning::LeftOut { text, .. } => vec!["left out", text],
    };
    Value::Array(of.into_iter().map(string_of).collect())
}

/// A file's bytes as the table writes them: its text, or {"hex": its bytes}
fn content(v: &Value) -> Option<Vec<u8>> {
    let Some(of) = object(v) else {
        return Some(text(v)?.as_bytes().to_vec());
    };
    let hex = text(of.get("hex")?)?;
    let pairs = hex.as_bytes().chunks(2);
    pairs
        .map(|pair| u8::from_str_radix(std::str::from_utf8(pair).ok()?, 16).ok())
        .collect()
}

/// The rows of the table named `name`, as (arguments, what Python gave)
fn rows(name: &str) -> Vec<(Vec<Value>, Value)> {
    TABLE
        .lines()
        .filter_map(|line| {
            let mut columns = line.split('\t');
            if columns.next() != Some(name) {
                return None;
            }
            let args = match read(columns.next()?)? {
                Value::Array(args) => args,
                _ => return None,
            };
            Some((args, read(columns.next()?)?))
        })
        .collect()
}

/// The places of the rows `answered` doesn't answer as Python did
fn differing(
    rows: &[(Vec<Value>, Value)],
    answered: impl Fn(&[Value], &Value) -> Option<bool>,
) -> Vec<usize> {
    let all = rows.iter().enumerate();
    all.filter(|(_, (args, expected))| answered(args, expected) != Some(true))
        .map(|(at, _)| at)
        .collect()
}

// ------------------------------------------------------------------ against the server

/// The question of one `ofx` row, and the upload
fn asked(args: &[Value]) -> Option<(Ask, Files)> {
    let [choose, hints, key, uploaded] = args else {
        return None;
    };
    let mut a = ask();
    a.choose = (*choose != Value::Null).then(|| Choice::new(choose.clone()));
    for hint in list(hints)? {
        a.hints.push(text(hint)?.to_owned());
    }
    a.account_key = text(key).map(|k| AccountKey::new(k.to_owned()));
    let uploaded: Option<Vec<(&str, Vec<u8>)>> = object(uploaded)?
        .iter()
        .map(|(rel, v)| Some((rel.as_str(), content(v)?)))
        .collect();
    let uploaded = uploaded?;
    let each: Vec<(&str, &[u8])> = uploaded.iter().map(|(r, b)| (*r, b.as_slice())).collect();
    Some((a, files(&each)))
}

/// What Rust answers, in the table's shape
fn got(a: &Ask, files: &Files) -> Option<Value> {
    Some(match parse_with(files, a, Limits::default()) {
        Ok(out) => {
            let Data::Value(data) = &out.data else {
                return None;
            };
            let mut took = out.took.clone();
            took.sort();
            let mut got = vec![
                ("data", Value::Str(json(data))),
                (
                    "warnings",
                    Value::Array(out.warnings.iter().map(warning).collect()),
                ),
                (
                    "took",
                    Value::Array(took.into_iter().map(Value::Str).collect()),
                ),
                ("choices", Value::Str(json(out.choices.as_ref()?.value()))),
            ];
            if let Some(choice) = &out.choice {
                got.push(("choice", Value::Str(json(choice.value()))));
            }
            pairs(got)
        }
        Err(Stop::Refused(refusal)) => {
            pairs(vec![("refused", Value::Str(refusal.said(Edition::Server)))])
        }
        Err(Stop::Unreadable) => return None,
    })
}

fn answered(args: &[Value], expected: &Value) -> Option<bool> {
    let (a, files) = asked(args)?;
    let [score, answer] = list(expected)? else {
        return None;
    };
    let mut b = Budget::new(Limits::default());
    let got_score = (IMPORTER.detect)(&files, &a, &mut b).unwrap_or(0.0);
    let got = got(&a, &files)?;
    Some(json(&Value::Float(got_score)) == json(score) && json(&got) == json(answer))
}

#[test]
fn recorded_ofx() {
    let found = rows("ofx");
    // four recorded exports, each read first and with three choices
    let recorded = found.get(..16).unwrap_or_default();
    assert_eq!(recorded.len(), 16);
    assert_eq!(differing(recorded, answered), Vec::<usize>::new());
    // a first read of each is what the server's own test expects of it
    let expected = [
        include_str!("../../../tests/fixtures/importers/payments-ofx/sgml-102.expected.json"),
        include_str!("../../../tests/fixtures/importers/payments-ofx/xml-211.expected.json"),
        include_str!("../../../tests/fixtures/importers/payments-ofx/qfx.expected.json"),
        include_str!("../../../tests/fixtures/importers/payments-ofx/no-fitid.expected.json"),
    ];
    for ((args, _), expected) in recorded.iter().step_by(4).zip(expected) {
        let mine = asked(args).and_then(|(mut a, files)| {
            // the server's test gives no key
            a.account_key = None;
            a.hints = Vec::new();
            parsed(&files, &a)
        });
        let mine = mine.and_then(|out| {
            let Data::Value(data) = out.data else {
                return None;
            };
            let warnings = out.warnings.iter().filter_map(|w| match w {
                Warning::Plain(text) => Some(string_of(text)),
                _ => None,
            });
            Some(pairs(vec![
                ("data", data),
                ("warnings", Value::Array(warnings.collect())),
                ("choices", out.choices?.value().clone()),
            ]))
        });
        assert_eq!(mine.map(|v| sorted(&v)), read(expected).map(|v| sorted(&v)));
    }
}

#[test]
fn uploads_are_read_as_the_server_reads_them() {
    let found = rows("ofx");
    assert!(found.len() > 500, "{} rows", found.len());
    let differ = differing(&found, answered);
    assert!(
        differ.is_empty(),
        "{} differ, the first at {:?}",
        differ.len(),
        differ.iter().take(8).collect::<Vec<_>>()
    );
}

fn row_of(row: &Row) -> Value {
    let named = [
        ("TRNTYPE", &row.trntype),
        ("DTPOSTED", &row.posted),
        ("TRNAMT", &row.amount),
        ("FITID", &row.fitid),
        ("NAME", &row.name),
        ("MEMO", &row.memo),
        ("CHECKNUM", &row.checknum),
        ("SIC", &row.sic),
        ("PAYEE", &row.payee),
        ("CURSYM", &row.cursym),
    ];
    let given = named
        .into_iter()
        .filter_map(|(name, v)| Some((name, string_of(v.as_ref()?))));
    pairs(given.collect())
}

fn statement_of(s: &Statement) -> Value {
    pairs(vec![
        ("bank", string_of(&s.bank)),
        ("acct", string_of(&s.acct)),
        ("type", string_of(&s.kind)),
        ("cur", string_of(&s.currency)),
        ("rows", Value::Array(s.rows.iter().map(row_of).collect())),
    ])
}

fn read_file(raw: &[u8], how: Kind, room: usize, limits: Limits) -> Result<Vec<Statement>, Stop> {
    let rel: Rel = "s.ofx".to_owned();
    statements(&rel, raw, how, room, &mut Budget::new(limits))
}

/// A file read into statements, as the table writes them
fn given(raw: &[u8], how: Kind, room: usize) -> Value {
    match read_file(raw, how, room, Limits::default()) {
        Ok(all) => Value::Array(all.iter().map(statement_of).collect()),
        Err(Stop::Refused(refusal)) if refusal.name() == "TooManyRows" => string_of("too many"),
        Err(Stop::Refused(refusal)) => {
            pairs(vec![("refused", Value::Str(refusal.said(Edition::Server)))])
        }
        Err(Stop::Unreadable) => Value::Null,
    }
}

#[test]
fn files_are_read_into_statements_as_the_server_reads_them() {
    let found = rows("read");
    assert!(found.len() > 140, "{} rows", found.len());
    let differ = differing(&found, |args, expected| {
        let [raw, how, room] = args else {
            return None;
        };
        let how = match text(how)? {
            "xml" => Kind::Xml,
            _ => Kind::Sgml,
        };
        let Value::Int(Int::Small(room)) = room else {
            return None;
        };
        let got = given(&content(raw)?, how, usize::try_from(*room).ok()?);
        Some(sorted(&got) == sorted(expected))
    });
    assert_eq!(differ, Vec::<usize>::new());
}

#[test]
fn what_is_ofx_is_told_as_the_server_tells_it() {
    let found = rows("kind");
    assert!(found.len() > 100, "{} rows", found.len());
    let differ = differing(&found, |args, expected| {
        let [name, raw] = args else {
            return None;
        };
        let got = match kind(text(name)?, &content(raw)?) {
            Some(Kind::Sgml) => string_of("sgml"),
            Some(Kind::Xml) => string_of("xml"),
            None => Value::Null,
        };
        Some(got == *expected)
    });
    assert_eq!(differ, Vec::<usize>::new());
}

// ------------------------------------------------------------------ made files

/// A leaf, closed in XML
fn leaf(name: &str, value: &str, xml: bool) -> String {
    if xml {
        format!("<{name}>{value}</{name}>\n")
    } else {
        format!("<{name}>{value}\n")
    }
}

fn txn(fields: &[(&str, &str)], xml: bool) -> String {
    let fields: String = fields.iter().map(|(n, v)| leaf(n, v, xml)).collect();
    format!("<STMTTRN>\n{fields}</STMTTRN>\n")
}

/// A transaction of $40 to a clinic, with the id given
fn paid(fitid: &str, xml: bool) -> String {
    let mut fields = vec![
        ("DTPOSTED", "20261001"),
        ("TRNAMT", "-40.00"),
        ("NAME", "Lakeside Clinic"),
    ];
    if !fitid.is_empty() {
        fields.push(("FITID", fitid));
    }
    txn(&fields, xml)
}

fn statement(acct: &str, rows: &str, xml: bool) -> String {
    format!(
        "<STMTRS>\n{}<BANKACCTFROM>\n{}{}{}</BANKACCTFROM>\n<BANKTRANLIST>\n{rows}</BANKTRANLIST>\n</STMTRS>\n",
        leaf("CURDEF", "USD", xml),
        leaf("BANKID", "999999999", xml),
        leaf("ACCTID", acct, xml),
        leaf("ACCTTYPE", "CHECKING", xml),
    )
}

fn document(body: &str, xml: bool) -> String {
    let head = if xml { XML } else { HEADER };
    format!("{head}<OFX>\n{body}</OFX>\n")
}

fn plain(rows: &str) -> String {
    document(&statement("000123454471", rows, false), false)
}

#[test]
fn sgml_and_xml_give_the_same_rows() {
    let of = |xml: bool| {
        let rows = format!("{}{}", paid("1", xml), paid("2", xml));
        let text = document(&statement("000123454471", &rows, xml), xml);
        parsed(&one(&text), &words())
    };
    let (sgml, xml) = (of(false), of(true));
    let data = |r: &Option<Read>| r.as_ref().map(|r| json(&r.data.node().into_value()));
    assert_eq!(sgml.as_ref().map(|r| payments(r).len()), Some(2));
    assert_eq!(data(&sgml), data(&xml));
}

#[test]
fn crlf_reads_as_lf() {
    for xml in [false, true] {
        let text = document(&statement("000123454471", &paid("1", xml), xml), xml);
        let crlf = text.replace('\n', "\r\n");
        let read = |text: &str| {
            let out = parsed(&one(text), &words());
            out.map(|r| (json(&r.data.node().into_value()), r.warnings.len()))
        };
        assert!(read(&text).is_some_and(|(data, _)| data.contains("Lakeside Clinic")));
        assert_eq!(read(&crlf), read(&text));
    }
}

#[test]
fn entities_as_python_reads_them() {
    let name = |written: &str| {
        let row = paid("1", false).replace("Lakeside Clinic", written);
        let all = read_file(plain(&row).as_bytes(), Kind::Sgml, 10, Limits::default()).ok();
        all.and_then(|all| all.into_iter().next())
            .and_then(|s| s.rows.into_iter().next())
            .and_then(|r| r.name)
    };
    for (written, read) in [
        ("A &amp; B", "A & B"),
        ("&lt;&gt;&quot;&apos;", "<>\"'"),
        ("&#233;&#xE9;&#x1F600;", "éé\u{1f600}"),
        ("&nbsp;&e;&amp", "&nbsp;&e;&amp"),
        ("x&#0;&#xD800;&#1114112;y", "xy"),
        ("&amp;lt;", "&lt;"),
        (
            "&#12345678;&#x1234567;&#;&#x;&#+1;",
            "&#12345678;&#x1234567;&#;&#x;&#+1;",
        ),
    ] {
        assert_eq!(name(written), Some(read.to_owned()), "{written}");
    }
}

// ------------------------------------------------------------------ limits

fn name_of(refusal: Result<Vec<Statement>, Stop>) -> Option<&'static str> {
    match refusal {
        Err(Stop::Refused(refusal)) => Some(refusal.name()),
        _ => None,
    }
}

fn reads_as(raw: &[u8], how: Kind) -> Option<&'static str> {
    name_of(read_file(raw, how, 100, Limits::default()))
}

#[test]
fn caps_on_depth_and_a_value() {
    let nested = |n: usize| {
        format!(
            "{XML}<OFX>{}{}</OFX>",
            "<A>".repeat(n - 1),
            "</A>".repeat(n - 1)
        )
    };
    assert_eq!(reads_as(nested(64).as_bytes(), Kind::Xml), None);
    assert_eq!(reads_as(nested(65).as_bytes(), Kind::Xml), Some("TooDeep"));
    for xml in [false, true] {
        let how = if xml { Kind::Xml } else { Kind::Sgml };
        for (written, kept) in [(4095, 4095), (4096, 4096), (4097, 4096), (10_000, 4096)] {
            let row = paid("1", xml).replace("Lakeside Clinic", &"x".repeat(written));
            let text = document(&statement("000123454471", &row, xml), xml);
            let all = read_file(text.as_bytes(), how, 10, Limits::default()).ok();
            let all = all.unwrap_or_default();
            let name = all.first().and_then(|s| s.rows.first()?.name.as_ref());
            assert_eq!(name.map(|n| n.chars().count()), Some(kept), "{written}");
        }
    }
}

#[test]
fn caps_on_equals_signs_and_tags() {
    let equals = |n: usize| {
        let here = XML.matches('=').count();
        format!("{XML}<OFX>{}</OFX>", "=".repeat(n - here))
    };
    assert_eq!(reads_as(equals(100_000).as_bytes(), Kind::Xml), None);
    assert_eq!(
        reads_as(equals(100_001).as_bytes(), Kind::Xml),
        Some("TooManyAttributes")
    );
    // an OFX 1 file's are only text
    assert_eq!(reads_as(equals(100_001).as_bytes(), Kind::Sgml), None);
    let tags = |n: usize| format!("<OFX>{}", "<".repeat(n - 1));
    for how in [Kind::Sgml, Kind::Xml] {
        let at = reads_as(tags(3_000_000).as_bytes(), how);
        assert_ne!(at, Some("TooManyTags"), "{how:?}");
        let past = reads_as(tags(3_000_001).as_bytes(), how);
        assert_eq!(past, Some("TooManyTags"), "{how:?}");
    }
    // a declaration is looked for before the tags are counted
    let declared = format!("{XML}<!DOCTYPE OFX>{}", "<".repeat(3_000_001));
    assert_eq!(reads_as(declared.as_bytes(), Kind::Xml), Some("Declared"));
}

#[test]
fn a_file_past_25_mb_is_refused() {
    let mut raw = b"<OFX>".to_vec();
    raw.resize(MAX_BYTES, b' ');
    assert_eq!(reads_as(&raw, Kind::Sgml), None);
    raw.push(b' ');
    assert_eq!(reads_as(&raw, Kind::Sgml), Some("TooLarge"));
    let said = refusal_of(&files(&[("s.ofx", &raw)]), Limits::default());
    assert_eq!(
        said.map(|r| r.said(Edition::Server)),
        Some(
            "s.ofx is larger than 25 MB, too large for a bank or card statement, so it was not read."
                .to_owned()
        )
    );
}

#[test]
fn fifty_thousand_transactions_across_the_upload() {
    let rows = |n: usize| {
        let row = txn(&[("DTPOSTED", "20261001"), ("TRNAMT", "-1")], false);
        plain(&row.repeat(n))
    };
    let (most, more) = (rows(49_999), rows(1));
    let both = files(&[("a.ofx", most.as_bytes()), ("b.ofx", more.as_bytes())]);
    assert!(refusal_of(&both, Limits::default()).is_none());
    let two = rows(2);
    let both = files(&[("a.ofx", most.as_bytes()), ("b.ofx", two.as_bytes())]);
    assert_eq!(
        refusal_of(&both, Limits::default()).map(|r| r.said(Edition::Server)),
        Some(
            "b.ofx has more than 50,000 transactions. Download a shorter span of dates and upload that."
                .to_owned()
        )
    );
}

// ------------------------------------------------------------------ account numbers and keys

#[test]
fn no_account_number_in_the_output() {
    let row = txn(
        &[
            ("DTPOSTED", "20261001"),
            ("TRNAMT", "-40"),
            ("FITID", "998877665544"),
            ("NAME", "Lakeside Clinic 000123454471"),
            ("MEMO", "card 4111-1111-1111-1111"),
        ],
        false,
    );
    let text = document(&statement("000123454471", &row, false), false);
    let first = parsed(&one(&text), &ask());
    let offered = first.and_then(|r| r.choices.map(|c| json(c.value())));
    let offered = offered.unwrap_or_default();
    assert!(offered.contains("Checking \\u20264471"), "{offered}");
    let whole = lookup(
        &AccountKey::new(KEY.to_owned()),
        "999999999",
        "000123454471",
    );
    let whole = whole.unwrap_or_default();
    let a = choosing(&format!(r#"{{"whole":["{whole}"],"words":["clinic"]}}"#));
    let out = parsed(&one(&text), &a);
    let out = out.as_ref();
    assert_eq!(each(out, "account"), ["Checking \u{2026}4471"]);
    assert_eq!(each(out, "payee"), ["Lakeside Clinic \u{2026}4471"]);
    let mut all = offered;
    all.push_str(
        &out.map(|r| json(&r.data.node().into_value()))
            .unwrap_or_default(),
    );
    all.extend(out.and_then(|r| r.choice.as_ref()).map(|c| json(c.value())));
    all.extend(out.map(|r| format!("{r:?}")));
    for hidden in [
        "000123454471",
        "999999999",
        "998877665544",
        "4111-1111",
        KEY,
    ] {
        assert!(!all.contains(hidden), "{hidden}: {all}");
    }
}

#[test]
fn keys_are_of_the_lookup_and_the_id_or_of_the_masked_texts() {
    let row = |fitid: &str| paid(fitid, false).replace("Lakeside Clinic", "Clinic 123456789");
    let text = plain(&format!("{}{}", row("AB12"), row("")));
    let out = parsed(&one(&text), &words());
    let look = lookup(
        &AccountKey::new(KEY.to_owned()),
        "999999999",
        "000123454471",
    );
    let look = look.unwrap_or_default();
    let by_id = hash_a("payments-ofx", &[Field::Text(&look), Field::Text("AB12")]);
    let by_text = [
        "2026-10-01",
        "Clinic \u{2026}6789",
        "40.00",
        "Checking \u{2026}4471",
        "",
    ];
    let by_text = hash_a("payments-ofx", &by_text.map(Field::Text));
    assert_eq!(each(out.as_ref(), "key"), [by_id, by_text]);
}

#[test]
fn no_fitid_keys_repeat_the_same() {
    let text = plain(&paid("", false).repeat(3));
    // a second file's rows are counted after the first's
    let both = files(&[
        ("a.ofx", text.as_bytes()),
        ("b.ofx", plain(&paid("", false)).as_bytes()),
    ]);
    let out = parsed(&both, &words());
    let keys = each(out.as_ref(), "key");
    let first = keys.first().copied().unwrap_or_default();
    let numbered = [2, 3, 4].map(|n| format!("{first}:{n}"));
    assert_eq!(keys.len(), 4);
    assert_eq!(
        keys.get(1..),
        Some(&[&*numbered[0], &*numbered[1], &*numbered[2]][..])
    );
    // and the same upload again gives the same keys
    let again = parsed(&both, &words());
    assert_eq!(each(again.as_ref(), "key"), keys);
}

#[test]
fn a_bad_account_key_is_no_lookup() {
    let text = plain(&paid("1", false));
    let whole = r#"{"whole":["0000000000000000"],"words":["clinic"]}"#;
    let by_text = [
        "2026-10-01",
        "Lakeside Clinic",
        "40.00",
        "Checking \u{2026}4471",
        "",
    ];
    let by_text = hash_a("payments-ofx", &by_text.map(Field::Text));
    let capitals = KEY.to_ascii_uppercase();
    let not_hex = "g".repeat(64);
    let keys = [
        None,
        KEY.get(..63),
        Some(capitals.as_str()),
        Some(not_hex.as_str()),
        Some(""),
    ];
    for key in keys {
        let mut a = choosing(whole);
        a.account_key = key.map(|k| AccountKey::new(k.to_owned()));
        if let Some(key) = &a.account_key {
            assert_eq!(lookup(key, "999999999", "000123454471"), None);
        }
        let out = parsed(&one(&text), &a);
        assert_eq!(each(out.as_ref(), "key"), [by_text.as_str()]);
        let offered = out.and_then(|r| r.choices.map(|c| json(c.value())));
        assert!(offered.is_some_and(|o| o.contains("\"lists\":[]")));
    }
}

// ------------------------------------------------------------------ files and what is counted

struct Broken(Result<u64, OpenError>);

impl Open for Broken {
    fn open(&self) -> Result<Box<dyn std::io::Read + '_>, OpenError> {
        Err(OpenError::Unreadable)
    }

    fn size(&self) -> Result<u64, OpenError> {
        self.0
    }

    fn read_at(&self, _at: u64, _buf: &mut [u8]) -> Result<usize, OpenError> {
        Err(OpenError::Unreadable)
    }
}

#[test]
fn a_file_that_cannot_be_read_stops_the_parse() {
    for size in [Ok(1), Err(OpenError::Unreadable)] {
        let file: Arc<dyn Open> = Arc::new(Broken(size));
        let files = Files::new(vec![("s.ofx".to_owned(), file)]);
        for edition in [Edition::Server, Edition::Phone] {
            let mut a = ask();
            a.edition = edition;
            let parsed = parse_with(&files, &a, Limits::default());
            assert!(matches!(parsed, Err(Stop::Unreadable)));
            // the server passes over it when it only looks
            let mut b = Budget::new(Limits::default());
            let score = (IMPORTER.detect)(&files, &a, &mut b);
            if edition == Edition::Server {
                assert_eq!(score, Ok(0.0));
            } else {
                assert_eq!(score, Err(Stop::Unreadable));
            }
        }
    }
    // one that isn't there is left out
    let gone: Arc<dyn Open> = Arc::new(Broken(Err(OpenError::Missing)));
    let there: Arc<dyn Open> = Arc::new(Bytes(plain(&paid("1", false)).into_bytes()));
    let files = Files::new(vec![
        ("a.ofx".to_owned(), gone),
        ("b.ofx".to_owned(), there),
    ]);
    let out = parsed(&files, &ask());
    assert_eq!(out.map(|r| r.took), Some(vec!["b.ofx".to_owned()]));
    let mut a = ask();
    a.edition = Edition::Phone;
    let detected = (IMPORTER.detect)(&files, &a, &mut Budget::new(Limits::default()));
    assert_eq!(detected, Ok(0.98));
}

/// The fewest of a limit, up to `most`, the upload is read with
fn least(files: &Files, a: &Ask, most: u64, limits: impl Fn(u64) -> Limits) -> Option<u64> {
    let reads = |n: u64| parse_with(files, a, limits(n)).is_ok();
    let (mut low, mut high) = (0, most);
    if !reads(high) {
        return None;
    }
    while low < high {
        let half = low + (high - low) / 2;
        if reads(half) {
            high = half;
        } else {
            low = half + 1;
        }
    }
    Some(low)
}

fn least_cells(text: &str, a: &Ask) -> u64 {
    let limits = |cells| Limits {
        cells,
        ..Limits::default()
    };
    least(&one(text), a, 10_000_000, limits).unwrap_or_default()
}

/// The fewest bytes held that read `text` and after it a large file, so that what stays held of the first counts
fn least_held(text: &str, a: &Ask) -> u64 {
    let limits = |held_bytes| Limits {
        held_bytes,
        ..Limits::default()
    };
    let large = format!("<OFX>{}", " ".repeat(4_000_000));
    let files = files(&[("a.ofx", text.as_bytes()), ("b.ofx", large.as_bytes())]);
    least(&files, a, 100_000_000, limits).unwrap_or_default()
}

#[test]
fn rows_and_answers_are_held_to_their_limits() {
    let text = plain(&paid("", false).repeat(100));
    let limits = |rows| Limits {
        rows,
        ..Limits::default()
    };
    assert!(refusal_of(&one(&text), limits(100)).is_none());
    let over = refusal_of(&one(&text), limits(99));
    assert!(matches!(over, Some(Refusal::OverLimit)));
    let limits = Limits {
        answer_bytes: 10_000,
        ..Limits::default()
    };
    let over = refusal_of(&one(&text), limits);
    assert!(matches!(over, Some(Refusal::OverLimit)));
    // what is offered and what is said back of the choice are answered too
    let answer = |a: &Ask| {
        let limits = |answer_bytes| Limits {
            answer_bytes,
            ..Limits::default()
        };
        least(&one(&plain(&paid("1", false))), a, 1_000_000, limits).unwrap_or_default()
    };
    assert!(answer(&ask()) > 100);
    let long = choosing(&format!(r#"{{"other":"{}"}}"#, "x".repeat(50_000)));
    assert!(answer(&long) > answer(&ask()) + 50_000);
}

#[test]
fn each_walk_over_a_text_is_counted() {
    // a file is gone over to look for a declaration and to count its attributes and tags, then to read it
    let spaces = " ".repeat(160_000);
    let text = plain(&paid("1", false));
    let more = format!("{text}{spaces}");
    assert!(least_cells(&more, &ask()) >= least_cells(&text, &ask()) + 20_000);
    let xml = document(&statement("000123454471", &paid("1", true), true), true);
    let more = format!("{xml}{spaces}");
    assert!(least_cells(&more, &ask()) >= least_cells(&xml, &ask()) + 30_000);
    // each row's fields, and each chosen word looked for in them
    let long = paid("", false).replace("Lakeside Clinic", &"x ".repeat(2000));
    let long = plain(&long.repeat(50));
    let none = choosing(r#"{"words":[]}"#);
    let many: Vec<String> = (0..60).map(|n| format!("\"w{n}\"")).collect();
    let many = choosing(&format!(r#"{{"words":[{}]}}"#, many.join(",")));
    assert!(least_cells(&long, &many) >= least_cells(&long, &none) + 50 * 60 * 60);
}

#[test]
fn what_is_held_grows_with_what_is_kept() {
    let grows = |more: &str, less: &str, by: u64| {
        let (more, less) = (least_held(more, &words()), least_held(less, &words()));
        assert!(more >= less + by, "{more} {less} {by}");
    };
    // rows left out for a date that isn't on the calendar, and for one that is no date
    let dated = |day: &str| plain(&txn(&[("DTPOSTED", day), ("TRNAMT", "-1")], false).repeat(2000));
    grows(&dated("20260230"), &dated("soon...."), 2000 * 10);
    // each payment kept, each key counted, each id remembered
    grows(
        &plain(&paid("", false).repeat(200)),
        &plain(&paid("", false).repeat(100)),
        100 * 200,
    );
}

/// A UTF-8 OFX 1 document
fn utf8(body: &str) -> String {
    format!("OFXHEADER:100\nENCODING:UTF-8\n\n<OFX>\n{body}</OFX>\n")
}

/// The fewest bytes held that read the files
fn least_of(files_given: &[String]) -> u64 {
    let limits = |held_bytes| Limits {
        held_bytes,
        ..Limits::default()
    };
    let named: Vec<(String, &[u8])> = files_given
        .iter()
        .enumerate()
        .map(|(at, text)| (format!("{at:04}.ofx"), text.as_bytes()))
        .collect();
    let each: Vec<(&str, &[u8])> = named.iter().map(|(n, t)| (n.as_str(), *t)).collect();
    least(&files(&each), &words(), 100_000_000, limits).unwrap_or_default()
}

/// Three files of a kind are read holding little more than one takes
fn given_back(file: &str) {
    let one = least_of(&[file.to_owned()]);
    let three = least_of(&[file.to_owned(), file.to_owned(), file.to_owned()]);
    assert!(one > 500_000 && three < one + one / 4, "{one} {three}");
}

#[test]
fn what_a_file_took_is_given_back() {
    // the file's bytes
    given_back(&format!("<OFX>{}", " ".repeat(1_000_000)));
    // its text as a copy, where it isn't UTF-8 as it stands
    let spaces = " ".repeat(1_000_000);
    let latin = files_of_bytes(&[b"CHARSET:1252\n<OFX>\xe9", spaces.as_bytes()].concat());
    assert!(latin.1 < latin.0 + latin.0 / 4, "{latin:?}");
    // what the XML reader holds
    let long = format!("{XML}<OFX><!--{}--></OFX>", "x".repeat(1_000_000));
    given_back(&long);
    // the statements
    given_back(&plain(&paid("", false).replace("-40.00", "0").repeat(2000)));
}

/// The fewest bytes held that read one and three files of these bytes
fn files_of_bytes(bytes: &[u8]) -> (u64, u64) {
    let limits = |held_bytes| Limits {
        held_bytes,
        ..Limits::default()
    };
    let of = |names: &[&str]| {
        let each: Vec<(&str, &[u8])> = names.iter().map(|&n| (n, bytes)).collect();
        least(&files(&each), &words(), 100_000_000, limits).unwrap_or_default()
    };
    (of(&["a.ofx"]), of(&["a.ofx", "b.ofx", "c.ofx"]))
}

#[test]
fn what_is_looked_through_before_the_file_is_read_is_given_back() {
    let comment = format!("<!--{}-->", "x".repeat(4_000_000));
    let before = format!("{XML}{comment}<OFX></OFX>");
    let inside = format!("{XML}<OFX>{comment}</OFX>");
    let (before, inside) = (least_of(&[before]), least_of(&[inside]));
    assert!(before < inside + 1_000_000, "{before} {inside}");
}

#[test]
fn statements_not_kept_are_given_back() {
    // one that another opens over, with its rows
    let lost = format!(
        "<STMTRS>\n<BANKTRANLIST>\n{}</BANKTRANLIST>\n<CCSTMTRS>\n</CCSTMTRS>\n</STMTRS>\n",
        paid("", false).repeat(1000)
    );
    let one = least_of(&[document(&lost, false)]);
    let four = least_of(&[document(&lost.repeat(4), false)]);
    assert!(four < one * 2 + one / 2, "{one} {four}");
    // one with no rows, whatever it names
    let empty = |tag: &str| {
        let each = format!(
            "<STMTRS>\n<BANKACCTFROM>\n<{tag}>{}\n</BANKACCTFROM>\n</STMTRS>\n",
            "9".repeat(4000)
        );
        least_of(&[document(&each.repeat(1000), false)])
    };
    let (named, other) = (empty("BANKID"), empty("OTHER"));
    assert!(named < other + 1_000_000, "{named} {other}");
}

/// A statement of one transaction, with a leaf of 4,096 characters in the part named
fn with_long(part: &str, tag: &str, trntype: &str) -> String {
    let long = leaf(tag, &"x".repeat(4096), false);
    let row = paid("1", false).replace("<DTPOSTED>", &format!("<TRNTYPE>{trntype}\n<DTPOSTED>"));
    let text = plain(&row);
    text.replace(part, &format!("{part}\n{long}"))
}

#[test]
fn each_text_walked_again_is_counted() {
    let cells =
        |part: &str, tag: &str, kind: &str| least_cells(&with_long(part, tag, kind), &ask());
    for (part, tag, more) in [
        ("<STMTRS>", "CURDEF", 256),
        ("<BANKACCTFROM>", "BANKID", 256),
        ("<STMTTRN>", "MEMO", 1000),
    ] {
        let (read, other) = (cells(part, tag, "XFER"), cells(part, "OTHER", "XFER"));
        assert!(read >= other + more, "{tag}: {read} {other}");
    }
    // the care words are looked for in the payee and memo of a row that can be a payment
    let (paid, transfer) = (
        cells("<STMTTRN>", "MEMO", "DEBIT"),
        cells("<STMTTRN>", "MEMO", "XFER"),
    );
    assert!(paid >= transfer + 11 * 60, "{paid} {transfer}");
    // what is read to recognise a file, in parse and in detect, whether it is OFX or not
    let none = Limits {
        cells: 0,
        ..Limits::default()
    };
    let other = files(&[("a.csv", b"x,y\n")]);
    let over = refusal_of(&other, none);
    assert!(matches!(over, Some(Refusal::OverLimit)));
    let mut b = Budget::new(none);
    let detected = (IMPORTER.detect)(&other, &ask(), &mut b);
    assert!(matches!(detected, Err(Stop::Refused(Refusal::OverLimit))));
}

#[test]
fn what_is_kept_of_statements_is_held() {
    // each code of a file's statements, as compared: one letter here is three in capitals
    let currencies = |tag: &str| {
        let each: String = (0..100)
            .map(|n| {
                let code = format!("{n}{}", "\u{390}".repeat(4000));
                let row = paid("", false);
                format!(
                    "<STMTRS>\n<{tag}>{code}\n<BANKTRANLIST>\n{row}</BANKTRANLIST>\n</STMTRS>\n"
                )
            })
            .collect();
        utf8(&each)
    };
    let (read, other) = (currencies("CURDEF"), currencies("OTHER"));
    let (with, without) = (least_of(std::slice::from_ref(&read)), least_of(&[other]));
    assert!(with >= without + 100 * 4000 * 3, "{with} {without}");
    // and they are given back with the file
    given_back(&read);
    // each account
    let accounts = |bank: fn(usize) -> usize| {
        let each: String = (0..100)
            .map(|n| {
                let bank = format!("{:04000}", bank(n));
                let one = statement("000123454471", &paid("", false), false);
                one.replace("999999999", &bank)
            })
            .collect();
        least_held(&document(&each, false), &words())
    };
    let (many, one) = (accounts(|n| n), accounts(|_| 0));
    assert!(many >= one + 99 * 4000, "{many} {one}");
    // each id read
    let ids = |tag: &str| {
        let rows: String = (0..100)
            .map(|n| {
                paid("", false).replace("<DTPOSTED>", &format!("<{tag}>{n:04000}\n<DTPOSTED>"))
            })
            .collect();
        least_held(&plain(&rows), &words())
    };
    let (read, other) = (ids("FITID"), ids("OTHER"));
    assert!(read >= other + 100 * 3900, "{read} {other}");
}

#[test]
fn what_is_kept_of_payments_and_files_is_held() {
    let named = |name: &str| {
        let rows = paid("", false).replace("Lakeside Clinic", name).repeat(100);
        least_held(&plain(&rows), &choosing(r#"{"words":["a"]}"#))
    };
    let (long, short) = (named(&"a ".repeat(100)), named("a"));
    assert!(long >= short + 100 * 150, "{long} {short}");
    // each currency of the payments kept
    let coded = |code: fn(usize) -> usize| {
        let files: Vec<String> = (0..200)
            .map(|n| plain(&paid("", false)).replace("USD", &format!("C{:02}", code(n))))
            .collect();
        least_then_large(&files)
    };
    let (many, one) = (coded(|n| n % 100), coded(|_| 0));
    assert!(many >= one + 99 * 64, "{many} {one}");
    // each file read, by its name
    let files_named = |length: usize| {
        let limits = |held_bytes| Limits {
            held_bytes,
            ..Limits::default()
        };
        let large = format!("<OFX>{}", " ".repeat(4_000_000));
        let names: Vec<String> = (0..100).map(|n| format!("{n:0length$}.ofx")).collect();
        let mut each: Vec<(&str, &[u8])> = names
            .iter()
            .map(|n| (n.as_str(), b"<OFX>".as_slice()))
            .collect();
        each.push(("z.ofx", large.as_bytes()));
        least(&files(&each), &words(), 100_000_000, limits).unwrap_or_default()
    };
    let (long, short) = (files_named(4000), files_named(10));
    assert!(long >= short + 100 * 3900, "{long} {short}");
}

/// The fewest bytes held that read the files and after them a large one
fn least_then_large(files_given: &[String]) -> u64 {
    let mut all = files_given.to_vec();
    all.push(format!("<OFX>{}", " ".repeat(4_000_000)));
    least_of(&all)
}

#[test]
fn a_file_longer_than_it_says_is_counted_as_read() {
    struct Short(Vec<u8>);
    impl Open for Short {
        fn open(&self) -> Result<Box<dyn std::io::Read + '_>, OpenError> {
            Ok(Box::new(self.0.as_slice()))
        }

        fn size(&self) -> Result<u64, OpenError> {
            Ok(10)
        }

        fn read_at(&self, _at: u64, _buf: &mut [u8]) -> Result<usize, OpenError> {
            Err(OpenError::Unreadable)
        }
    }
    let raw = format!("<OFX>{}", " ".repeat(4_000_000)).into_bytes();
    let file: Arc<dyn Open> = Arc::new(Short(raw));
    let files = Files::new(vec![("s.ofx".to_owned(), file)]);
    let limits = |held_bytes| Limits {
        held_bytes,
        ..Limits::default()
    };
    assert!(parse_with(&files, &ask(), limits(8_000_000)).is_ok());
    let over = parse_with(&files, &ask(), limits(3_000_000));
    assert!(matches!(over, Err(Stop::Refused(Refusal::OverLimit))));
}

#[test]
fn a_file_named_as_ofx_is_read_further_to_be_told() {
    let late = format!("{}<OFX>", " ".repeat(60_000));
    for (name, score) in [
        ("a.ofx", 0.98),
        ("a.QFX", 0.98),
        ("a.qbo", 0.98),
        ("a.dat", 0.0),
    ] {
        let files = files(&[(name, late.as_bytes())]);
        let mut b = Budget::new(Limits::default());
        assert_eq!(
            (IMPORTER.detect)(&files, &ask(), &mut b),
            Ok(score),
            "{name}"
        );
    }
}

#[test]
fn every_file_has_its_own_count_of_cells() {
    let text = plain(&paid("", false).repeat(50));
    let other = "x,y\n".repeat(1000);
    let reads = |names: &[&str], text: &str, cells: u64| {
        let each: Vec<(&str, &[u8])> = names.iter().map(|&n| (n, text.as_bytes())).collect();
        let limits = Limits {
            cells,
            ..Limits::default()
        };
        let parsed = parse_with(&files(&each), &ask(), limits);
        !matches!(parsed, Err(Stop::Refused(Refusal::OverLimit)))
    };
    let detects = |names: &[&str], cells: u64| {
        let each: Vec<(&str, &[u8])> = names.iter().map(|&n| (n, other.as_bytes())).collect();
        let limits = Limits {
            cells,
            ..Limits::default()
        };
        (IMPORTER.detect)(&files(&each), &ask(), &mut Budget::new(limits)).is_ok()
    };
    let one = (0..100_000).find(|&n| reads(&["a.ofx"], &text, n));
    assert!(one.is_some_and(|n| reads(&["a.ofx", "b.ofx"], &text, n)));
    let one = (0..100_000).find(|&n| detects(&["a.csv"], n));
    assert!(one.is_some_and(|n| n > 0 && detects(&["a.csv", "b.csv"], n)));
}

#[test]
fn days_not_on_the_calendar_are_noted() {
    let row = txn(&[("DTPOSTED", "20260230"), ("TRNAMT", "-1")], false);
    let out = parsed(&one(&plain(&row.repeat(2))), &ask());
    let noted = out.map(|r| r.notes.impossible);
    assert_eq!(noted, Some(vec!["2026-02-30".to_owned(); 2]));
}

#[test]
fn a_read_s_debug_has_no_text_of_the_file() {
    let out = parsed(&one(&plain(&paid("1", false))), &words());
    let said = format!("{out:?}");
    assert!(out.is_some() && !said.contains("Lakeside"), "{said}");
    let refused = read_file(b"<!DOCTYPE x>", Kind::Xml, 1, Limits::default()).err();
    assert!(!format!("{refused:?}").contains("s.ofx"));
}

#[test]
fn any_bytes_are_answered() {
    let sgml = format!(
        "{HEADER}<OFX>{}",
        statement("1", &paid("&#1;&amp;", false), false)
    );
    let xml = document(&statement("1", &paid("1", true), true), true);
    let utf16: Vec<u8> = [0xff, 0xfe]
        .into_iter()
        .chain("<OFX><é>".encode_utf16().flat_map(u16::to_le_bytes))
        .collect();
    for good in [sgml.into_bytes(), xml.into_bytes(), utf16] {
        for at in 0..good.len() {
            for other in [
                None,
                Some(b'<'),
                Some(b'>'),
                Some(b'&'),
                Some(0),
                Some(0xff),
            ] {
                let mut bytes = good.clone();
                match other {
                    Some(other) => bytes[at] = other,
                    None => bytes.truncate(at),
                }
                let answered = std::panic::catch_unwind(|| {
                    let files = files(&[("s.ofx", &bytes)]);
                    parsed(&files, &words()).is_some()
                });
                assert!(answered.is_ok());
            }
        }
    }
}

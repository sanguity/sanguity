//! C-CDA health summaries: visits, medicines, problems, allergies, vaccines and family history, held to what 0.4.2
//! gives for the same files, and to the importer's limits

use std::io::Cursor;
use std::sync::Arc;

use pycompat::date::{Date, DateTime, Offset};
use pycompat::json::{self, Key, Options, Style, Value};
use records::Edition;
use records::import::ccda::family::family;
use records::import::ccda::medicines::{allergies, meds};
use records::import::ccda::problems::problems;
use records::import::ccda::vaccines::immunizations;
use records::import::ccda::{IMPORTER, Out, load};
use records::import::people;
use records::import::{
    Ask, Budget, Files, Limits, Open, OpenError, Read, Refusal, Rel, Stop, Warning,
};

const TABLE: &str = include_str!("data/ccda_sections.tsv");

const PYTHON: Style = Style {
    ascii: true,
    sort_keys: false,
    compact: false,
};

struct Bytes(Vec<u8>);

impl Open for Bytes {
    fn open(&self) -> Result<Box<dyn std::io::Read + '_>, OpenError> {
        Ok(Box::new(Cursor::new(&self.0)))
    }

    fn size(&self) -> Result<u64, OpenError> {
        Ok(u64::try_from(self.0.len()).unwrap_or(u64::MAX))
    }

    fn read_at(&self, _at: u64, _buf: &mut [u8]) -> Result<usize, OpenError> {
        Err(OpenError::Unreadable)
    }
}

fn files(of: &[(&str, &[u8])]) -> Files {
    Files::new(
        of.iter()
            .map(|(rel, raw)| {
                let open: Arc<dyn Open> = Arc::new(Bytes(raw.to_vec()));
                ((*rel).to_owned(), open)
            })
            .collect(),
    )
}

fn ask(edition: Edition) -> Ask {
    let now = DateTime {
        date: Date {
            year: 2027,
            month: 1,
            day: 1,
        },
        hour: 12,
        minute: 0,
        second: 0,
        micro: 0,
        offset: Some(Offset(0, 0)),
    };
    Ask::new(edition, now)
}

fn parse_with(of: &[(&str, &[u8])], edition: Edition, limits: Limits) -> Result<Read, Stop> {
    (IMPORTER.parse)(&files(of), &ask(edition), &mut Budget::new(limits))
}

fn parse(of: &[(&str, &[u8])]) -> Read {
    parse_with(of, Edition::Server, Limits::default()).unwrap_or_default()
}

fn fixture(path: &str) -> Vec<u8> {
    let root = concat!(env!("CARGO_MANIFEST_DIR"), "/../../tests/fixtures/");
    std::fs::read(format!("{root}{path}")).unwrap_or_default()
}

fn read_json(text: &str) -> Value {
    let options = Options {
        max_depth: 32,
        keep_decimals: false,
    };
    json::read(text, &options).map_or(Value::Null, |read| read.value)
}

fn list(v: &Value) -> &[Value] {
    match v {
        Value::Array(items) => items,
        _ => &[],
    }
}

fn item(v: &Value, i: usize) -> &Value {
    list(v).get(i).unwrap_or(&Value::Null)
}

fn text(v: &Value) -> &str {
    match v {
        Value::Str(s) => s,
        _ => "",
    }
}

fn get<'a>(v: &'a Value, key: &str) -> &'a Value {
    match v {
        Value::Object(o) => o.get(key).unwrap_or(&Value::Null),
        _ => &Value::Null,
    }
}

fn string(s: &str) -> Value {
    Value::Str(s.to_owned())
}

fn strings<'a>(of: impl IntoIterator<Item = &'a str>) -> Value {
    Value::Array(of.into_iter().map(string).collect())
}

fn object(of: Vec<(&str, Value)>) -> Value {
    Value::Object(
        of.into_iter()
            .map(|(k, v)| (Key::from(k.to_owned()), v))
            .collect(),
    )
}

fn data_of(read: &Read) -> Value {
    read.data.node().into_value()
}

/// A parse as the table writes it
fn answer(read: &Read) -> Value {
    let warnings = read
        .warnings
        .iter()
        .map(|w| match w {
            Warning::Plain(text) => strings(["str", text]),
            Warning::Check(text) => strings(["Check", text]),
            Warning::NotRead { text, .. } => strings(["NotRead", text]),
            Warning::LeftOut { text, .. } => strings(["LeftOut", text]),
        })
        .collect();
    let mut took: Vec<&str> = read.took.iter().map(String::as_str).collect();
    took.sort_unstable();
    let mut told: Vec<&Rel> = read.notes.told.iter().map(|(rel, _)| rel).collect();
    told.sort_unstable();
    let whose = read
        .notes
        .whose
        .iter()
        .map(|p| strings([p.name.as_str(), p.born.as_str()]))
        .collect();
    object(vec![
        ("data", data_of(read)),
        ("warnings", Value::Array(warnings)),
        ("took", strings(took)),
        ("told", strings(told.iter().map(|s| s.as_str()))),
        ("whose", Value::Array(whose)),
    ])
}

/// What the server gave, with the people it noted put in the form the crate keeps them in
fn expected(given: &Value) -> Value {
    let Value::Object(given) = given else {
        return Value::Null;
    };
    let mut out = given.clone();
    if let Some(whose) = out.get_mut("whose") {
        let people = list(whose)
            .iter()
            .filter_map(|pair| people::person(text(item(pair, 0)), text(item(pair, 1))))
            .map(|p| strings([p.name.as_str(), p.born.as_str()]))
            .collect();
        *whose = Value::Array(people);
    }
    Value::Object(out)
}

fn parsed(of: &[(&str, &[u8])], edition: &str) -> Value {
    let edition = if edition == "phone" {
        Edition::Phone
    } else {
        Edition::Server
    };
    match parse_with(of, edition, Limits::default()) {
        Ok(read) => answer(&read),
        Err(Stop::Refused(refusal)) => object(vec![("refused", string(&refusal.said(edition)))]),
        Err(Stop::Unreadable) => Value::Null,
    }
}

/// What of one document's lists is taken back, left out for having no start date, or shares an id
fn lists(raw: &[u8]) -> Value {
    let (a, mut b) = (ask(Edition::Server), Budget::new(Limits::default()));
    let Ok(doc) = load(&"a.xml".to_owned(), raw, &a, &mut b) else {
        return Value::Null;
    };
    let Some(page) = doc.page() else {
        return Value::Null;
    };
    let mut out = Out::default();
    let Ok(undated) = meds(&page, &mut out, &mut b) else {
        return Value::Null;
    };
    let read = problems(&page, &mut out, &a, &mut b)
        .and_then(|()| allergies(&page, &mut out, &a, &mut b))
        .and_then(|()| immunizations(&page, &mut out, &mut b))
        .and_then(|()| family(&page, &mut out, &mut b));
    if read.is_err() {
        return Value::Null;
    }
    let said = |s: &Option<String>| s.as_deref().map_or(Value::Null, string);
    let withdrawn = out
        .withdrawn
        .iter()
        .map(|w| {
            Value::Array(vec![
                string(w.kind),
                said(&w.key),
                string(&w.name),
                said(&w.day),
            ])
        })
        .collect();
    let mut shared: Vec<&str> = out.shared.iter().map(String::as_str).collect();
    shared.sort_unstable();
    object(vec![
        ("withdrawn", Value::Array(withdrawn)),
        ("undated", strings(undated.iter().map(String::as_str))),
        ("shared", strings(shared)),
    ])
}

/// The table's rows: the function, what it is given, and what the server gives
fn rows() -> impl Iterator<Item = (&'static str, Value, Value)> {
    TABLE.lines().map(|line| {
        let mut parts = line.split('\t');
        let mut next = || parts.next().unwrap_or_default();
        (next(), read_json(next()), read_json(next()))
    })
}

/// A row's answer here and the server's, as text
fn both(name: &str, args: &Value, given: &Value) -> (String, String) {
    let first = item(args, 0);
    let (got, wanted) = match name {
        "fixture" => {
            let raw: Vec<(&str, Vec<u8>)> = list(first)
                .iter()
                .map(|path| {
                    let name = text(path).rsplit('/').next().unwrap_or_default();
                    (name, fixture(text(path)))
                })
                .collect();
            let of: Vec<(&str, &[u8])> = raw.iter().map(|(n, r)| (*n, r.as_slice())).collect();
            (parsed(&of, text(item(args, 1))), expected(given))
        }
        "parse" => {
            let of: Vec<(&str, &[u8])> = list(first)
                .iter()
                .map(|file| (text(item(file, 0)), text(item(file, 1)).as_bytes()))
                .collect();
            (parsed(&of, text(item(args, 1))), expected(given))
        }
        "named" => {
            let raw: Vec<Vec<u8>> = list(first).iter().map(|path| fixture(text(path))).collect();
            let of: Vec<(&str, &[u8])> = ["a.xml", "b.xml", "c.xml"]
                .into_iter()
                .zip(raw.iter().map(Vec::as_slice))
                .collect();
            (parsed(&of, text(item(args, 1))), expected(given))
        }
        _ => (lists(text(first).as_bytes()), given.clone()),
    };
    (json::write(&got, PYTHON), json::write(&wanted, PYTHON))
}

#[test]
fn table_matches() {
    let mut n = 0;
    for (name, args, given) in rows() {
        let (got, wanted) = both(name, &args, &given);
        n += 1;
        assert_eq!(got, wanted, "line {n}: {name}");
    }
    assert_eq!(n, 246);
}

/// The three recorded summaries, their whole answers
#[test]
fn recorded_ccda() {
    let mut cases = 0;
    for (name, args, given) in rows() {
        let path = text(item(item(&args, 0), 0));
        if name == "fixture"
            && list(item(&args, 0)).len() == 1
            && path.starts_with("importers/ccda/")
        {
            let (got, wanted) = both(name, &args, &given);
            assert_eq!(got, wanted, "{path}");
            cases += 1;
        }
    }
    assert_eq!(cases, 6, "three summaries, in each edition");
}

fn document(body: &str) -> Vec<u8> {
    format!("<ClinicalDocument xmlns=\"urn:hl7-org:v3\">{body}</ClinicalDocument>").into_bytes()
}

fn section(code: &str, body: &str) -> String {
    format!("<component><section><code code=\"{code}\"/>{body}</section></component>")
}

fn concern(observation: &str) -> String {
    format!("<entry><act><entryRelationship>{observation}</entryRelationship></act></entry>")
}

const MEDS: &str = "10160-0";
const PROBLEMS: &str = "11450-4";
const ALLERGIES: &str = "48765-2";
const VACCINES: &str = "11369-6";
const VISITS: &str = "46240-8";
const FAMILY: &str = "10157-6";

const TAKEN: &str = "<entry><substanceAdministration NOT><effectiveTime><low value=\"2026\"/></effectiveTime>\
    <consumable><manufacturedProduct><manufacturedMaterial><code displayName=\"NAME\"/></manufacturedMaterial>\
    </manufacturedProduct></consumable></substanceAdministration></entry>";

fn taken(name: &str, not: bool) -> String {
    let not = if not { "negationInd=\"true\"" } else { "" };
    TAKEN.replace("NOT", not).replace("NAME", name)
}

fn names<'a>(data: &'a Value, part: &str, field: &str) -> Vec<&'a str> {
    list(get(data, part))
        .iter()
        .map(|x| text(get(x, field)))
        .collect()
}

#[test]
fn negated_acts_are_not_records() {
    let problem = "<observation negationInd=\"true\"><value displayName=\"Asthma\"/></observation>";
    let substance = "<observation negationInd=\"true\"><participant><participantRole><playingEntity>\
        <code code=\"7980\" displayName=\"Penicillin\"/></playingEntity></participantRole></participant></observation>";
    let vaccine = taken("Influenza", true);
    let relative = "<entry><organizer><subject><relatedSubject><code code=\"MTH\"/></relatedSubject></subject>\
        <component><observation negationInd=\"true\"><value displayName=\"Asthma\"/></observation></component>\
        </organizer></entry>";
    let raw = document(
        &[
            section(MEDS, &taken("Metformin", true)),
            section(PROBLEMS, &concern(problem)),
            section(ALLERGIES, &concern(substance)),
            section(VACCINES, &vaccine),
            section(FAMILY, relative),
        ]
        .concat(),
    );
    let data = data_of(&parse(&[("a.xml", &raw)]));
    assert!(list(get(&data, "events")).is_empty());
    assert!(list(get(&data, "problems")).is_empty());
    assert!(list(get(&data, "familyHistory")).is_empty());
}

#[test]
fn one_problem_two_statuses_are_both_kept() {
    let stated = |status: &str| {
        concern(&format!(
            "<observation><value displayName=\"Asthma\"/><entryRelationship><observation><code code=\"33999-4\"/>\
             <value displayName=\"{status}\"/></observation></entryRelationship></observation>"
        ))
    };
    let raw = document(&section(
        PROBLEMS,
        &[stated("Active"), stated("Resolved")].concat(),
    ));
    let data = data_of(&parse(&[("a.xml", &raw)]));
    assert_eq!(names(&data, "problems", "status"), ["Active", "Resolved"]);
    assert_eq!(names(&data, "problems", "name"), ["Asthma", "Asthma"]);
}

#[test]
fn no_known_allergies_is_kept() {
    let none = "<observation negationInd=\"true\"><participant><participantRole><playingEntity/></participantRole>\
        </participant></observation>";
    let raw = document(&section(ALLERGIES, &concern(none)));
    let data = data_of(&parse(&[("a.xml", &raw)]));
    assert_eq!(
        names(&data, "problems", "name"),
        ["Allergy: No known allergies"]
    );
}

/// The records a document's own lists hold, without those each reading adds a point to
fn listed(data: &Value) -> Vec<String> {
    ["events", "problems", "familyHistory", "clinicWeights"]
        .iter()
        .map(|part| json::write(get(data, part), PYTHON))
        .collect()
}

#[test]
fn the_same_file_four_times_is_one() {
    for path in [
        "importers/ccda/maple-grove-ccd/maple-grove-ccd.xml",
        "importers/ccda/harbor-view-ccd/harbor-view-ccd.xml",
        "family/family-ccda.xml",
    ] {
        let raw = fixture(path);
        let one = data_of(&parse(&[("a.xml", &raw)]));
        let four = data_of(&parse(&[
            ("a.xml", &raw),
            ("b.xml", &raw),
            ("c.xml", &raw),
            ("d.xml", &raw),
        ]));
        assert_eq!(listed(&four), listed(&one), "{path}");
    }
}

/// The same three files with their names the other way round
#[test]
fn order_of_files_changes_no_key() {
    let keys: Vec<Vec<String>> = rows()
        .filter(|(name, ..)| *name == "named")
        .map(|(name, args, given)| {
            let (got, wanted) = both(name, &args, &given);
            assert_eq!(got, wanted);
            let data = read_json(&got);
            let data = get(&data, "data");
            let mut keys: Vec<String> = ["events", "problems", "familyHistory"]
                .iter()
                .flat_map(|part| list(get(data, part)))
                .map(|record| text(get(record, "key")).to_owned())
                .collect();
            keys.sort_unstable();
            keys
        })
        .collect();
    assert_eq!(keys.len(), 2);
    assert!(keys.iter().all(|of| of.len() > 10), "{keys:?}");
    assert_eq!(keys.first(), keys.last());
}

fn over(raw: &[u8], limits: Limits) -> bool {
    matches!(
        parse_with(&[("a.xml", raw)], Edition::Server, limits),
        Err(Stop::Refused(Refusal::OverLimit))
    )
}

fn held(bytes: u64) -> Limits {
    Limits {
        held_bytes: bytes,
        ..Limits::default()
    }
}

fn needs(raw: &[u8], limits: impl Fn(u64) -> Limits) -> u64 {
    let (mut short, mut enough) = (0, 1_u64 << 30);
    while enough - short > 1000 {
        let middle = u64::midpoint(short, enough);
        if over(raw, limits(middle)) {
            short = middle;
        } else {
            enough = middle;
        }
    }
    enough
}

fn cells(cells: u64) -> Limits {
    Limits {
        cells,
        ..Limits::default()
    }
}

/// What is held for a document beside its tree
fn beside_the_tree(raw: &[u8]) -> u64 {
    let mut b = Budget::new(Limits::default());
    let Ok(doc) = load(&"a.xml".to_owned(), raw, &ask(Edition::Server), &mut b) else {
        return 0;
    };
    needs(raw, held).saturating_sub(u64::try_from(doc.tree.held()).unwrap_or_default())
}

/// 300 names of 2,000 characters, each of its own
fn long_names() -> impl Iterator<Item = String> {
    let long = "y".repeat(2000);
    (0..300).map(move |n| format!("{long}{n}"))
}

/// What is taken while a list is read is counted: copies of its names, and the sets that tell a record read before
#[test]
fn what_a_list_takes_is_held() {
    // 600,000 bytes of names
    let names = 600_000;
    let medicines: String = long_names().map(|n| taken(&n, false)).collect();
    let value =
        |n: &str| format!("<value displayName=\"{n}\" codeSystem=\"2.16.840.1.113883.6.96\"/>");
    let observations: String = long_names()
        .map(|n| format!("<observation>{}</observation>", value(&n)))
        .collect();
    let visit = format!(
        "<entry><encounter><effectiveTime value=\"2026\"/>{observations}</encounter></entry>"
    );
    let conditions: String = long_names()
        .map(|n| {
            format!(
                "<component><observation>{}</observation></component>",
                value(&n)
            )
        })
        .collect();
    let relative = format!("<entry><organizer>{conditions}</organizer></entry>");
    let reasons: String = long_names()
        .map(|n| {
            format!(
                "<entryRelationship typeCode=\"RSON\"><observation>{}</observation></entryRelationship>",
                value(&n)
            )
        })
        .collect();
    let vaccine = taken("Flu", false).replace(
        "</substanceAdministration>",
        &format!("{reasons}</substanceAdministration>"),
    );
    // the names are in the tree already: what is held beside it is each further copy
    for (code, body, copies) in [
        (MEDS, medicines, 3),
        (VISITS, visit, 2),
        (FAMILY, relative, 2),
        (VACCINES, vaccine, 2),
    ] {
        let raw = document(&section(code, &body));
        let got = beside_the_tree(&raw);
        assert!(got >= copies * names, "{code}: {got} for {copies}");
    }
}

/// A medicine with no start date is kept by its name for the note, beside what its narrative is kept by
#[test]
fn the_names_with_no_start_date_are_held() {
    let named = |i: usize| {
        format!(
            "<entry><substanceAdministration><consumable><manufacturedProduct><manufacturedMaterial><code>\
             <originalText><reference value=\"#n{i}\"/></originalText></code></manufacturedMaterial>\
             </manufacturedProduct></consumable></substanceAdministration></entry>"
        )
    };
    // 300 names of their own, each the one inside it and its number
    let mut narrative = "w ".repeat(1000);
    for i in 0..300 {
        narrative = format!("<content ID=\"n{i}\">{i} {narrative}</content>");
    }
    let entries: String = (0..300).map(named).collect();
    let raw = document(&section(
        MEDS,
        &format!("<text>{narrative}</text>{entries}"),
    ));
    let got = beside_the_tree(&raw);
    assert!(got >= 1_100_000, "{got}");
}

/// `n` elements inside one another around `length` characters, each referred to once by `named`, or all of the
/// references to the first
fn referred(n: usize, length: usize, one: bool, named: impl Fn(usize) -> String) -> String {
    // of four bytes each, so that what is kept of them is more than loading takes
    let mut narrative = "\u{1d568}".repeat(length);
    for i in 0..n {
        narrative = format!("<content ID=\"n{i}\">{narrative}</content>");
    }
    let entries: String = (0..n).map(|i| named(if one { 0 } else { i })).collect();
    format!("<text>{narrative}</text>{entries}")
}

#[test]
fn the_narrative_kept_is_held() {
    let reference = |i: usize| format!("<reference value=\"#n{i}\"/>");
    // a vaccine with no date gives no record, and comments that say the same give one note
    let vaccine = |i: usize| {
        taken("", false)
            .replace("<effectiveTime><low value=\"2026\"/></effectiveTime>", "")
            .replace(
                "<code displayName=\"\"/>",
                &format!("<code><originalText>{}</originalText></code>", reference(i)),
            )
    };
    let comment = |i: usize| {
        format!(
            "<entry><act><entryRelationship><observation negationInd=\"true\"/></entryRelationship><entryRelationship>\
             <act><code code=\"48767-8\"/><text>{}</text></act></entryRelationship></act></entry>",
            reference(i)
        )
    };
    for (code, n, length, named, least) in [
        (
            VACCINES,
            200,
            4000,
            &vaccine as &dyn Fn(usize) -> String,
            500_000,
        ),
        (ALLERGIES, 150, 600, &comment, 100_000),
    ] {
        let each = document(&section(code, &referred(n, length, false, named)));
        let once = document(&section(code, &referred(n, length, true, named)));
        let more = needs(&each, held).saturating_sub(needs(&once, held));
        assert!(more >= least, "{code}: {more}");
    }
}

/// A medicine with no date whose name is a long text, whose copies are held from then: the most is held after the
/// file has been loaded, on either width (a text much longer makes the loading the most on 32 bit)
fn long_first() -> String {
    let named = format!(
        "<code><originalText>{}</originalText></code>",
        "y".repeat(260_000)
    );
    let medicine = taken("", false)
        .replace("<effectiveTime><low value=\"2026\"/></effectiveTime>", "")
        .replace("<code displayName=\"\"/>", &named);
    section(MEDS, &medicine)
}

#[test]
fn the_places_of_a_note_and_the_days_noted_are_held() {
    let reactions = "<observation><value displayName=\"x\"/></observation>".repeat(20_000);
    let noted = |kind: &str| {
        document(
            &(long_first()
                + &section(
                    ALLERGIES,
                    &format!(
                        "<entry><act><entryRelationship><observation negationInd=\"true\"><entryRelationship typeCode=\"{kind}\">\
                 {reactions}</entryRelationship></observation></entryRelationship></act></entry>"
                    ),
                )),
        )
    };
    let more = needs(&noted("MFST"), held).saturating_sub(needs(&noted("MFSX"), held));
    assert!(more >= 300_000, "places: {more}");
    let observations =
        "<entryRelationship><observation negationInd=\"true\"/></entryRelationship>".repeat(20_000);
    let dated = |day: &str| {
        document(
            &(long_first()
                + &section(
                    PROBLEMS,
                    &format!(
                        "<entry><act><effectiveTime value=\"{day}\"/>{observations}</act></entry>"
                    ),
                )),
        )
    };
    let more = needs(&dated("20260230"), held).saturating_sub(needs(&dated("20260228"), held));
    assert!(more >= 600_000, "days: {more}");
}

/// A long text is copied while a record is made of it, and those copies are held
#[test]
fn the_copies_of_a_long_text_are_held() {
    let long = "w ".repeat(1 << 17);
    let length = u64::try_from(long.len()).unwrap_or_default();
    let orig = format!("<originalText>{long}</originalText>");
    let narrative = format!("<text><content ID=\"n\">{long}</content></text>");
    let referred = "<originalText><reference value=\"#n\"/></originalText>";
    let medicine = |material: &str, extra: &str| {
        format!(
            "<entry><substanceAdministration><effectiveTime value=\"2026\"/>{extra}<consumable><manufacturedProduct>\
             <manufacturedMaterial>{material}</manufacturedMaterial></manufacturedProduct></consumable>\
             </substanceAdministration></entry>"
        )
    };
    let named = "<code displayName=\"X\"/>";
    let of_code = |tag: &str, inside: &str| format!("<{tag}>{inside}</{tag}>");
    let custodian = format!(
        "<custodian><assignedCustodian><representedCustodianOrganization><name>{long}</name>\
         </representedCustodianOrganization></assignedCustodian></custodian>"
    );
    for (what, raw) in [
        (
            "a medicine's name",
            document(&section(MEDS, &medicine(&of_code("code", &orig), ""))),
        ),
        (
            "a medicine's name in the narrative",
            document(&section(
                MEDS,
                &(narrative.clone() + &medicine(&of_code("code", referred), "")),
            )),
        ),
        (
            "instructions",
            document(&section(
                MEDS,
                &medicine(named, &format!("<text>{long}</text>")),
            )),
        ),
        (
            "a problem",
            document(&section(
                PROBLEMS,
                &concern(&format!(
                    "<observation>{}</observation>",
                    of_code("value", &orig)
                )),
            )),
        ),
        (
            "an unread section's title",
            document(&section("1-1", &format!("<title>{long}</title><entry/>"))),
        ),
        (
            "an organisation's name",
            document(&(custodian + &section(PROBLEMS, ""))),
        ),
    ] {
        let got = needs(&raw, held);
        assert!(got >= 5 * length, "{what}: {got}");
    }
}

/// What is held for the copies of a long text is let go of with its document
#[test]
fn the_copies_are_let_go_of_with_their_document() {
    let long = document(&section(
        "1-1",
        &format!("<title>{}</title><entry/>", "w ".repeat(1 << 17)),
    ));
    let many = document(&section(PROBLEMS, &"<id/>".repeat(20_000)));
    let of = |files: &[(&str, &[u8])]| {
        let (mut short, mut enough) = (0, 1_u64 << 30);
        while enough - short > 1000 {
            let middle = u64::midpoint(short, enough);
            if parse_with(files, Edition::Server, held(middle)).is_err() {
                short = middle;
            } else {
                enough = middle;
            }
        }
        enough
    };
    let alone = of(&[("b.xml", &many)]);
    let after = of(&[("a.xml", &long), ("b.xml", &many)]);
    assert!(
        after < alone + 500_000,
        "{alone} alone, {after} after another"
    );
}

/// What a document's narrative and undated names are counted as is let go of with it
#[test]
fn each_document_lets_go_of_its_own() {
    let names: String = (0..200)
        .map(|i| {
            format!(
                "<entry><substanceAdministration><consumable><manufacturedProduct><manufacturedMaterial><code>\
                 <originalText><reference value=\"#n{i}\"/></originalText></code></manufacturedMaterial>\
                 </manufacturedProduct></consumable></substanceAdministration></entry>"
            )
        })
        .collect();
    let mut narrative = "w ".repeat(4000);
    for i in 0..200 {
        narrative = format!("<content ID=\"n{i}\">{i} {narrative}</content>");
    }
    let raw = document(&section(MEDS, &format!("<text>{narrative}</text>{names}")));
    let of = |n: usize| {
        let named: Vec<String> = (0..n).map(|i| format!("{i}.xml")).collect();
        let files: Vec<(&str, &[u8])> = named.iter().map(|name| (name.as_str(), &*raw)).collect();
        let (mut short, mut enough) = (0, 1_u64 << 30);
        while enough - short > 1000 {
            let middle = u64::midpoint(short, enough);
            if parse_with(&files, Edition::Server, held(middle)).is_err() {
                short = middle;
            } else {
                enough = middle;
            }
        }
        enough
    };
    let (one, four) = (of(1), of(4));
    assert!(four < one + 500_000, "{one} for one, {four} for four");
}

/// An organisation's name is copied for each record, and each copy counted; and a date as written, kept for its
/// concern, for each observation
#[test]
fn the_copies_for_each_record_are_counted() {
    let long = "y".repeat(64_000);
    let custodian = |name: &str| {
        format!(
            "<custodian><assignedCustodian><representedCustodianOrganization><name>{name}</name>\
             </representedCustodianOrganization></assignedCustodian></custodian>"
        )
    };
    let each = |of: &dyn Fn(usize) -> String| (0..50).map(of).collect::<String>();
    let value = |i: usize| format!("<value displayName=\"x{i}\"/>");
    for (what, code, body) in [
        (
            "problems",
            PROBLEMS,
            each(&|i| concern(&format!("<observation>{}</observation>", value(i)))),
        ),
        (
            "allergies",
            ALLERGIES,
            each(&|i| {
                concern(&format!(
                    "<observation><participant><participantRole><playingEntity><code displayName=\"x{i}\"/>\
                     </playingEntity></participantRole></participant></observation>"
                ))
            }),
        ),
        (
            "none known",
            ALLERGIES,
            each(&|i| {
                concern(&format!(
                    "<observation negationInd=\"true\"><effectiveTime value=\"19{:02}\"/></observation>",
                    i
                ))
            }),
        ),
        (
            "relatives",
            FAMILY,
            each(&|i| {
                format!(
                    "<entry><organizer><component><observation>{}</observation></component></organizer></entry>",
                    value(i)
                )
            }),
        ),
        ("medicines", MEDS, each(&|i| taken(&format!("x{i}"), false))),
    ] {
        let of = |name: &str| needs(&document(&(custodian(name) + &section(code, &body))), cells);
        let more = of(&long).saturating_sub(of("y"));
        assert!(more >= 50 * 900, "{what}: {more}");
    }
    // records that copy it twice: a visit's own and its line, a result's and its lab day's, and for a record keyed by
    // its entry's id, whose that id is
    let identified = each(&|i| {
        concern(&format!("<observation>{}</observation>", value(i))).replace(
            "<act>",
            &format!("<act><id root=\"2.16.840.1\" extension=\"{i}\"/>"),
        )
    });
    let visited = each(&|i| {
        format!(
            "<entry><encounter><effectiveTime value=\"19{i:02}\"/><code displayName=\"x\"/></encounter></entry>"
        )
    });
    let observed = |code: &str, i: usize| {
        format!(
            "<entry><organizer><component><observation>{code}<effectiveTime value=\"19{i:02}\"/>\
             <value value=\"1\"/></observation></component></organizer></entry>"
        )
    };
    let resulted = each(&|i| observed("<code displayName=\"x\"/>", i));
    let pulse = each(&|i| {
        observed(
            "<code code=\"8867-4\" codeSystem=\"2.16.840.1.113883.6.1\"/>",
            i,
        )
    });
    let weighed = each(&|i| {
        observed(
            "<code code=\"29463-7\" codeSystem=\"2.16.840.1.113883.6.1\"/>",
            i,
        )
        .replace("value=\"1\"", "value=\"70\" unit=\"kg\"")
    });
    let vaccinated = each(&|i| taken(&format!("x{i}"), false));
    for (what, code, body, copies) in [
        ("records keyed by id", PROBLEMS, identified, 2),
        ("visits", VISITS, visited, 2),
        ("results", "30954-2", resulted, 2),
        ("vital signs", "8716-3", pulse, 1),
        ("weights", "8716-3", weighed, 1),
        ("vaccines", VACCINES, vaccinated, 1),
    ] {
        let of = |name: &str| needs(&document(&(custodian(name) + &section(code, &body))), cells);
        let more = of(&long).saturating_sub(of("y"));
        assert!(more >= copies * 50 * 950, "{what}: {more}");
    }
    let observations =
        "<entryRelationship><observation negationInd=\"true\"/></entryRelationship>".repeat(200);
    let written = |date: &str| {
        document(&section(
            PROBLEMS,
            &format!("<entry><act><effectiveTime value=\"{date}\"/>{observations}</act></entry>"),
        ))
    };
    let more = needs(&written(&long), cells).saturating_sub(needs(&written("2026"), cells));
    assert!(more >= 200 * 900, "a date as written: {more}");
}

/// What is walked is counted as work, again each time
#[test]
fn what_is_walked_is_counted() {
    // the same elements inside an entry, which is gone over, and beside it
    let filler = "<id/>".repeat(20_000);
    let observation = |inside: &str| {
        format!(
            "<entry><act><entryRelationship><observation>{inside}</observation></entryRelationship></act></entry>"
        )
    };
    let entry = |tag: &str, inside: &str| format!("<entry><{tag}>{inside}</{tag}></entry>");
    for (code, inside, beside) in [
        (PROBLEMS, observation(&filler), observation("") + &filler),
        (
            FAMILY,
            entry("organizer", &filler),
            entry("organizer", "") + &filler,
        ),
        (
            VACCINES,
            entry("substanceAdministration", &filler),
            entry("substanceAdministration", "") + &filler,
        ),
    ] {
        let of = |body: &str| needs(&document(&section(code, body)), cells);
        let more = of(&inside).saturating_sub(of(&beside));
        assert!(more >= 15_000, "{code}: {more}");
    }
    let sections = format!(
        "{}{}",
        "<component><section><code code=\"10160-0\"/>".repeat(300),
        "</section></component>".repeat(300)
    );
    let got = needs(&document(&sections), cells);
    assert!(got >= 40_000, "sections inside sections: {got}");

    // each pair differs in one long text alone
    let long = "y".repeat(640_000);
    let medicine = |name: &str| document(&section(MEDS, &taken(name, false)));
    let comment = |text: &str| {
        document(&section(
            ALLERGIES,
            &concern(&format!(
                "<observation negationInd=\"true\"><entryRelationship><act><code code=\"48767-8\"/><text>{text}</text>\
                 </act></entryRelationship></observation>"
            )),
        ))
    };
    for (of, with, without) in [
        ("a medicine's name", medicine(&long), medicine("y")),
        ("a comment", comment(&long), comment("y")),
    ] {
        let more = needs(&with, cells).saturating_sub(needs(&without, cells));
        assert!(more >= 8_000, "{of}: {more}");
    }

    // a concern's comments are read once and counted for each record they may be the note of
    let observations =
        "<entryRelationship><observation negationInd=\"true\"/></entryRelationship>".repeat(500);
    let noted = |n: usize| {
        let comments: String = (0..n)
            .map(|i| {
                format!(
                    "<entryRelationship><act><code code=\"48767-8\"/><text>{i} {}</text></act></entryRelationship>",
                    "w ".repeat(300)
                )
            })
            .collect();
        document(&section(
            ALLERGIES,
            &format!("<entry><act>{observations}{comments}</act></entry>"),
        ))
    };
    let more = needs(&noted(1), cells).saturating_sub(needs(&noted(0), cells));
    assert!(more >= 4_000, "comments: {more}");
}

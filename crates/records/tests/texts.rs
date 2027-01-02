//! The bundled texts and plain words, against what the server makes of them

#[path = "common/assembly.rs"]
mod assembly;
mod common;

use std::fs;

use pycompat::date::{Date, DateTime};
use pycompat::json::{Int, Value};
use pycompat::zone::Zone;
use records::LogicError;
use records::assemble::{Assembled, Mode};
use records::error::Table;
use records::snapshot::ctx::{Ctx, Settings, Viewer};
use records::snapshot::records::Map;
use records::snapshot::rows::{Rows, SettingRow};
use records::snapshot::shelf::Presets;
use records::texts::{explain, lab_pages, presets, words};
use sha2::{Digest, Sha256};

use assembly::{held, json, put_together};
use common::canon;
use common::recorded::{self, Case, World};

// the shared helper this program has no use for
const _: fn() = || {
    let _ = (assembly::event, assembly::import, assembly::person);
};

fn table(name: &str) -> String {
    let path = recorded::repository().join(format!("crates/records/tests/data/{name}"));
    // a table that can't be read is empty, which the counts of what is compared show
    fs::read_to_string(path).unwrap_or_default()
}

fn text(t: &str) -> Value {
    Value::Str(t.to_owned())
}

fn maybe(t: Option<String>) -> Value {
    t.map_or(Value::Null, Value::Str)
}

fn str_of(v: &Value) -> &str {
    match v {
        Value::Str(s) => s,
        _ => "not a text",
    }
}

fn items(v: &Value) -> &[Value] {
    match v {
        Value::Array(a) => a,
        _ => &[],
    }
}

fn object(fields: Vec<(&str, Value)>) -> Value {
    let mut map = Map::new();
    for (key, value) in fields {
        map.insert(key.to_owned(), value);
    }
    Value::Object(map)
}

#[test]
fn words_as_the_server_puts_them() {
    let mut wrong = Vec::new();
    let mut compared = 0;
    for line in table("records_words.tsv").lines() {
        let mut fields = line.split('\t');
        let kind = fields.next().unwrap();
        let given = json(fields.next().unwrap());
        let held = json(fields.next().unwrap());
        let first = items(&given).first().cloned().unwrap_or(Value::Null);
        let got = match kind {
            "plain" => {
                let html = items(&given).get(1) == Some(&Value::Bool(true));
                text(&words::plain(&first, html))
            }
            "line" => text(&words::line(str_of(&given))),
            "day" => maybe(words::day_said(str_of(&given))),
            "none" => {
                let day = str_of(&given);
                let none = [words::no_start(day), words::no_end(day), words::no_day(day)];
                Value::Array(none.map(Value::Bool).to_vec())
            }
            "time" => maybe(words::time_said(str_of(&given))),
            "moment" => maybe(words::moment_said(str_of(&given))),
            "cut" => {
                let most = match items(&given).get(1) {
                    Some(Value::Int(Int::Small(n))) => usize::try_from(*n).unwrap_or_default(),
                    _ => 0,
                };
                text(&words::cut(str_of(&first), most))
            }
            _ => Value::Null,
        };
        compared += 1;
        if canon::dumps(&got) != canon::dumps(&held) {
            wrong.push(line.to_owned());
        }
    }
    assert!(compared > 3000, "{compared}");
    assert!(
        wrong.is_empty(),
        "{}: {:#?}",
        wrong.len(),
        &wrong[..wrong.len().min(20)]
    );
}

/// HTML that 3.12's patch releases read differently, as the image's Python reads it
#[test]
fn html_left_open_or_oddly_closed_reads_as_the_image_reads_it() {
    for (html, held) in [
        ("a<plaintext></plaintext>b &amp;", "a</plaintext>b &amp;"),
        ("a<textarea><b>&amp;</textarea>c", "a<b>&c"),
        ("a<title>x</title>b<title>y", "ab"),
        ("a<xmp><b>&amp;</xmp>c", "a<b>&amp;c"),
        ("a<iframe><p>&lt;</iframe>c", "a<p>&lt;c"),
        ("a<title><br></title>b", "ab"),
        ("a<noembed><br></noembed>b", "a<br>b"),
        ("a<noframes><br></noframes>b", "a<br>b"),
        ("a<!-->b", "ab"),
        ("a<!--->b", "ab"),
        ("a<!-- x --!>b", "ab"),
        ("a<!-- x", "a"),
        ("a<!x --", "a"),
        ("a<![CDATA[y]]>b", "ab"),
        ("a<![if y]>b", "ab"),
        ("a<![if y>b", "ab"),
        ("a<![CDATA[y", "a"),
        ("a<!DOCTYPE x", "a"),
        ("a<?pi", "a"),
        ("a</ p>b", "ab"),
        ("a</3>b", "ab"),
        ("a</", "a</"),
        ("a</p", "a"),
        ("a<p b='c", "a"),
        ("a<p b= 'c>d", "a\nd"),
        ("a<p b ='c>d", "a\nd"),
        ("a<p/ >b", "a\nb"),
        ("a<script>b", "a"),
        ("a<script>b</scriptx>c</script>d", "ad"),
        ("a<style>b</style >c", "ac"),
        ("a<x y=\"1\"z>b", "ab"),
        ("a<b c=>d", "ad"),
        ("a<br/></br>b", "a\nb"),
        ("a</br>b", "a\nb"),
        ("a<p></p x='>'>b", "a\nb"),
        ("TSH <a lot", "TSH"),
        (
            "a<textarea>x</textareaq><b>y</textarea>c",
            "ax</textareaq><b>yc",
        ),
        ("a<![CDATA[>b]]>c", "ac"),
        // the end of a comment may follow another "-"
        ("a<!--->b<!--->c", "ac"),
        ("a<!--x--->c", "ac"),
    ] {
        assert_eq!(words::read_html(html), held, "{html}");
    }
}

#[test]
fn numbers_tags_and_kept_files_are_told_apart() {
    assert_eq!(words::plain(&Value::Float(12.345), false), "12.3");
    // a tag's attributes stand after a space
    assert_eq!(words::plain(&text("a <i-x=1> b"), false), "a <i-x=1> b");
    for kind in [
        "image/svg+xml;base64,",
        "application/vnd.x-y;base64,",
        "text/plain,",
    ] {
        let html = format!(
            "<img alt='x' src=\"data:{kind}{}\">b",
            "A".repeat(words::HTML_MOST)
        );
        assert_eq!(words::read_html(&html), "b", "{kind}");
    }
}

#[test]
fn a_long_html_text_is_cut_and_says_so() {
    let word = "a ".repeat(words::HTML_MOST / 2);
    assert_eq!(
        words::read_html(&word),
        word.trim_end_matches(pycompat::text::is_space)
    );
    let longer = format!("{word}b");
    assert_eq!(
        words::read_html(&longer),
        format!(
            "{}\n{}",
            word.trim_end_matches(pycompat::text::is_space),
            words::CUT_SAID
        )
    );
    // a picture kept in the text is not counted against it
    let picture = format!(
        "<img src='data:image/png;base64,{}'>b",
        "A".repeat(words::HTML_MOST)
    );
    assert_eq!(words::read_html(&picture), "b");
    for kept in ["\"data:a/b;x\"", "'DATA:a.b+c-d/e_f,x y'"] {
        let text = format!("{}<a x={kept}>z", "y".repeat(words::HTML_MOST));
        assert!(words::read_html(&text).ends_with(words::CUT_SAID));
    }
}

#[test]
fn suggestions_as_the_server_makes_them() {
    let shelf = recorded::shelf().unwrap();
    let mut compared = 0;
    let mut wrong = Vec::new();
    for line in table("records_presets.tsv").lines() {
        let (given, held) = line.split_once('\t').unwrap();
        let problems = json(given);
        let got = presets::suggestions(&shelf.presets, Some(&problems)).unwrap();
        compared += 1;
        if canon::dumps(&Value::Array(got)) != canon::dumps(&json(held)) {
            wrong.push(given.to_owned());
        }
    }
    assert!(compared >= 400, "{compared}");
    assert!(
        wrong.is_empty(),
        "{}: {:#?}",
        wrong.len(),
        &wrong[..wrong.len().min(10)]
    );
}

fn suggested(doc: &str, problem: &str) -> Vec<String> {
    let presets = Presets(json(doc));
    let found = presets::suggestions(&presets, Some(&json(&format!("[{problem}]"))));
    let found = found.unwrap_or_default().into_iter();
    found
        .map(|one| match one {
            Value::Object(one) => one.get("id").map_or("", str_of).to_owned(),
            _ => String::new(),
        })
        .collect()
}

#[test]
fn a_problems_code_and_words_are_weighed_against_each_other() {
    let doc = r#"{"conditions": [
        {"id": "a", "name": "A", "synonyms": ["sugar"], "icd10": ["E11"]},
        {"id": "b", "name": "B", "synonyms": ["sugar"], "icd10": ["E.11"]}]}"#;
    // of codes as long as each other the first listed, of words as long both
    let coded = r#"{"name": "x", "code": "E11.9", "system": "icd-10-cm"}"#;
    assert_eq!(suggested(doc, coded), ["a"]);
    assert_eq!(suggested(doc, r#"{"name": "sugar"}"#), ["a", "b"]);

    let shelf = recorded::shelf().unwrap();
    let file = canon::dumps(&shelf.presets.0);
    // an except word sets the code aside too
    let excepted = r#"{"name": "Pulmonary hypertension", "code": "I10", "system": "icd-10-cm"}"#;
    assert!(!suggested(&file, excepted).contains(&"hypertension".to_owned()));
    // a code that says a history of something makes it past
    let history = r#"{"name": "Hypertension", "code": "Z86.79", "system": "icd-10-cm"}"#;
    assert!(suggested(&file, history).is_empty());
    assert_eq!(
        suggested(&file, r#"{"name": "Hypertension"}"#),
        ["hypertension"]
    );
    // a code of a family's history, and one that is no ICD-10 code
    let family = r#"{"name": "Hypertension", "code": "Z82.49", "system": "icd-10-cm"}"#;
    assert!(suggested(&file, family).is_empty());
    let no_code = r#"{"name": "x", "code": "I10-9", "system": "icd-10-cm"}"#;
    assert!(suggested(&file, no_code).is_empty());
    // a code's letters are read as capitals, a long s among them
    let doc = r#"{"conditions": [{"id": "c", "name": "C", "synonyms": [], "icd10": ["S11"]}]}"#;
    let long_s = r#"{"name": "x", "code": "\u017f11", "system": "icd-10-cm"}"#;
    assert_eq!(suggested(doc, long_s), ["c"]);
    // a condition is offered with the first problem that names it
    let both = r#"[{"name": "HTN"}, {"name": "Hypertension"}]"#;
    let found = presets::suggestions(&shelf.presets, Some(&json(both))).unwrap();
    assert!(canon::dumps(&Value::Array(found)).contains("HTN"));
}

/// The child case's offer of one lab marked for adults, born this many years before today
fn adult_only(born: impl Fn(u16) -> u16, adult: &str, reader: Option<&Zone>) -> usize {
    // nothing read is no count a case expects
    let unread = usize::MAX;
    let cases = recorded::cases("texts").unwrap_or_default();
    let case = cases
        .into_iter()
        .find(|case| case.id.starts_with("server/made/child"));
    let Some(Ok(Some((mut rows, mut world)))) = case.map(|case| held(&case)) else {
        return unread;
    };
    world.shelf.presets = Presets(json(&format!(
        r#"{{"_about": "a", "_review": "r", "systems": [],
        "labs": {{"2093-3": {{"name": "Cholesterol", "adult": {adult}}}}},
        "conditions": [{{"id": "x", "name": "X", "system": "s", "synonyms": [], "sources": [],
        "reviewed": false, "labs": ["2093-3"], "home": []}}]}}"#
    )));
    let mut today = world.today;
    today.year = born(today.year);
    rows.settings.retain(|row| &*row.key != "person.birthDate");
    rows.settings.push(SettingRow {
        id: i64::MAX,
        key: "person.birthDate".into(),
        profile_id: rows.profiles.first().map(|p| p.id),
        user_id: None,
        value: Some(Value::Str(today.isoformat())),
        sealed: None,
        changed: 0,
        changed_by: None,
    });
    let mut ctx = world.ctx();
    // an instant that is a day later for the reader given, whose birthday it then is
    if reader.is_some() {
        let (Some(now), Some(server), Some(theirs)) = (
            DateTime::parse("2027-06-15T23:00:00+00:00"),
            Date::parse("2027-06-15"),
            Date::parse("2027-06-16"),
        ) else {
            return unread;
        };
        (ctx.now, ctx.today, today) = (now, server, theirs);
        today.year = born(today.year);
        rows.settings
            .last_mut()
            .into_iter()
            .for_each(|row| row.value = Some(Value::Str(today.isoformat())));
    }
    let (owner, settings) = owner_of(&rows, &ctx);
    let viewer = Viewer {
        user: owner,
        settings: &settings,
        zone: reader.unwrap_or(ctx.zone),
    };
    let Ok(Value::Object(offer)) = presets::offer(None, &viewer, &ctx) else {
        return unread;
    };
    let conditions = offer.get("conditions").map_or(&[][..], items);
    let Some(Value::Object(first)) = conditions.first() else {
        return unread;
    };
    first.get("adultOnly").map_or(&[][..], items).len()
}

#[test]
fn a_lab_for_adults_is_offered_from_the_eighteenth_birthday() {
    assert_eq!(adult_only(|year| year - 17, "true", None), 1);
    assert_eq!(adult_only(|year| year - 18, "true", None), 0);
    // by the reader's day, not the server's
    let ahead = Zone::named("Pacific/Auckland").unwrap();
    assert_eq!(adult_only(|year| year - 18, "true", Some(&ahead)), 0);
    // adult only where the file says it with true
    assert_eq!(adult_only(|year| year - 17, "\"yes\"", None), 0);
}

#[test]
fn a_file_stays_under_its_size_and_names_keep_their_first_entry() {
    let file = |bytes: usize| {
        let doc = "{\"labs\": []}";
        format!("{doc}{}", " ".repeat(bytes - doc.len()))
    };
    assert!(explain::read(file(explain::MAX_BYTES - 1).as_bytes()).is_ok());
    assert!(explain::read(file(explain::MAX_BYTES).as_bytes()).is_err());

    let mut shelf = recorded::shelf().unwrap();
    let lab = r#"{"labs": [], "aka": ["Same"], "measures": "m", "why": "w", "source": "s",
        "reviewed": false}"#;
    shelf.explanations.0 = json(&format!(
        r#"{{"sources": {{"s": {{"credit": "c"}}}}, "labs": [{lab}, {lab}], "panels": [],
        "units": [], "terms": []}}"#
    ));
    let index = explain::index(&shelf).unwrap();
    assert!(
        canon::dumps(&index).contains("\"Same\": 0") || canon::dumps(&index).contains("\"Same\":0")
    );
    // a page's site is found by its address's host, whatever its capitals
    shelf.test_pages.0 = json(
        r#"{"sites": {"example.org": "Example"},
        "pages": [{"url": "https://Example.ORG/x", "title": "t", "labs": []}]}"#,
    );
    assert!(lab_pages::index(&shelf).is_ok());
}

#[test]
fn a_listed_lab_keeps_its_listed_name_and_is_for_adults_only_where_said() {
    let case = recorded::cases("texts").unwrap().into_iter();
    let case = case
        .into_iter()
        .find(|case| case.id.starts_with("server/made/child"))
        .unwrap();
    let (rows, mut world) = held(&case).unwrap().unwrap();
    world.shelf.presets = Presets(json(
        r#"{"_about": "a", "_review": "r", "systems": [],
        "labs": {"2093-3": {"name": "Other words", "adult": "yes"}},
        "conditions": [{"id": "x", "name": "X", "system": "s", "synonyms": [], "sources": [],
        "reviewed": false, "labs": ["2093-3"], "home": []}]}"#,
    ));
    let ctx = world.ctx();
    let (owner, settings) = owner_of(&rows, &ctx);
    let viewer = Viewer {
        user: owner,
        settings: &settings,
        zone: ctx.zone,
    };
    let offer = canon::dumps(&presets::offer(None, &viewer, &ctx).unwrap());
    let listed = world.shelf.labs.canonical("", "2093-3").unwrap();
    assert!(offer.contains(listed), "{offer}");
    assert!(!offer.contains("Other words"), "{offer}");
    assert!(
        offer.contains("\"adultOnly\": []") || offer.contains("\"adultOnly\":[]"),
        "{offer}"
    );
}

#[test]
fn every_bundled_file_reads() {
    let shelf = recorded::shelf().unwrap();
    let bytes = fs::read(recorded::repository().join("explanations.json")).unwrap();
    let read = explain::read(&bytes).unwrap();
    assert!(read.0 == shelf.explanations.0);
    let count = |index: &Value, key: &str| match index {
        Value::Object(index) => match index.get(key) {
            Some(Value::Array(items)) => items.len(),
            Some(Value::Object(map)) => map.len(),
            _ => 0,
        },
        _ => 0,
    };
    let explanations = explain::index(&shelf).unwrap();
    for key in [
        "labs",
        "codes",
        "names",
        "panels",
        "panelNames",
        "units",
        "terms",
        "places",
    ] {
        assert!(count(&explanations, key) > 0, "{key}");
    }
    let pages = lab_pages::index(&shelf).unwrap();
    for key in ["pages", "codes", "names"] {
        assert!(count(&pages, key) > 0, "{key}");
    }
    let none = presets::suggestions(&shelf.presets, None).unwrap();
    assert!(none.is_empty());
}

#[test]
fn a_file_that_is_none_is_refused() {
    let unreadable = LogicError::Unreadable(Table("explanations.json"));
    let big = format!("{{\"labs\": []}}{}", " ".repeat(explain::MAX_BYTES));
    for bytes in [&b"[]"[..], b"{", b"{}", b"\xff", big.as_bytes()] {
        assert_eq!(explain::read(bytes).map(|_| ()), Err(unreadable));
    }
    assert!(explain::read(b"{\"labs\": []}").is_ok());
    let mut shelf = recorded::shelf().unwrap();
    shelf.presets = Presets(json("[]"));
    shelf.test_pages.0 = json("{}");
    shelf.explanations.0 = json("{}");
    assert!(explain::index(&shelf).is_err());
    assert!(lab_pages::index(&shelf).is_err());
    assert!(presets::suggestions(&shelf.presets, Some(&json("[]"))).is_err());
}

/// The index with its names in order, as the recorder writes them: they come in a set's order
fn by_name(index: Value) -> Value {
    let Value::Object(mut index) = index else {
        return Value::Null;
    };
    if let Some(Value::Object(names)) = index.get("names") {
        let mut sorted: Vec<(String, Value)> = names
            .iter()
            .map(|(k, v)| (k.as_str().to_owned(), v.clone()))
            .collect();
        sorted.sort_by(|a, b| a.0.cmp(&b.0));
        let sorted: Map = sorted.into_iter().collect();
        index.insert("names", Value::Object(sorted));
    }
    Value::Object(index)
}

/// Each entry's first name, which the glossary titles it by
fn first_names(index: &Value) -> Value {
    let Value::Object(index) = index else {
        return Value::Null;
    };
    let (Some(Value::Object(names)), Some(Value::Array(labs))) =
        (index.get("names"), index.get("labs"))
    else {
        return Value::Null;
    };
    let first = |n: usize| {
        let n = Value::Int(Int::Small(i64::try_from(n).unwrap_or(-1)));
        let found = names.iter().find(|(_, v)| **v == n);
        found.map_or(Value::Null, |(name, _)| text(name.as_str()))
    };
    Value::Array((0..labs.len()).map(first).collect())
}

/// The profile's owner and their settings
fn owner_of(rows: &Rows, ctx: &Ctx<'_>) -> (i64, Settings) {
    let profile = rows.profiles.first().map(|p| p.id);
    let owner = rows
        .memberships
        .iter()
        .filter(|m| &*m.role == "owner")
        .map(|m| m.user_id)
        .min()
        .unwrap_or(1);
    let settings = Settings::resolve(rows, profile, Some(owner), ctx.edition);
    (owner, settings)
}

/// What the recorder records of a case's texts; null where it has no records
fn texts(case: &Case, mut rows: Rows, world: &World) -> Result<Value, LogicError> {
    let ctx = world.ctx();
    let assembled: Option<Assembled> = put_together(&mut rows, &ctx, Mode::Shown)?;
    let Some(assembled) = assembled else {
        return Ok(Value::Null);
    };
    let (owner, settings) = owner_of(&rows, &ctx);
    let own = Zone::named(settings.text("dates.timeZone"));
    let viewer = Viewer {
        user: owner,
        settings: &settings,
        zone: own.as_ref().unwrap_or(ctx.zone),
    };
    let mut offer = presets::offer(Some(&assembled), &viewer, &ctx)?;
    let readers = case.id == "server/made/readers";
    if !(readers || case.id.starts_with("server/made/child")) {
        let hash = Sha256::digest(canon::dumps(&offer).as_bytes());
        let hash: String = hash.iter().map(|b| format!("{b:02x}")).collect();
        offer = object(vec![("sha256", text(&hash))]);
    }
    let problems = assembled.records().rest.get("problems");
    let suggested = presets::suggestions(&ctx.shelf.presets, problems)?;
    let (mut explanations, mut pages, mut first) = (Value::Null, Value::Null, Value::Null);
    if readers {
        let index = explain::index(ctx.shelf)?;
        first = first_names(&index);
        explanations = by_name(index);
        pages = by_name(lab_pages::index(ctx.shelf)?);
    }
    Ok(object(vec![
        ("explanations", explanations),
        ("pages", pages),
        ("first names", first),
        ("offer", offer),
        ("suggestions", Value::Array(suggested)),
    ]))
}

#[test]
fn texts_as_recorded() {
    let mut compared = 0;
    let mut wrong = Vec::new();
    for case in recorded::cases("texts").unwrap() {
        let Some((rows, world)) = held(&case).unwrap() else {
            continue;
        };
        let got = texts(&case, rows, &world).unwrap();
        if let Err(found) = recorded::same("texts", &case, &got) {
            wrong.push(found);
        }
        compared += usize::from(got != Value::Null);
    }
    assert!(wrong.is_empty(), "{wrong:#?}");
    assert!(compared >= 20, "{compared}");
}

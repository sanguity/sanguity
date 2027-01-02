//! A profile's rows put together, as imported and as read, and the page's data, against what 0.4.2 answers

#[path = "common/assembly.rs"]
mod assembly;
mod common;

use std::collections::{BTreeMap, BTreeSet};

use assembly::{event, held, import, json, person, put_together};
use common::canon::dumps;
use common::recorded::{Case, World, cases, files, parsed, same};
use pycompat::json::{Int, Object, Value};
use records::assemble::{Assembled, Mode, Part};
use records::costs::tax;
use records::docs::list;
use records::own::family;
use records::page::journal_only;
use records::snapshot::rows::{COLUMNS, EditRow};
use records::snapshot::rows::{
    ClaimAppealRow, CostBillRow, CostPlanRow, FamilyEntryRow, FollowupRow, JournalPhotoRow,
    JournalRow, JournalSpotRow, LabmapChangeRow, MedEntryRow, RecordsRequestRow, ResultBody,
    ResultRow, Rows, SeriesBody, SeriesRow,
};
use records::{Edition, LogicError};

fn field<'a>(value: &'a Value, key: &str) -> &'a Value {
    match value {
        Value::Object(map) => map.get(key).unwrap_or(&Value::Null),
        _ => &Value::Null,
    }
}

fn items(value: &Value) -> &[Value] {
    match value {
        Value::Array(items) => items,
        _ => &[],
    }
}

fn int(n: i64) -> Value {
    Value::Int(Int::Small(n))
}

fn object(text: &str) -> Object {
    match json(text) {
        Value::Object(map) => map,
        _ => Object::new(),
    }
}

fn read(bytes: &[u8]) -> Result<Value, String> {
    let text = std::str::from_utf8(bytes).map_err(|e| e.to_string())?;
    parsed(text)
}

fn whole(assembled: &Option<Assembled>) -> Result<Value, String> {
    match assembled {
        Some(assembled) => read(&assembled.whole()),
        None => Ok(Value::Null),
    }
}

/// Every case with the layer whose rows are recorded in full, held to it; how many had records
fn each_case(layer: &str, mode: Mode) -> Result<usize, String> {
    let (mut compared, mut wrong) = (0, Vec::new());
    for case in cases(layer).map_err(|e| e.to_string())? {
        if case.value(layer)? == Value::Null {
            continue;
        }
        let Some((mut rows, world)) = held(&case)? else {
            continue;
        };
        let got =
            put_together(&mut rows, &world.ctx(), mode).map_err(|e| format!("{}: {e}", case.id))?;
        if let Err(said) = same(layer, &case, &whole(&got)?) {
            wrong.push(said);
        }
        compared += usize::from(got.is_some());
    }
    assert!(wrong.is_empty(), "{}", wrong.join("\n"));
    Ok(compared)
}

#[test]
fn as_imported_as_recorded() -> Result<(), String> {
    let compared = each_case("raw", Mode::AsImported)?;
    assert!(compared > 50, "{compared} cases");
    Ok(())
}

#[test]
fn assembled_as_recorded() -> Result<(), String> {
    let compared = each_case("assembled", Mode::Shown)?;
    assert!(compared > 50, "{compared} cases");
    Ok(())
}

/// The page's answer for one record, as the recording asked for it: the first whose details the page doesn't come
/// with, else the first with details
fn one_record(assembled: &Assembled, page: &Value) -> Result<Value, String> {
    let mut ids: Vec<i64> = assembled.records().events.iter().map(|e| e.id).collect();
    ids.sort_unstable();
    let have: Vec<(i64, String)> = ids
        .iter()
        .take(500)
        .filter_map(|&id| Some((id, assembled.details(id)?)))
        .collect();
    let shown = field(page, "details");
    let one = have
        .iter()
        .find(|(id, _)| field(shown, &id.to_string()) == &Value::Null)
        .or_else(|| have.first());
    let mut details = Object::new();
    if let Some((id, text)) = one {
        details.insert(id.to_string(), parsed(text)?);
    }
    let mut out = Object::new();
    out.insert("details", Value::Object(details));
    Ok(Value::Object(out))
}

/// The documents list made from what assembly leaves, in the order the recording holds those of one day
fn documents(
    case: &Case,
    assembled: &Assembled,
    rows: &Rows,
    theirs: &Value,
) -> Result<Vec<Value>, String> {
    let records = assembled.records();
    let listed = list::listed(records);
    let folder = files(case)?;
    let bills = list::bills(records);
    let why = list::why_not(rows, &listed, &bills, assembled.typed_alone(), &folder);
    let size = |path: &str| folder.held.get(path).map(|b| b.len() as u64);
    let off = items(field(theirs, "docs"))
        .iter()
        .any(|d| field(d, "text") == &Value::Str("off".to_owned()));
    let what = list::Listing {
        records,
        listed: &listed,
        links: &assembled.filed().links,
        why: &why,
        reads: list::Reads {
            edition: case.edition(),
            available: !off,
        },
        size: &size,
    };
    let mut ours = list::listing(rows, &what);
    let day = |d: &Object| match d.get("doc") {
        Some(Value::Str(doc)) => listed
            .get(doc.as_str())
            .and_then(|x| x.t.clone())
            .unwrap_or_default(),
        _ => Box::default(),
    };
    ours.sort_by_key(
        |d| match d.get("events").map(items).and_then(<[Value]>::first) {
            Some(Value::Int(n)) => n.to_f64().map(|x| x as i64),
            _ => None,
        },
    );
    ours.sort_by_key(|d| std::cmp::Reverse(day(d)));
    Ok(ours.into_iter().map(Value::Object).collect())
}

#[test]
fn page_as_recorded() -> Result<(), String> {
    let (mut compared, mut journals, mut listed) = (0, 0, 0);
    for case in cases("page").map_err(|e| e.to_string())? {
        let theirs = case.value("page")?;
        if theirs == Value::Null {
            continue;
        }
        let Some((mut rows, world)) = held(&case)? else {
            continue;
        };
        let got = put_together(&mut rows, &world.ctx(), Mode::Shown)
            .map_err(|e| format!("{}: {e}", case.id))?;
        let mut ours = Object::new();
        let (page, details) = match &got {
            Some(assembled) => {
                let page = read(assembled.page())?;
                let details = one_record(assembled, &page)?;
                (page, details)
            }
            None => (Value::Null, Value::Null),
        };
        ours.insert("page", page);
        ours.insert("details", details);
        // the list of documents is held here too: what assembly leaves for it is used
        let docs = field(&theirs, "documents");
        ours.insert("documents", docs.clone());
        if let Some(assembled) = &got {
            let made = documents(&case, assembled, &rows, docs)?;
            assert_eq!(
                dumps(&Value::Array(made)),
                dumps(field(docs, "docs")),
                "{}: documents",
                case.id
            );
            listed += items(field(docs, "docs")).len();
        }
        let watch = !rows.profiles.iter().all(|p| p.watch_file.is_none())
            || files(&case)?.held.keys().any(|p| p.contains("/watch/"));
        let journal =
            journal_only(&rows, &world.ctx(), watch).map_err(|e| format!("{}: {e}", case.id))?;
        let journal = match journal.filter(|_| got.is_some() || !rows.journal.is_empty()) {
            Some(bytes) => read(&bytes)?,
            None => Value::Null,
        };
        journals += usize::from(journal != Value::Null);
        ours.insert("journal", journal);
        same("page", &case, &Value::Object(ours))?;
        compared += 1;
    }
    assert!(
        compared > 50 && journals > 0 && listed > 10,
        "{compared} cases, {journals} journals, {listed} documents"
    );
    Ok(())
}

// ---------------------------------------------------------------- rows made here

fn made(rows: &mut Rows, mode: Mode) -> Result<Option<Assembled>, String> {
    let (_, world) = person()?;
    put_together(rows, &world.ctx(), mode).map_err(|e| e.to_string())
}

fn some(rows: &mut Rows, mode: Mode) -> Result<Assembled, String> {
    made(rows, mode)?.ok_or_else(|| "no records".to_owned())
}

fn times(assembled: &Assembled) -> Vec<Option<&str>> {
    assembled
        .records()
        .events
        .iter()
        .map(|e| e.t.as_deref())
        .collect()
}

#[test]
fn only_with_two_imports_is_anything_sorted() -> Result<(), String> {
    let visit = |t: &str| format!(r#"{{"k":"visit","t":"{t}","title":"Made Up {t}"}}"#);
    let cost = |d: &str| format!(r#"{{"id":1,"d":"{d}","billed":1}}"#);
    let costs = |a: &Assembled| {
        a.records()
            .costs
            .iter()
            .map(|c| dumps(field(c, "d")))
            .collect::<Vec<_>>()
    };
    for imports in [1, 2] {
        let mut rows = Rows::default();
        for id in 1..=imports {
            import(&mut rows, id, json("{}"));
        }
        for (id, day) in [(1, "2026-05-01"), (2, "2026-01-01")] {
            let import = id.min(imports);
            event(&mut rows, id, import, &visit(day), None, Some(&cost(day)));
        }
        let got = some(&mut rows, Mode::Shown)?;
        let mut expected = vec![Some("2026-05-01"), Some("2026-01-01")];
        let mut days = vec!["\"2026-05-01\"\n", "\"2026-01-01\"\n"];
        if imports == 2 {
            expected.reverse();
            days.reverse();
        }
        assert_eq!(times(&got), expected);
        assert_eq!(costs(&got), days);
    }
    Ok(())
}

macro_rules! written {
    ($row:ident, $body:expr) => {
        $row {
            id: 1,
            profile_id: 1,
            body: $body,
            created_by: Some(1),
            created_name: "sam".into(),
            created: 1_794_744_000,
            changed_by: None,
            changed_name: None,
            changed: None,
        }
    };
}

#[test]
fn own_entries_alone_are_records() -> Result<(), String> {
    type Put = fn(&mut Rows);
    let kinds: [(&str, Put); 7] = [
        ("medications", |rows| {
            let body = json(r#"{"own":true,"key":"made up","name":"Made Up","status":"Active"}"#);
            rows.med_entries.push(written!(MedEntryRow, body));
        }),
        ("oop", |rows| {
            let body = json(r#"{"service":"2026-03-02","provider":"Made Up","amount":9}"#);
            rows.cost_bills.push(written!(CostBillRow, body));
        }),
        ("familyHistory", |rows| {
            let body = json(r#"{"own":true,"relation":"aunt"}"#);
            rows.family_entries.push(written!(FamilyEntryRow, body));
        }),
        ("followups", |rows| {
            let body = json(r#"{"text":"Made up","done":false}"#);
            rows.followups.push(written!(FollowupRow, body));
        }),
        ("requests", |rows| {
            let body =
                json(r#"{"to":"Made Up","sent":"2026-01-01","status":"sent","rule":"hipaa"}"#);
            let r = written!(FollowupRow, body);
            rows.records_requests.push(RecordsRequestRow {
                id: r.id,
                profile_id: r.profile_id,
                body: r.body,
                import_id: None,
                created_by: r.created_by,
                created_name: r.created_name,
                created: r.created,
                changed_by: None,
                changed_name: None,
                changed: None,
            });
        }),
        ("oop", |rows| {
            let body = json(r#"{"start":"2026-01-01","deductible":100,"oop":200}"#);
            rows.cost_plans.push(written!(CostPlanRow, body));
        }),
        ("appeals", |rows| {
            let body =
                json(r#"{"of":"claim","claim":"made up","rule":"aca","level":1,"status":"sent"}"#);
            rows.claim_appeals.push(written!(ClaimAppealRow, body));
        }),
    ];
    for (part, put) in kinds {
        let mut rows = Rows::default();
        put(&mut rows);
        let got = some(&mut rows, Mode::Shown).map_err(|e| format!("{part}: {e}"))?;
        let page = read(got.page())?;
        assert!(field(&page, part) != &Value::Null, "{part}");
        assert!(got.records().events.is_empty(), "{part}");
        let mut rows = Rows::default();
        put(&mut rows);
        assert!(made(&mut rows, Mode::AsImported)?.is_none(), "{part}");
    }
    // what makes no records on its own
    let mut rows = Rows::default();
    let body = json(r#"{"kind":"note","text":"Made up","t":"2026-01-01"}"#);
    rows.journal.push(written!(JournalRow, body));
    let change = json(r#"{"own":false,"key":"made up"}"#);
    rows.med_entries.push(written!(MedEntryRow, change));
    assert!(made(&mut rows.clone(), Mode::Shown)?.is_none());
    let (_, world) = person()?;
    let journal = journal_only(&rows, &world.ctx(), false).map_err(|e| e.to_string())?;
    let journal = read(&journal.ok_or("no journal")?)?;
    assert_eq!(items(field(&journal, "journal")).len(), 1);
    assert_eq!(field(&journal, "labNames"), &json("{}"));
    let none = journal_only(&Rows::default(), &world.ctx(), false).map_err(|e| e.to_string())?;
    assert!(none.is_none());
    let watch = journal_only(&Rows::default(), &world.ctx(), true).map_err(|e| e.to_string())?;
    let watch = read(&watch.ok_or("no watch page")?)?;
    assert_eq!(field(&watch, "journal"), &json("[]"));
    Ok(())
}

#[test]
fn what_cannot_be_read_is_counted() -> Result<(), String> {
    let mut rows = Rows::default();
    import(&mut rows, 1, json(r#"{"problems":5}"#));
    let body = r#"{"k":"visit","t":5,"title":"Made Up"}"#;
    event(&mut rows, 1, 1, body, None, None);
    let got = some(&mut rows, Mode::Shown)?;
    assert_eq!(got.left(), 2);
    assert_eq!(got.records().events.len(), 1);
    let mut rows = Rows::default();
    import(&mut rows, 1, json("{}"));
    event(&mut rows, 1, 1, r#"{"k":"visit"}"#, None, None);
    assert_eq!(some(&mut rows, Mode::Shown)?.left(), 0);
    Ok(())
}

#[test]
fn an_import_is_named_by_where_it_came_from() -> Result<(), String> {
    let names = [
        (
            "upload",
            "fhir",
            "FHIR records (Apple Health, Blue Button, patient portals)",
            "Health records file",
        ),
        ("upload", "payments-qif", "QIF", "Bank or card statement"),
        ("manual", "manual", "Typed in", "Typed in"),
        ("build", "sanguity-data", "Setup build", "Setup build"),
        (
            "upload",
            "sanguity-data",
            "Sanguity data file",
            "Sanguity data file",
        ),
        ("manual", "documents", "Added on Documents", "Scanned page"),
        ("upload", "made-up", "made-up", "made-up"),
    ];
    for (origin, format, server, phone) in names {
        for (edition, label) in [(Edition::Server, server), (Edition::Phone, phone)] {
            let mut rows = Rows::default();
            import(&mut rows, 1, json("{}"));
            for row in &mut rows.imports {
                row.origin = origin.into();
                row.format = format.into();
                row.name = (format == "fhir").then(|| "Mine".into());
            }
            let (_, world) = person()?;
            let mut ctx = world.ctx();
            ctx.edition = edition;
            let got = put_together(&mut rows, &ctx, Mode::Shown)
                .map_err(|e| e.to_string())?
                .ok_or("no records")?;
            let imports = got
                .records()
                .rest
                .get("imports")
                .cloned()
                .unwrap_or(Value::Null);
            let source = field(&imports, "1");
            assert_eq!(
                field(source, "label"),
                &Value::Str(label.to_owned()),
                "{origin} {format}"
            );
            assert_eq!(field(source, "name") != &Value::Null, format == "fhir");
        }
    }
    // every importer is named as it names itself
    for importer in records::import::IMPORTERS {
        let mut rows = Rows::default();
        import(&mut rows, 1, json("{}"));
        for row in &mut rows.imports {
            row.format = importer.name.into();
        }
        let got = some(&mut rows, Mode::Shown)?;
        let imports = got
            .records()
            .rest
            .get("imports")
            .cloned()
            .unwrap_or(Value::Null);
        assert_eq!(
            field(field(&imports, "1"), "label"),
            &Value::Str(importer.label.to_owned())
        );
    }
    Ok(())
}

// ---------------------------------------------------------------- a part there is too much of

/// An import of one visit, and what else `more` puts beside it
fn beside(
    meta: Value,
    more: impl Fn(&mut Rows),
    mode: Mode,
) -> Result<Result<Assembled, LogicError>, String> {
    let mut rows = Rows::default();
    import(&mut rows, 1, meta);
    event(
        &mut rows,
        1,
        1,
        r#"{"k":"visit","t":"2026-01-01"}"#,
        None,
        None,
    );
    more(&mut rows);
    let (_, world) = person()?;
    Ok(put_together(&mut rows, &world.ctx(), mode).and_then(|got| got.ok_or(LogicError::Taken)))
}

fn stands_without(got: &Assembled, part: Part, said: &str, gone: &[&str]) -> Result<(), String> {
    assert_eq!(got.left_out(), [part]);
    assert_eq!(got.records().events.len(), 1);
    for bytes in [got.page().to_vec(), got.whole()] {
        let page = read(&bytes)?;
        assert_eq!(field(&page, "tooMuch"), &json(&format!(r#"["{said}"]"#)));
        for key in gone {
            assert_eq!(field(&page, key), &Value::Null, "{key}");
        }
    }
    Ok(())
}

#[test]
fn a_family_history_too_large_to_make_leaves_the_rest() -> Result<(), String> {
    // one relative by many sources, whose key is a mebibyte long and is copied to each
    let entry = |i: i64| {
        let key = if i == 0 {
            "k".repeat(1 << 20)
        } else {
            format!("k{i}")
        };
        let mut x = object(r#"{"relation":"aunt"}"#);
        x.insert("key", Value::Str(key));
        x.insert("src", Value::Str(format!("source {i}")));
        Value::Object(x)
    };
    let mut meta = Object::new();
    meta.insert("familyHistory", Value::Array((0..17).map(entry).collect()));
    let meta = Value::Object(meta);
    let got = beside(meta.clone(), |_| {}, Mode::Shown)?.map_err(|e| e.to_string())?;
    stands_without(
        &got,
        Part::FamilyHistory,
        "familyHistory",
        &["familyHistory", "hiddenFamily"],
    )?;
    // as imported nothing is left out: it is all there
    let raw = beside(meta, |_| {}, Mode::AsImported)?.map_err(|e| e.to_string())?;
    assert!(raw.left_out().is_empty());
    assert!(raw.records().rest.get("familyHistory").is_some());
    Ok(())
}

/// Entries that each show one photo, whose spot's name is a mebibyte long
fn many_photos(rows: &mut Rows) {
    for id in 0..17 {
        let mut row = written!(JournalRow, json(r#"{"kind":"note","photos":[{"id":1}]}"#));
        row.id = id;
        rows.journal.push(row);
    }
    rows.journal_photos.push(JournalPhotoRow {
        id: 1,
        profile_id: 1,
        entry_id: Some(0),
        file: "made-up.img".into(),
        r#type: "png".into(),
        bytes: 60,
        created: 0,
        created_by: None,
        spot_id: Some(1),
    });
    rows.journal_spots.push(JournalSpotRow {
        id: 1,
        profile_id: 1,
        name: "a".repeat(1 << 20).into(),
        created: 0,
        created_by: None,
    });
}

#[test]
fn a_journal_too_large_to_make_leaves_the_rest() -> Result<(), String> {
    let got = beside(json("{}"), many_photos, Mode::Shown)?.map_err(|e| e.to_string())?;
    stands_without(&got, Part::Journal, "journal", &["journal"])?;
    // an export would be short of it without a word: it is refused
    let raw = beside(json("{}"), many_photos, Mode::AsImported)?;
    assert_eq!(raw.err(), Some(LogicError::TooMuch(records::Limit::Copies)));
    Ok(())
}

#[test]
fn only_an_export_keeps_what_an_import_says_couldn_t_be_made() -> Result<(), String> {
    let mut rows = Rows::default();
    import(&mut rows, 1, json(r#"{"tooMuch":["journal"]}"#));
    event(
        &mut rows,
        1,
        1,
        r#"{"k":"visit","t":"2026-01-01"}"#,
        None,
        None,
    );
    let shown = some(&mut rows.clone(), Mode::Shown)?;
    assert!(!shown.records().rest.contains_key("tooMuch"));
    let raw = some(&mut rows, Mode::AsImported)?;
    assert!(raw.records().rest.contains_key("tooMuch"));
    Ok(())
}

/// Thirty thousand claims, each from a provider of thirty-two words: more than their indexes may hold
fn many_claims(rows: &mut Rows, import: i64, from: i64) {
    for id in from..from + 30_000 {
        let words: Vec<String> = (0..32).map(|w| format!("w{}x{w:02}", id % 50)).collect();
        let cost = format!(
            r#"{{"id":{id},"d":"2026-03-02","prov":"{}","billed":90,"paid":0,"owe":40}}"#,
            words.join(" ")
        );
        event(
            rows,
            id,
            import,
            r#"{"k":"claim","t":"2026-03-02"}"#,
            None,
            Some(&cost),
        );
    }
}

#[test]
fn costs_too_large_to_make_leave_the_rest() -> Result<(), String> {
    // thirty thousand claims, each from a provider of thirty-two words: more than their indexes may hold
    let claims = |rows: &mut Rows| {
        for id in 2..30_000 {
            let words: Vec<String> = (0..32).map(|w| format!("w{}x{w:02}", id % 50)).collect();
            let cost = format!(
                r#"{{"id":{id},"d":"2026-03-02","prov":"{}","billed":90,"paid":0,"owe":40}}"#,
                words.join(" ")
            );
            event(
                rows,
                id,
                1,
                r#"{"k":"claim","t":"2026-03-02"}"#,
                None,
                Some(&cost),
            );
        }
        let bill = json(r#"{"service":"2026-03-02","provider":"Made Up","amount":9}"#);
        rows.cost_bills.push(written!(CostBillRow, bill));
        let dispute = json(r#"{"of":"bill","bill":1,"rule":"aca","level":1,"status":"sent"}"#);
        rows.claim_appeals.push(written!(ClaimAppealRow, dispute));
    };
    let meta =
        json(r#"{"outOfPocket":{"payments":[{"d":"2026-03-04","amount":40,"payee":"w1x00"}]}}"#);
    let mut rows = Rows::default();
    import(&mut rows, 1, meta);
    event(
        &mut rows,
        1,
        1,
        r#"{"k":"visit","t":"2026-01-01"}"#,
        None,
        None,
    );
    claims(&mut rows);
    let got = some(&mut rows, Mode::Shown)?;
    assert_eq!(got.left_out(), [Part::Costs]);
    let page = read(got.page())?;
    assert_eq!(field(&page, "tooMuch"), &json(r#"["costs"]"#));
    assert_eq!(field(&page, "oop"), &Value::Null);
    assert_eq!(items(field(&page, "events")).len(), 29_999);
    assert_eq!(items(field(&page, "costs")).len(), 29_998);
    // the bill is still there, though what is worked out of it isn't
    let appeals = items(field(&page, "appeals"));
    assert_eq!(appeals.len(), 1);
    let appeal = appeals.first().ok_or("no appeal")?;
    assert_eq!(field(appeal, "bill"), &int(1));
    assert_eq!(field(appeal, "billGone"), &Value::Null);
    let ids: BTreeSet<i64> = got.records().events.iter().map(|e| e.id).collect();
    assert_eq!(ids.len(), 29_999);
    Ok(())
}

/// Rows of these imports, events, results and series alone, every other table empty
fn rows_of(imports: &str, events: &str, results: &str, series: &str) -> Result<Rows, String> {
    let mut layer: Vec<String> = COLUMNS
        .iter()
        .filter(|(table, _)| !["imports", "events", "results", "series"].contains(table))
        .filter(|(table, _)| !["meta", "sqlite_sequence"].contains(table))
        .map(|(table, _)| format!(r#""{table}":[]"#))
        .collect();
    for (table, held) in [
        ("imports", imports),
        ("events", events),
        ("results", results),
        ("series", series),
    ] {
        layer.push(format!(r#""{table}":[{held}]"#));
    }
    Rows::read(json(&format!("{{{}}}", layer.join(",")))).map_err(|e| e.to_string())
}

fn import_row(id: i64, name: &str) -> String {
    format!(
        r#"{{"id":{id},"profile_id":1,"at":100,"origin":"upload","format":"fhir","meta":{{}},"synced":null,"connection_id":null,"note":null,"name":"{name}","created_by":1}}"#
    )
}

fn event_row(id: i64, body: &str, detail: &str) -> String {
    format!(
        r#"{{"id":{id},"profile_id":1,"import_id":1,"body":{body},"detail":{detail},"cost":null,"cost_seq":null,"key_hash":null}}"#
    )
}

/// A series with one result, and that result
fn series_rows(id: i64, import: i64, body: &str, day: &str, value: u32) -> (String, String) {
    (
        format!(
            r#"{{"id":{id},"profile_id":1,"import_id":{import},"body":{body},"key_hash":null}}"#
        ),
        format!(
            r#"{{"id":{id},"profile_id":1,"import_id":{import},"series_id":{id},"body":["{day}",{value},null,null,"","{value}",""]}}"#
        ),
    )
}

/// Each result row of the drawer is named with its series, but not one two series claim nor a watch's; a lab event
/// others were merged into, and each of two lab days' of one import and day, says the series of its rows
#[test]
fn a_result_row_is_named_with_its_series() -> Result<(), String> {
    let (_, world) = person()?;
    let item = |name: &str, unit: &str, value: u32| format!(r#"["{name}","{value}","{unit}"]"#);
    let events = [
        event_row(
            11,
            r#"{"k":"labitem","t":"2026-03-01T08:00:00","title":"a","key":"made:a"}"#,
            &format!(
                r#"{{"type":"lab","rows":[{},{}]}}"#,
                item("Glucose", "mg/dL", 90),
                item("Heart rate", "bpm", 60),
            ),
        ),
        event_row(
            12,
            r#"{"k":"labitem","t":"2026-03-01T10:00:00","title":"a again","key":"made:b"}"#,
            &format!(
                r#"{{"type":"lab","rows":[{}]}}"#,
                item("Sodium", "mmol/L", 140)
            ),
        ),
        event_row(
            20,
            r#"{"k":"lab","t":"2026-04-01T07:00:00","title":"day one"}"#,
            r#"{"type":"labday","ids":[21]}"#,
        ),
        event_row(
            21,
            r#"{"k":"labitem","t":"2026-04-01T08:00:00","title":"b"}"#,
            &format!(
                r#"{{"type":"lab","rows":[{}]}}"#,
                item("Chloride", "mmol/L", 101)
            ),
        ),
        event_row(
            22,
            r#"{"k":"lab","t":"2026-04-01T09:00:00","title":"day two"}"#,
            r#"{"type":"labday","ids":[23,21]}"#,
        ),
        event_row(
            23,
            r#"{"k":"labitem","t":"2026-04-01T09:00:00","title":"c"}"#,
            &format!(
                r#"{{"type":"lab","rows":[{}]}}"#,
                item("Calcium", "mg/dL", 9)
            ),
        ),
        // two lab days of the merged event's day
        event_row(
            30,
            r#"{"k":"lab","t":"2026-03-01T07:00:00","title":"day three"}"#,
            r#"{"type":"labday","ids":[11]}"#,
        ),
        event_row(
            31,
            r#"{"k":"lab","t":"2026-03-01T07:30:00","title":"day four"}"#,
            r#"{"type":"labday","ids":[33]}"#,
        ),
        event_row(
            33,
            r#"{"k":"labitem","t":"2026-03-01T07:30:00","title":"d"}"#,
            &format!(r#"{{"type":"lab","rows":[{}]}}"#, item("Urea", "mmol/L", 5)),
        ),
    ];
    let named = |name: &str, unit: &str| format!(r#"{{"name":"{name}","unit":"{unit}"}}"#);
    let (series, results): (Vec<String>, Vec<String>) = [
        series_rows(1, 1, &named("Glucose", "mg/dL"), "2026-03-01", 90),
        series_rows(2, 1, &named("Sugar", "mg/dL"), "2026-03-01", 90),
        series_rows(3, 1, &named("Sodium", "mmol/L"), "2026-03-01", 140),
        series_rows(
            4,
            1,
            r#"{"name":"Heart rate","unit":"bpm","watch":true}"#,
            "2026-03-01",
            60,
        ),
        series_rows(5, 1, &named("Chloride", "mmol/L"), "2026-04-01", 101),
        series_rows(6, 1, &named("Calcium", "mg/dL"), "2026-04-01", 9),
    ]
    .into_iter()
    .unzip();
    let imports = [import_row(1, ""), import_row(2, "Made Up")].join(",");
    let mut rows = rows_of(
        &imports,
        &events.join(","),
        &results.join(","),
        &series.join(","),
    )?;
    // merged by hand
    rows.edits.push(EditRow {
        id: 1,
        profile_id: 1,
        target: "".into(),
        target_key: "made:a".into(),
        action: "merge".into(),
        other: None,
        other_key: Some("made:b".into()),
        value: None,
        created_by: Some(1),
        at: 100,
    });
    let got = put_together(&mut rows, &world.ctx(), Mode::Shown).map_err(|e| e.to_string())?;
    let records = got.ok_or("no records")?;
    let records = records.records();
    let details = records.details.get("11").ok_or("no details")?;
    assert_eq!(
        dumps(field(details, "series")),
        dumps(&json(r#"[null,null,"Sodium"]"#))
    );
    let folded = |id: i64| {
        let event = records.events.iter().find(|e| e.id == id);
        event
            .and_then(|e| e.rest.get("folded"))
            .map_or_else(String::new, dumps)
    };
    assert_eq!(
        folded(11),
        dumps(&json(r#"[[1,"2026-03-01T10:00:00",["Sodium"]]]"#))
    );
    // once for each of the two lab days that list it
    assert_eq!(
        folded(21),
        dumps(&json(
            r#"[[1,"2026-04-01T08:00:00",["Chloride"]],[1,"2026-04-01T08:00:00",["Chloride"]]]"#
        ))
    );
    assert_eq!(
        folded(23),
        dumps(&json(r#"[[1,"2026-04-01T09:00:00",["Calcium"]]]"#))
    );
    // a name of no letters is no name, and an export keeps the format a series came in
    let imports = records.rest.get("imports").ok_or("no imports")?;
    assert_eq!(field(field(imports, "1"), "name"), &Value::Null);
    assert_eq!(
        dumps(field(field(imports, "2"), "name")),
        dumps(&json(r#""Made Up""#))
    );
    Ok(())
}

#[test]
fn only_what_is_shown_loses_what_is_worked_out_again() -> Result<(), String> {
    let (_, world) = person()?;
    let mut rows = Rows::default();
    import(&mut rows, 1, json(r#"{"medications":["brought"]}"#));
    event(
        &mut rows,
        1,
        1,
        r#"{"k":"claim","t":"2026-03-02T08:00:00"}"#,
        None,
        Some(r#"{"id":1,"billed":1}"#),
    );
    let raw = put_together(&mut rows.clone(), &world.ctx(), Mode::AsImported);
    let raw = raw.map_err(|e| e.to_string())?.ok_or("no records")?;
    // an import's own list under a name the records are given is not kept
    assert!(!raw.records().rest.contains_key("medications"));
    // a claim that says no day is on its record's
    let cost = raw.records().costs.first().ok_or("no cost")?;
    assert_eq!(dumps(field(cost, "d")), dumps(&json(r#""2026-03-02""#)));

    let imports = import_row(1, "");
    let (series, result) = series_rows(
        1,
        1,
        r#"{"name":"Glucose","src_fmt":"made"}"#,
        "2026-03-01",
        90,
    );
    let rows = rows_of(&imports, "", &result, &series)?;
    for (mode, kept) in [(Mode::AsImported, true), (Mode::Shown, false)] {
        let got = put_together(&mut rows.clone(), &world.ctx(), mode).map_err(|e| e.to_string())?;
        let got = got.ok_or("no records")?;
        let series = got.records().labs.first().ok_or("no series")?;
        assert_eq!(series.rest.contains_key("src_fmt"), kept, "{mode:?}");
    }
    Ok(())
}

#[test]
fn a_link_to_an_entry_the_records_don_t_list_is_gone() -> Result<(), String> {
    let (mut rows, world) = person()?;
    let link = rows.doc_links.first_mut().ok_or("no link")?;
    link.body = json(r#"{"doc":"made:6","rec":{"type":"followup","id":999}}"#);
    let got = put_together(&mut rows, &world.ctx(), Mode::Shown).map_err(|e| e.to_string())?;
    let got = got.ok_or("no records")?;
    let links = got.filed().links.values().flatten();
    let gone: Vec<bool> = links
        .filter(|link| &*link.kind == "followup")
        .map(|link| link.gone)
        .collect();
    assert_eq!(gone, [true]);
    Ok(())
}

/// A lab event listed by many lab days of its day says its series four times at most
#[test]
fn a_series_is_said_a_few_times_at_most() -> Result<(), String> {
    let (_, world) = person()?;
    let item = |id: i64, name: &str| {
        event_row(
            id,
            &format!(r#"{{"k":"labitem","t":"2026-04-01T08:00:00","title":"item {id}"}}"#),
            &format!(r#"{{"type":"lab","rows":[["{name}","9","mg/dL"]]}}"#),
        )
    };
    let mut events = vec![item(1, "Calcium")];
    for day in 1..=6 {
        let own = 100 + day;
        events.push(item(own, "Made Up"));
        events.push(event_row(
            10 + day,
            &format!(r#"{{"k":"lab","t":"2026-04-01T0{day}:00:00","title":"day {day}"}}"#),
            &format!(r#"{{"type":"labday","ids":[1,{own}]}}"#),
        ));
    }
    let (series, result) = series_rows(
        1,
        1,
        r#"{"name":"Calcium","unit":"mg/dL"}"#,
        "2026-04-01",
        9,
    );
    let mut rows = rows_of(&import_row(1, ""), &events.join(","), &result, &series)?;
    let got = put_together(&mut rows, &world.ctx(), Mode::Shown).map_err(|e| e.to_string())?;
    let got = got.ok_or("no records")?;
    let item = got.records().events.iter().find(|e| e.id == 1);
    let folded = item.and_then(|e| e.rest.get("folded")).ok_or("not said")?;
    let one = r#"[1,"2026-04-01T08:00:00",["Calcium"]]"#;
    assert_eq!(
        dumps(folded),
        dumps(&json(&format!("[{one},{one},{one},{one}]")))
    );
    Ok(())
}

/// Of many lab events of one import and time merged into one, the first four entries name its series
#[test]
fn merged_lab_events_name_their_series_a_few_times() -> Result<(), String> {
    const ITEMS: i64 = 20;
    let (_, world) = person()?;
    let (mut events, mut series, mut results) = (Vec::new(), Vec::new(), Vec::new());
    for id in 1..=ITEMS {
        events.push(event_row(
            id,
            &format!(
                r#"{{"k":"labitem","t":"2026-03-01T08:00:00","title":"{id}","key":"made:{id}"}}"#
            ),
            &format!(r#"{{"type":"lab","rows":[["T{id}","{id}","mg/dL"]]}}"#),
        ));
        let value = u32::try_from(id).map_err(|e| e.to_string())?;
        let body = format!(r#"{{"name":"T{id}","unit":"mg/dL"}}"#);
        let (one, result) = series_rows(id, 1, &body, "2026-03-01", value);
        series.push(one);
        results.push(result);
    }
    let mut rows = rows_of(
        &import_row(1, ""),
        &events.join(","),
        &results.join(","),
        &series.join(","),
    )?;
    for id in 2..=ITEMS {
        rows.edits.push(EditRow {
            id,
            profile_id: 1,
            target: "".into(),
            target_key: "made:1".into(),
            action: "merge".into(),
            other: None,
            other_key: Some(format!("made:{id}").into()),
            value: None,
            created_by: Some(1),
            at: 100 + id,
        });
    }
    let got = put_together(&mut rows, &world.ctx(), Mode::Shown).map_err(|e| e.to_string())?;
    let got = got.ok_or("no records")?;
    let one = got.records().events.first().ok_or("no event")?;
    let Some(Value::Array(folded)) = one.rest.get("folded") else {
        return Err("nothing merged".to_owned());
    };
    let named: Vec<usize> = folded
        .iter()
        .map(|entry| match entry {
            Value::Array(entry) => match entry.get(2) {
                Some(Value::Array(names)) => names.len(),
                _ => usize::MAX,
            },
            _ => usize::MAX,
        })
        .collect();
    let all = usize::try_from(ITEMS).map_err(|e| e.to_string())?;
    let mut expected = vec![0; all - 1];
    expected[..4].fill(all);
    assert_eq!(named, expected);
    Ok(())
}

/// The recorded person's rows with a link to the entry of this kind and number added for each
fn linked(kind: &str, ids: &[i64]) -> Result<(Rows, World), String> {
    let (mut rows, world) = person()?;
    let link = rows.doc_links.first().ok_or("no link")?.clone();
    rows.doc_links.clear();
    for &id in ids {
        let mut link = link.clone();
        link.rec_hash = format!("made {id}").into();
        link.body = json(&format!(
            r#"{{"doc":"made:6","rec":{{"type":"{kind}","id":{id}}}}}"#
        ));
        rows.doc_links.push(link);
    }
    Ok((rows, world))
}

/// Whether each link of this kind is gone, by the record's number
fn gone(got: &Assembled, kind: &str) -> BTreeMap<(String, bool), bool> {
    let links = got.filed().links.values().flatten();
    links
        .filter(|link| &*link.kind == kind)
        .map(|link| {
            let id = link.id.as_ref().map_or_else(String::new, dumps);
            ((id, link.import), link.gone)
        })
        .collect()
}

#[test]
fn a_journal_left_out_leaves_its_links_as_they_are() -> Result<(), String> {
    let (mut rows, world) = linked("journal", &[1, 999])?;
    rows.journal.clear();
    rows.journal_photos.clear();
    rows.journal_spots.clear();
    many_photos(&mut rows);
    let got = put_together(&mut rows, &world.ctx(), Mode::Shown).map_err(|e| e.to_string())?;
    let got = got.ok_or("no records")?;
    assert_eq!(got.left_out(), [Part::Journal]);
    let linked = |id: &str| (dumps(&json(id)), false);
    let expected = [(linked("1"), false), (linked("999"), true)];
    assert_eq!(gone(&got, "journal"), BTreeMap::from(expected));
    assert!(!got.records().rest.contains_key("journal"));
    Ok(())
}

/// What the records and the documents say of bills and receipts
#[derive(Debug, PartialEq)]
struct Billed {
    bills: BTreeSet<i64>,
    kinds: Vec<String>,
    why: BTreeMap<String, &'static str>,
    links: BTreeMap<(String, bool), bool>,
}

/// The recorded person with these changes, and with claims too many to make the costs of where `large`
fn billed(large: bool, change: fn(&mut Rows)) -> Result<(Billed, Assembled), String> {
    let (mut rows, world) = linked("bill", &[1])?;
    rows.claim_appeals.clear();
    change(&mut rows);
    if large {
        let import = rows.imports.first().ok_or("no import")?.id;
        many_claims(&mut rows, import, 1000);
    }
    let typed = rows.clone();
    let case = common::recorded::cases("rows").map_err(|e| e.to_string())?;
    let case = case.into_iter().find(|c| c.id == "server/made/person");
    let folder = files(&case.ok_or("no case")?)?;
    let got = put_together(&mut rows, &world.ctx(), Mode::Shown).map_err(|e| e.to_string())?;
    let got = got.ok_or("no records")?;
    assert_eq!(got.left_out().contains(&Part::Costs), large);
    let listed = list::listed(got.records());
    let bills = list::bills(got.records());
    let why = list::why_not(&typed, &listed, &bills, got.typed_alone(), &folder);
    let said = Billed {
        kinds: listed.values().map(|doc| doc.kind.to_owned()).collect(),
        why: why
            .into_iter()
            .map(|(doc, why)| (doc.to_owned(), why))
            .collect(),
        links: gone(&got, "bill"),
        bills,
    };
    Ok((said, got))
}

#[test]
fn costs_left_out_leave_what_is_said_of_bills_and_receipts() -> Result<(), String> {
    let bill: fn(&mut Rows) = |rows| {
        if let Some(Value::Object(body)) = rows.cost_bills.first_mut().map(|b| &mut b.body) {
            body.insert("file", Value::Str("made:6".to_owned()));
        }
    };
    let receipt: fn(&mut Rows) = |rows| {
        if let Some(Value::Object(meta)) = rows.imports.first_mut().map(|i| &mut i.meta) {
            let paid = r#"{"payments":[{"d":"2026-03-04","amount":40,"payee":"Made","receipt":"made:6"}]}"#;
            meta.insert("outOfPocket", json(paid));
        }
    };
    for change in [bill, receipt] {
        let (with, _) = billed(false, change)?;
        let (without, _) = billed(true, change)?;
        assert_eq!(with, without);
        assert_eq!(with.bills.len(), 1);
        assert!(with.why.values().any(|why| *why == "bill"), "{with:?}");
    }
    Ok(())
}

/// A reader of a part that was left out says it can't tell
#[test]
fn a_report_of_a_part_left_out_isn_t_made() -> Result<(), String> {
    let (_, got) = billed(true, |_| {})?;
    let (rows, _) = person()?;
    let folder = common::recorded::cases("rows").map_err(|e| e.to_string())?;
    let folder = folder.into_iter().find(|c| c.id == "server/made/person");
    let folder = files(&folder.ok_or("no case")?)?;
    let plan = tax::plan(got.records(), &rows, &folder, 2026, 1);
    assert_eq!(plan.err(), Some(LogicError::TooMuch(records::Limit::Costs)));
    let mut records = (**got.records()).clone();
    records.rest.insert("tooMuch", json(r#"["familyHistory"]"#));
    let family = family::assembled(&records, &rows, &|_| String::new());
    assert_eq!(
        family.err(),
        Some(LogicError::TooMuch(records::Limit::Copies))
    );
    Ok(())
}

#[test]
fn an_export_never_says_who_chose_an_appeal_s_words() -> Result<(), String> {
    let (mut rows, world) = person()?;
    let appeal = rows.claim_appeals.first_mut().ok_or("no appeal")?;
    if let Value::Object(body) = &mut appeal.body {
        body.insert("show_for", json("[1]"));
    }
    let got = put_together(&mut rows, &world.ctx(), Mode::AsImported);
    let got = got.map_err(|e| e.to_string())?.ok_or("no records")?;
    let whole = read(&got.whole())?;
    assert!(dumps(field(&whole, "appeals")).contains("denied"));
    assert!(!dumps(field(&whole, "appeals")).contains("show_for"));
    Ok(())
}

/// Details that are no object are none, an event with no time comes first of several imports', and a claim's place
/// said as true is the second
#[test]
fn what_is_odd_in_an_import_takes_its_place() -> Result<(), String> {
    let mut rows = Rows::default();
    let costs = r#"{"costs":[[true,{"d":"2026-01-01","prov":"second"}],[0,{"d":"2026-01-01","prov":"first"}]]}"#;
    import(&mut rows, 1, json(costs));
    import(&mut rows, 2, json("{}"));
    event(
        &mut rows,
        1,
        1,
        r#"{"k":"visit","t":"2026-01-01"}"#,
        Some(r#"[1]"#),
        None,
    );
    event(
        &mut rows,
        2,
        2,
        r#"{"k":"visit"}"#,
        Some(r#""words""#),
        None,
    );
    let got = some(&mut rows, Mode::Shown)?;
    assert_eq!(times(&got), [Some(""), Some("2026-01-01")]);
    assert!(got.records().details.is_empty());
    let from: Vec<String> = got
        .records()
        .costs
        .iter()
        .map(|c| dumps(field(c, "prov")))
        .collect();
    assert_eq!(
        from,
        ["first", "second"].map(|p| dumps(&json(&format!("\"{p}\""))))
    );
    Ok(())
}

#[test]
fn a_series_filed_under_an_empty_name_is_charted_with_the_others_of_none() {
    let (_, world) = person().unwrap();
    let mut rows = Rows {
        bodies: Some(Default::default()),
        ..Rows::default()
    };
    import(&mut rows, 1, json("{}"));
    for (id, name, unit) in [(1, "", "g/dL"), (2, "Madeium", "g/L")] {
        rows.series.push(SeriesRow {
            id,
            profile_id: 1,
            import_id: 1,
            key_hash: None,
        });
        rows.results.push(ResultRow {
            id,
            profile_id: 1,
            import_id: 1,
            series_id: id,
        });
        if let Some(bodies) = rows.bodies.as_mut() {
            let series = format!(r#"{{"name":"{name}","unit":"{unit}"}}"#);
            bodies.series.push(SeriesBody {
                body: json(&series),
            });
            let point = json(r#"["2026-01-04",13,null,null,"","13"]"#);
            bodies.results.push(ResultBody { body: point });
        }
    }
    rows.labmap_changes.push(LabmapChangeRow {
        id: 1,
        profile_id: 1,
        series: 1,
        value: json(r#"{"series":{"2":""}}"#),
        created_by: None,
        at: 0,
    });
    let put = put_together(&mut rows, &world.ctx(), Mode::Shown)
        .unwrap()
        .unwrap();
    let labs = &put.records().labs;
    let second = labs.get(1).unwrap().clone().write();
    assert_eq!(second.get("name"), Some(&Value::Str(String::new())));
    assert!(second.get("join").is_some(), "{:?}", second.get("join"));
}

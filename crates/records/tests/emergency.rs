//! The emergency card, against what 0.4.2 answered and drew of the recorded cases, and by its rules

#[path = "common/assembly.rs"]
mod assembly;
mod common;

use std::io::Read;
use std::time::{Duration, Instant};

use assembly::{event, import, json, person, put_together};
use common::canon::dumps;
use common::recorded::{World, cases, is_summarised, parsed, rows, world};
use flate2::read::ZlibDecoder;
use pycompat::date::Date;
use pycompat::json::Value;
use pycompat::zone::Zone;
use reading::*;
use records::LogicError;
use records::assemble::Mode;
use records::meds::list::{Med, Span};
use records::reports::emergency::{
    CUSTOM, Card, DateFormat, Form, Gone, Left, Offered, Paper, Part, Printed, Qr, SECTIONS,
    SavedError, Suggested, Suggestion, View, blood_line, check, current_medications, empty,
    filename, offered, pdf, saved, suggestions, version, view,
};
use records::snapshot::ctx::{Settings, Viewer};
use records::snapshot::records::Records;
use records::snapshot::rows::{Bodies, Rows, SeriesBody, SeriesRow, SettingRow};
use records::snapshot::unread::Unread;
use records::write::pdf::Changed;

/// Reading the recordings' values
mod reading {
    use pycompat::json::{Int, Value};

    pub fn list(v: &Value) -> &[Value] {
        match v {
            Value::Array(items) => items,
            _ => &[],
        }
    }

    pub fn text(v: &Value) -> String {
        match v {
            Value::Str(s) => s.clone(),
            _ => String::new(),
        }
    }

    pub fn field<'a>(v: &'a Value, name: &str) -> &'a Value {
        match v {
            Value::Object(map) => map.get(name).unwrap_or(&Value::Null),
            _ => &Value::Null,
        }
    }

    pub fn whole(v: &Value) -> usize {
        match v {
            Value::Int(Int::Small(n)) => usize::try_from(*n).unwrap_or(usize::MAX),
            _ => usize::MAX,
        }
    }

    pub fn truth(v: &Value) -> bool {
        matches!(v, Value::Bool(true))
    }
}

fn id(name: &str) -> &'static str {
    let built_in = SECTIONS.iter().map(|s| s.0);
    built_in.chain(CUSTOM).find(|i| *i == name).unwrap_or("?")
}

fn nouns(id: &str) -> [&'static str; 2] {
    let found = SECTIONS.iter().find(|s| s.0 == id);
    found.map_or(["line", "lines"], |s| s.4)
}

/// A view as a recording holds it
fn recorded_view(v: &Value) -> View {
    let left = |name: &str| -> Vec<Left> {
        let all = list(field(field(v, "qr"), name)).iter();
        all.map(|x| Left {
            id: id(&text(field(x, "id"))),
            heading: text(field(x, "heading")),
            left: whole(field(x, "left")),
            of: whole(field(x, "of")),
        })
        .collect()
    };
    let parts = list(field(v, "parts")).iter().map(|p| {
        let id = id(&text(field(p, "id")));
        Part {
            id,
            heading: text(field(p, "heading")),
            lines: list(field(p, "lines")).iter().map(text).collect(),
            print: truth(field(p, "print")),
            lock: truth(field(p, "lock")),
            nouns: nouns(id),
        }
    });
    let changed = list(field(v, "pdfChanged")).iter().map(|c| Changed {
        character: text(field(c, "char")).chars().next().unwrap_or(' '),
        prints: text(field(c, "prints")),
    });
    let lines = list(field(v, "pdfLines")).iter().map(|l| Printed {
        part: text(field(l, "part")),
        text: text(field(l, "text")),
        prints: text(field(l, "prints")),
    });
    let qr = field(v, "qr");
    View {
        name: text(field(v, "name")),
        profile: text(field(v, "profile")),
        saved: text(field(v, "saved")),
        updated: text(field(v, "updated")),
        parts: parts.collect(),
        qr: Qr {
            on: truth(field(qr, "on")),
            lock: truth(field(qr, "lock")),
            text: text(field(qr, "text")),
            left: left("left"),
            lock_text: text(field(qr, "lockText")),
            lock_left: left("lockLeft"),
            lines_left: left("left").iter().map(|x| x.left).sum(),
            lock_lines_left: left("lockLeft").iter().map(|x| x.left).sum(),
        },
        pdf_changed: changed.collect(),
        pdf_lines: lines.collect(),
    }
}

fn find(bytes: &[u8], what: &[u8]) -> Option<usize> {
    bytes.windows(what.len()).position(|w| w == what)
}

/// Each page's drawing, unpacked
fn drawings(mut file: &[u8]) -> Vec<String> {
    let mut out = Vec::new();
    while let Some(at) = find(file, b"/FlateDecode >>\nstream\n") {
        let Some(rest) = file.get(at + b"/FlateDecode >>\nstream\n".len()..) else {
            break;
        };
        let mut drawing = String::new();
        let read = ZlibDecoder::new(rest).read_to_string(&mut drawing);
        out.push(read.map_or_else(|e| e.to_string(), |_| drawing));
        file = rest;
    }
    out
}

/// The paper's size as the file says it
fn media_boxes(file: &[u8]) -> Vec<String> {
    let text = String::from_utf8_lossy(file);
    let boxes = text.split("/MediaBox [").skip(1);
    boxes
        .filter_map(|b| b.split(']').next().map(str::to_owned))
        .collect()
}

/// A text drawn: where, its size, and its words
struct Drawn {
    x: f64,
    size: f64,
    text: String,
}

fn drawn(file: &[u8]) -> Vec<Drawn> {
    let mut out = Vec::new();
    for page in drawings(file) {
        for line in page.lines() {
            let Some(rest) = line.strip_prefix("BT /") else {
                continue;
            };
            let words: Vec<&str> = rest.split(' ').collect();
            let number = |at: usize| words.get(at).and_then(|w| w.parse::<f64>().ok());
            let said = line
                .split_once(" Td (")
                .and_then(|(_, t)| t.strip_suffix(") Tj ET"));
            if let (Some(size), Some(x), Some(text)) = (number(1), number(7), said) {
                out.push(Drawn {
                    x,
                    size,
                    text: text.replace('\\', ""),
                });
            }
        }
    }
    out
}

fn code() -> Vec<Box<str>> {
    (0..21)
        .map(|row| {
            let module = |col| {
                if (row * 7 + col * 3) % 5 < 2 {
                    '1'
                } else {
                    '0'
                }
            };
            (0..21).map(module).collect::<String>().into()
        })
        .collect()
}

fn paper(name: &str) -> Paper {
    if name == "a4" {
        Paper::A4
    } else {
        Paper::Letter
    }
}

// ---------------------------------------------------------------- the recordings

#[test]
fn emergency_as_recorded() {
    let (mut views, mut files) = (0, 0);
    for case in cases("emergency").unwrap() {
        let then = case.value("emergency").unwrap();
        if then == Value::Null {
            continue;
        }
        assert!(!is_summarised(&then), "{}", case.id);
        let said = field(&then, "view");
        if let Some(rows) = rows(&case).unwrap() {
            let profile = rows.profiles.first().unwrap();
            let user = rows.users.first().map(|u| u.id);
            let edition = case.edition();
            let card = saved(&rows, profile.id).unwrap();
            let settings = Settings::resolve(&rows, Some(profile.id), user, edition);
            let dates = DateFormat::of(settings.text("dates.format"));
            let now = view(&card, &profile.name, dates);
            assert_eq!(dumps(&now.value()), dumps(said), "{}", case.id);
            assert_eq!(version(&card), text(field(&then, "version")), "{}", case.id);
            views += 1;
        }
        let held = recorded_view(said);
        assert_eq!(dumps(&held.value()), dumps(said), "{}", case.id);
        for file in list(field(&then, "pdfs")) {
            let (size, form) = (text(field(file, "paper")), text(field(file, "form")));
            let form = if form == "wallet" {
                Form::Wallet
            } else {
                Form::Page
            };
            // the recording draws the code on Letter alone
            let code = (size == "letter" && held.qr.on).then(code);
            let made = pdf(&held, paper(&size), form, code.as_deref()).unwrap();
            let pages = list(field(field(file, "pdf"), "pages"));
            let then_drawn: Vec<String> = pages
                .iter()
                .map(|p| text(list(field(p, "content")).first().unwrap_or(&Value::Null)))
                .collect();
            assert_eq!(drawings(&made), then_drawn, "{} {size} {form:?}", case.id);
            let then_boxes: Vec<String> = pages
                .iter()
                .map(|p| {
                    let size = list(field(p, "size")).iter().map(|n| match n {
                        Value::Int(n) => n.to_f64().unwrap_or(f64::NAN),
                        Value::Float(x) => *x,
                        _ => f64::NAN,
                    });
                    size.map(|n| n.to_string()).collect::<Vec<_>>().join(" ")
                })
                .collect();
            assert_eq!(media_boxes(&made), then_boxes, "{}", case.id);
            assert_eq!(filename(&held, "pdf", form), text(field(file, "filename")));
            let title = text(field(field(file, "pdf"), "title"));
            let title = format!("/Title ({})", title.replace('(', "\\(").replace(')', "\\)"));
            assert!(find(&made, title.as_bytes()).is_some(), "{}", case.id);
            assert!(find(&made, b"/Producer").is_none());
            files += 1;
        }
        if let Value::Str(image) = field(&then, "image") {
            assert_eq!(&filename(&held, "png", Form::Page), image);
        }
    }
    assert!(views >= 20 && files >= 9, "{views} views, {files} files");
}

// ---------------------------------------------------------------- the card as it is taken

fn card(json: &str) -> Result<Card, String> {
    check(&parsed(json)?).map_err(|e| e.sentence().to_owned())
}

/// What a card is refused with, "" where it is taken
fn refused(json: &str) -> String {
    card(json).err().unwrap_or_default()
}

#[test]
fn a_card_is_cleaned() {
    let got = card(
        "{\"name\": \" Robin\\u202e  \\u0007Example \", \"details\": {\"donor\": \"Yes\", \"other\": \"x\"},
          \"detailsFrom\": {\"donor\": \"0a1b\", \"dob\": \"0a1b\", \"weight\": \"XY\"},
          \"order\": [\"medications\", \"custom-2\", \"medications\", \"nothing\", 4, \"alerts\"],
          \"sections\": {\"custom-2\": {\"heading\": \"Pets\", \"lines\": [{\"text\": \"A cat\", \"from\": \"ab\"}]},
                        \"custom-3\": {\"lines\": [\"no heading\"]}, \"nothing\": {\"lines\": [\"x\"]},
                        \"blood\": {\"print\": 0, \"lock\": \"\", \"lines\": [\"O\", \"  \", {\"text\": \"A\", \"from\": \"zz\"}]},
                        \"medications\": {\"lock\": 1, \"lines\": null}},
          \"qr\": {\"on\": false, \"lock\": true}, \"seen\": [\"ab\", \"ab\", \"\", 5, \"cd\"], \"saved\": \"2026-13-45\"}",
    )
    .unwrap();
    assert_eq!(got.name, "Robin Example");
    assert_eq!(got.details, ["", "", "", "Yes", ""].map(str::to_owned));
    assert_eq!(
        got.details_from.get("donor").map(String::as_str),
        Some("0a1b")
    );
    assert_eq!(got.details_from.len(), 1);
    assert_eq!(
        got.order.get(..3),
        Some(["alerts", "medications", "custom-2"].as_slice())
    );
    assert_eq!(got.order.len(), SECTIONS.len() + 1);
    assert!(!got.sections.contains_key("custom-3"));
    let lines = |i: &str| {
        let section = got.sections.get(i).unwrap();
        let lines = section.lines.iter();
        lines
            .map(|l| (l.text.as_str(), l.from.as_str()))
            .collect::<Vec<_>>()
    };
    assert_eq!(lines("blood"), [("O", ""), ("A", "")]);
    // a section of one's own has no line from a suggestion
    assert_eq!(lines("custom-2"), [("A cat", "")]);
    let blood = got.sections.get("blood").unwrap();
    assert!(!blood.print && !blood.lock);
    assert!(got.sections.get("medications").unwrap().lock);
    assert!(!got.qr_on && !got.qr_lock);
    assert_eq!(got.seen, ["ab", "cd"]);
    // a day is taken by its shape
    assert_eq!(got.saved, "2026-13-45");
    assert_eq!(card("{\"saved\": \"today\"}").unwrap().saved, "");
    assert!(card("{}").unwrap() == empty());
    assert!(check(&got.value()).unwrap() == got);
    assert_ne!(version(&got), version(&empty()));
}

#[test]
fn each_refusal_s_words() {
    let long = "x".repeat(301);
    let many = vec!["\"a\""; 41].join(",");
    let cases = [
        ("[]".to_owned(), "The emergency card must be an object."),
        ("{\"name\": 1}".to_owned(), "The card's name must be text."),
        (
            format!("{{\"name\": \"{}\"}}", "x".repeat(121)),
            "The card's name is at most 120 characters.",
        ),
        (
            "{\"details\": {\"dob\": []}}".to_owned(),
            "The card's date of birth must be text.",
        ),
        (
            format!(
                "{{\"sections\": {{\"custom-1\": {{\"heading\": \"{}\"}}}}}}",
                "x".repeat(41)
            ),
            "The card's section heading is at most 40 characters.",
        ),
        (
            "{\"sections\": {\"blood\": {\"lines\": \"O\"}}}".to_owned(),
            "Blood type: its lines must be a list.",
        ),
        (
            format!(
                "{{\"sections\": {{\"custom-1\": {{\"heading\": \"Pets\", \"lines\": [{many}]}}}}}}"
            ),
            "Pets: at most 40 lines.",
        ),
        (
            format!("{{\"sections\": {{\"alerts\": {{\"lines\": [\"{long}\"]}}}}}}"),
            "The card's line under Critical alerts is at most 300 characters.",
        ),
        (
            "{\"sections\": {\"alerts\": {\"lines\": [{\"text\": 2}]}}}".to_owned(),
            "The card's line under Critical alerts must be text.",
        ),
    ];
    for (given, words) in cases {
        assert_eq!(refused(&given), words, "{words}");
    }
}

#[test]
fn a_qr_code_of_another_shape_is_refused() {
    let v = view(
        &card("{\"qr\": {\"on\": true}}").unwrap(),
        "Robin",
        DateFormat::Mdy,
    );
    let not = Err(LogicError::Refused(records::Refusal(
        "That isn't a QR code.",
    )));
    let short: Vec<Box<str>> = code().into_iter().take(20).collect();
    let mut ragged = code();
    ragged[3] = "0".repeat(20).into();
    let mut other = code();
    other[3] = "2".repeat(21).into();
    let odd: Vec<Box<str>> = vec!["0".repeat(23).into(); 23];
    for rows in [Vec::new(), short, ragged, other, odd] {
        assert_eq!(pdf(&v, Paper::Letter, Form::Page, Some(&rows)), not);
    }
    let largest: Vec<Box<str>> = vec!["1".repeat(177).into(); 177];
    assert!(pdf(&v, Paper::Letter, Form::Page, Some(&largest)).is_ok());
}

// ---------------------------------------------------------------- what fits

fn lines(n: usize, word: &str) -> String {
    let each: Vec<String> = (0..n).map(|k| format!("\"{word} {k}\"")).collect();
    format!("[{}]", each.join(","))
}

fn texts(made: &[u8]) -> Vec<String> {
    drawn(made).into_iter().map(|d| d.text).collect()
}

fn after<'a>(texts: &'a [String], heading: &str) -> &'a str {
    let at = texts.iter().position(|t| t == heading);
    at.and_then(|at| texts.get(at + 1))
        .map_or("", String::as_str)
}

fn wallet(card: &Card) -> Result<Vec<u8>, LogicError> {
    let v = view(card, "Robin", DateFormat::Mdy);
    pdf(&v, Paper::Letter, Form::Wallet, None)
}

#[test]
fn the_wallet_card_cuts_one_s_own_before_its_type_gets_smaller() {
    let made = |pets: bool| {
        let own = if pets {
            ", \"custom-1\": {\"heading\": \"Pets at home\", \"lines\": [\"Two cats, indoors only\", \"Neighbour with a key\"]}"
        } else {
            ""
        };
        let meds = lines(35, "Fictional medication");
        let card = card(&format!(
            "{{\"order\": [\"alerts\", \"allergies\", \"contacts\", \"medications\", \"custom-1\"], \"sections\": {{
               \"alerts\": {{\"lines\": [\"DNR\"]}}, \"allergies\": {{\"lines\": [\"Penicillin, hives\", \"Latex\"]}},
               \"contacts\": {{\"lines\": [\"Sam Example, spouse: 555 0100\"]}}, \"medications\": {{\"lines\": {meds}}}{own}}}}}"
        ))
        .unwrap();
        wallet(&card).unwrap()
    };
    let medications = |file: &[u8]| {
        let all = drawn(file).into_iter();
        let mine = all.filter(|d| d.text.starts_with("Fictional medication "));
        mine.map(|d| d.size).collect::<Vec<_>>()
    };
    assert_eq!(medications(&made(false)), vec![8.0; 35]);
    let with = made(true);
    assert_eq!(medications(&with), vec![8.0; 35]);
    assert_eq!(
        after(&texts(&with), "PETS AT HOME"),
        "and 2 more: see the full-page card"
    );
}

#[test]
fn the_wallet_card_says_what_it_has_no_room_for() {
    let full = card(&format!(
        "{{\"order\": [\"alerts\", \"custom-1\", \"custom-2\", \"medications\", \"conditions\"], \"sections\": {{
           \"alerts\": {{\"lines\": [\"DNR\"]}},
           \"custom-1\": {{\"heading\": \"Pets at home\", \"lines\": {}}},
           \"custom-2\": {{\"heading\": \"Religious wishes\", \"lines\": {}}},
           \"medications\": {{\"lines\": {}}}, \"conditions\": {{\"lines\": {}}}}}}}",
        lines(4, "Pet note"),
        lines(4, "Wish"),
        lines(40, "Fictional medication"),
        lines(30, "Fictional condition"),
    ))
    .unwrap();
    let made = wallet(&full).unwrap();
    let said = texts(&made);
    for heading in ["PETS AT HOME", "RELIGIOUS WISHES"] {
        assert_eq!(after(&said, heading), "and 4 more: see the full-page card");
    }
    let shown = |word: &str| said.iter().filter(|t| t.starts_with(word)).count();
    assert_eq!(
        (
            shown("Fictional medication "),
            shown("Fictional condition ")
        ),
        (28, 28)
    );
    assert!(
        said.iter()
            .any(|t| t == "and 12 more: see the full-page card")
    );
    let all = said.join(" ");
    assert!(all.contains("didn't fit the wallet card: the full-page card has everything."));
    assert!(all.contains("22 lines didn't fit"));
    let sizes = drawn(&made)
        .into_iter()
        .filter(|d| d.text.starts_with("Fictional "));
    assert!(sizes.into_iter().all(|d| d.size == 5.5));
}

#[test]
fn a_full_page_card_goes_on_to_the_next_page_with_every_line() {
    let sections = format!(
        "{{\"sections\": {{\"medications\": {{\"lines\": {}}}, \"conditions\": {{\"lines\": {}}}}}, \"name\": \"Robin\"}}",
        lines(40, "Medicine"),
        lines(40, "Condition"),
    );
    let v = view(&card(&sections).unwrap(), "R", DateFormat::Mdy);
    let made = pdf(&v, Paper::A4, Form::Page, None).unwrap();
    assert_eq!(drawings(&made).len(), 2);
    let said = texts(&made);
    assert!(
        said.iter()
            .any(|t| t == "EMERGENCY CARD (continued): Robin")
    );
    for k in 0..40 {
        assert!(
            said.contains(&format!("Medicine {k}")) && said.contains(&format!("Condition {k}"))
        );
    }
    // a heading is never the last row of a page
    let pages = drawings(&made);
    assert!(!pages[0].ends_with("(CONDITIONS) Tj ET"));
    assert!(drawn(&made).iter().all(|d| d.x < 595.28));
}

#[test]
fn the_dates_are_written_as_the_reader_writes_them() {
    let card = card("{\"saved\": \"2026-11-05\"}").unwrap();
    let said = |f: &str| view(&card, "R", DateFormat::of(f)).updated;
    assert_eq!(said(""), "Card last updated Nov 5, 2026");
    assert_eq!(said("mdy"), "Card last updated Nov 5, 2026");
    assert_eq!(said("dmy"), "Card last updated 5 Nov 2026");
    assert_eq!(said("ymd"), "Card last updated 2026-11-05");
    let v = view(
        &card,
        "Zoë: Łukasz & a very long name of a profile 0123456789",
        DateFormat::Mdy,
    );
    assert_eq!(
        filename(&v, "pdf", Form::Wallet),
        "emergency-card-Zo-ukasz-a-very-long-name-of-a-profile-0-wallet-2026-11-05.pdf"
    );
    let v = view(&empty(), "Ł", DateFormat::Mdy);
    assert_eq!(
        filename(&v, "png", Form::Page),
        "emergency-card-profile-unsaved.png"
    );
}

/// Every field at its longest and every list at its most, no two lines of a list alike
fn full_card(word: &str) -> Result<Card, String> {
    let filled = |n: usize, what: &str| what.chars().cycle().take(n).collect::<String>();
    let ids = SECTIONS.iter().map(|s| s.0).chain(CUSTOM);
    let sections: Vec<String> = ids
        .map(|i| {
            let lines = (0..40).map(|k| format!("\"{}\"", filled(300, &format!("{k:02} {}", word.repeat(300)))));
            let all = lines.collect::<Vec<_>>().join(",");
            let heading = filled(40, word);
            format!("\"{i}\": {{\"heading\": \"{heading}\", \"print\": true, \"lock\": true, \"lines\": [{all}]}}")
        })
        .collect();
    let name = filled(120, word);
    let details =
        ["dob", "language", "hospital", "donor", "weight"].map(|k| format!("\"{k}\": \"{name}\""));
    card(&format!(
        "{{\"name\": \"{name}\", \"details\": {{{}}}, \"qr\": {{\"on\": true, \"lock\": true}}, \"sections\": {{{}}}}}",
        details.join(","),
        sections.join(",")
    ))
}

/// How long the longest card may take. The 32-bit ARM tests run in an emulator, many times slower than a machine
const QUICK: Duration = Duration::from_secs(if cfg!(target_arch = "arm") { 15 } else { 1 });

#[test]
fn a_card_at_every_limit_is_quick() {
    // wide letters and many short words, in both forms; a sign that prints as eighteen characters, which fills 1,500
    // full pages, on the wallet card
    let cases: [(&str, &[Form]); 3] = [
        ("W", &[Form::Page, Form::Wallet]),
        ("ab ", &[Form::Page, Form::Wallet]),
        ("\u{fdfa}", &[Form::Wallet]),
    ];
    for (word, forms) in cases {
        let card = full_card(word).unwrap();
        let start = Instant::now();
        let v = view(&card, "Robin", DateFormat::Mdy);
        // saying how every such line prints is the view's longest work
        let seen = start.elapsed();
        assert!(forms.len() == 1 || seen < QUICK, "{word:?}: {seen:?}");
        for &form in forms {
            for size in [Paper::Letter, Paper::A4] {
                let start = Instant::now();
                let made = pdf(&v, size, form, Some(&code())).unwrap();
                let took = start.elapsed();
                assert!(made.starts_with(b"%PDF"));
                assert!(took < QUICK, "{word:?} {form:?}: {took:?}");
            }
        }
    }
}

// ---------------------------------------------------------------- what is offered

// a test program uses the helpers it needs; naming the others keeps them from being reported as unused
const _: fn() = || {
    let _ = assembly::held;
};

/// What the rows' profile is offered, read by its first account with `settings` of theirs besides
fn offered_to(
    rows: &mut Rows,
    world: &World,
    settings: &[(&str, Value)],
) -> Result<Suggested, LogicError> {
    let profile = rows.profiles.first().map(|p| p.id);
    let user = rows.users.first().map(|u| u.id);
    let mut mine = Settings::resolve(rows, profile, user, world.edition);
    for (key, value) in settings {
        mine = mine.clone().with(key, value.clone()).unwrap_or(mine);
    }
    let zone = Zone::named(mine.text("dates.timeZone")).unwrap_or_else(|| world.zone.clone());
    let records = put_together(rows, &world.ctx(), Mode::Shown)?;
    let viewer = Viewer {
        user: user.unwrap_or_default(),
        settings: &mine,
        zone: &zone,
    };
    suggestions(records.as_ref(), rows, &viewer, &world.ctx())
}

#[test]
fn suggestions_as_recorded() {
    let (mut held, mut medications) = (0, 0);
    for case in cases("emergency").unwrap() {
        let then = case.value("emergency").unwrap();
        let Some(mut rows) = rows(&case).unwrap() else {
            continue;
        };
        if rows.profiles.is_empty() {
            assert!(then == Value::Null, "{}", case.id);
            continue;
        }
        let world = world(&case).unwrap();
        let profile = rows.profiles.first().map(|p| p.id).unwrap();
        let card = saved(&rows, profile).unwrap();
        let got = offered_to(&mut rows, &world, &[]).unwrap();
        assert!(got.whole && got.left_out == 0, "{}", case.id);
        let offered = offered(&card, got);
        if then == Value::Null {
            assert!(
                offered.new.is_empty() && card.saved.is_empty(),
                "{}",
                case.id
            );
            continue;
        }
        let now = offered.value();
        for key in ["suggestions", "gone"] {
            let (now, then) = (field(&now, key), field(&then, key));
            assert_eq!(dumps(now), dumps(then), "{}", case.id);
        }
        medications += offered.new.iter().filter(|s| s.note.is_some()).count();
        held += 1;
    }
    assert!(
        held >= 20 && medications >= 1,
        "{held} cases, {medications}"
    );
}

/// What is offered of records whose import lists `meta`, for the made-up person
fn of_meta(meta: &str, settings: &[(&str, Value)]) -> Result<Suggested, String> {
    let (_, world) = person()?;
    let mut rows = Rows {
        bodies: Some(Bodies::default()),
        ..Rows::default()
    };
    import(&mut rows, 1, json(meta));
    offered_to(&mut rows, &world, settings).map_err(|e| e.to_string())
}

fn said_in<'a>(got: &'a Suggested, section: &str) -> Vec<&'a str> {
    let mine = got.found.iter().filter(|s| s.section == section);
    mine.map(|s| s.text.as_str()).collect()
}

fn problems(all: &str) -> Result<Vec<String>, String> {
    let got = of_meta(&format!("{{\"problems\": [{all}]}}"), &[])?;
    let said = said_in(&got, "allergies").into_iter();
    Ok(said.map(str::to_owned).collect())
}

#[test]
fn none_known_is_never_left_out_beside_an_allergy() {
    let none =
        "{\"type\": \"Allergy\", \"name\": \"No known drug allergies\", \"src\": \"Clinic A\"}";
    let latex = |status: &str| {
        format!(
            "{{\"type\": \"Allergy\", \"substance\": \"Latex\", \"name\": \"Allergy: Latex\", \"status\": \"{status}\"}}"
        )
    };
    assert_eq!(problems(none).unwrap(), ["No known drug allergies"]);
    assert_eq!(
        problems(&format!("{none}, {}", latex("active"))).unwrap(),
        ["Latex"]
    );
    assert_eq!(
        problems(&format!("{}, {none}", latex(""))).unwrap(),
        ["Latex"]
    );
    // one every record says has ended isn't listed, and what says there are none is offered
    assert_eq!(
        problems(&format!("{none}, {}", latex("resolved"))).unwrap(),
        ["No known drug allergies"]
    );
    assert_eq!(
        problems(&format!("{none}, {}", latex("refuted"))).unwrap(),
        ["No known drug allergies"]
    );
    assert_eq!(problems(&latex("resolved")).unwrap(), Vec::<String>::new());
}

#[test]
fn an_allergy_says_how_bad_and_what_else_records_say() {
    let a = |substance: &str, more: &str| {
        format!(
            "{{\"type\": \"Allergy\", \"substance\": \"{substance}\", \"name\": \"Allergy: {substance}\"{more}}}"
        )
    };
    let all = [
        a(
            "Penicillin",
            ", \"reactions\": [\"Hives\"], \"severity\": \"Mild\", \"src\": \"Clinic B\", \"date\": \"2020-01-01\"",
        ),
        a(
            "penicillin",
            ", \"reactions\": [\"hives\", \"Rash\"], \"severity\": \"Severe (severity modifier)\", \"criticality\": \"CRITH\", \"date\": \"2021-01-01\"",
        ),
        a(
            "Latex",
            ", \"severity\": \"moderate\", \"criticality\": \"high\", \"status\": \"active\"",
        ),
        a(
            "Latex",
            ", \"status\": \"resolved\", \"src\": \"Hospital B\"",
        ),
        a("Codeine", ", \"status\": \"refuted\""),
        a("Eggs", ", \"severity\": \"weird words\""),
        a("Eggs", ", \"severity\": \"severe\""),
    ];
    assert_eq!(
        problems(&all.join(",")).unwrap(),
        [
            "Eggs, severe (also recorded as “weird words”, not ranked here)",
            "Latex, moderate, criticality high, also recorded as resolved (Hospital B)",
            "Penicillin (Hives, Rash), severe (also recorded as mild)",
        ]
    );
}

fn blood(labs: &str, today: &str) -> Option<String> {
    let Value::Object(map) = json(&format!("{{\"labs\": {labs}}}")) else {
        return None;
    };
    let records = Records::read(map, &mut Unread::default());
    blood_line(&records, today, DateFormat::Mdy)
}

#[test]
fn a_blood_type_is_read_only_where_a_result_says_it_plainly() {
    let one = |name: &str, code: &str, rows: &str| {
        format!("{{\"name\": \"{name}\", \"loinc\": \"{code}\", \"txt\": [{rows}]}}")
    };
    let at = |day: &str, words: &str| format!("[\"{day}\", \"{words}\"]");
    let cases = [
        (
            one(
                "Blood type",
                "",
                &[
                    at("2019-01-01", "A POS"),
                    at("2020-01-01", "A Rh(D) positive"),
                    at("2022-05-05", "O POS"),
                ]
                .join(","),
            ),
            "O positive (from a lab result of May 5, 2022; a result of Jan 1, 2020 says A positive)",
        ),
        (
            format!(
                "{},{}",
                one("ABO group", "883-9", &at("2026-03-04", "B")),
                one("Rh type", "", &at("2026-03-05", "NEG"))
            ),
            "B negative (from a lab result of Mar 5, 2026)",
        ),
        (
            one("ABO Group", "883-9", &at("2020-01-01", "A")),
            "A (Rh not in the result) (from a lab result of Jan 1, 2020)",
        ),
        (
            one(
                "ABO/Rh",
                "882-1",
                &at("2020-01-01", "O POS, antibody screen NEG"),
            ),
            "O POS, antibody screen NEG (as reported) (from a lab result of Jan 1, 2020)",
        ),
        (
            one("Blood type", "", &at("2020-01-01", "AB\u{2212}")),
            "AB negative (from a lab result of Jan 1, 2020)",
        ),
        (
            one(
                "Blood type",
                "",
                &[at("2020-01-01", "A POS"), at("2062-01-01", "O POS")].join(","),
            ),
            "A positive (from a lab result of Jan 1, 2020; a result of Jan 1, 2062 says O positive)",
        ),
    ];
    for (series, line) in cases {
        assert_eq!(
            blood(&format!("[{series}]"), "2026-11-15").as_deref(),
            Some(line)
        );
    }
    let not = format!(
        "[{}, {{\"name\": \"Blood type\", \"watch\": true, \"txt\": [[\"2020-01-01\", \"B neg\"]]}}]",
        one("Antibody screen", "", &at("2020-01-01", "Negative"))
    );
    // an antibody test under a blood type's code, and a blood type's name under another test's
    let coded = [
        one("ABO/Rh antibody", "882-1", &at("2020-01-01", "O POS")),
        one("Blood type", "1234-5", &at("2020-01-01", "O POS")),
    ];
    assert_eq!(blood(&format!("[{}]", coded.join(",")), "2026-11-15"), None);
    assert_eq!(blood(&not, "2026-11-15"), None);
}

#[test]
fn about_this_person_is_offered_and_what_cannot_be_read_is_counted() {
    let contacts = json(
        "[{\"name\": \"Sam\", \"relationship\": \"spouse\", \"phone\": \"555 0100\"},
          {\"name\": \"Alex\", \"relationship\": \"\", \"phone\": \"555 0101\"}, \"555\", {\"name\": \"Kim\"}]",
    );
    let got = of_meta(
        "{\"clinicWeights\": [[\"2062-01-01\", 200], [\"2026-01-01\", 150.5], [\"2026-02-01\", true], [\"2026-03-01\", 0]],
          \"upcoming\": [{\"t\": \"2027-02-01\", \"who\": \"Dr. Later\"}, {\"t\": \"2027-01-01\", \"where\": \"Made Clinic\"},
                          {\"t\": \"2026-01-01\", \"who\": \"dr. later\", \"where\": \"Elsewhere\"}]}",
        &[
            ("person.contacts", contacts),
            ("person.bloodType", json("\"AB+\"")),
            ("person.birthDate", json("\"1980-02-29\"")),
            ("dates.format", json("\"dmy\"")),
        ],
    )
    .unwrap();
    assert_eq!(got.left_out, 2);
    assert_eq!(
        said_in(&got, "contacts"),
        ["Sam (spouse): 555 0100", "Alex: 555 0101"]
    );
    assert_eq!(said_in(&got, "blood"), ["AB positive"]);
    assert_eq!(said_in(&got, "careteam"), ["Dr. Later", "Made Clinic"]);
    assert_eq!(
        said_in(&got, "details"),
        ["29 Feb 1980", "68.3 kg (150 lb) on 1 Jan 2026"]
    );
    let fields: Vec<_> = got.found.iter().filter_map(|s| s.field).collect();
    assert_eq!(fields, ["dob", "weight"]);
    assert_eq!(
        of_meta("{}", &[("person.bloodType", json("\"C\""))])
            .unwrap()
            .left_out,
        1
    );
}

#[test]
fn a_care_team_is_at_most_twelve() {
    let all: Vec<String> = (10..30)
        .map(|n| format!("{{\"t\": \"2027-01-{n}\", \"who\": \"Dr. {n}\"}}"))
        .collect();
    let got = of_meta(&format!("{{\"upcoming\": [{}]}}", all.join(",")), &[]).unwrap();
    let said = said_in(&got, "careteam");
    assert_eq!(said.len(), 12);
    assert_eq!(said.first(), Some(&"Dr. 29"));
}

// ---------------------------------------------------------------- what isn't on the card yet

fn item(key: &str, section: &'static str, text: &str) -> Suggestion {
    Suggestion {
        key: key.to_owned(),
        section,
        text: text.to_owned(),
        from: "records",
        field: None,
        called: None,
        note: None,
        new: false,
    }
}

/// The suggestions of records read whole
fn all(found: Vec<Suggestion>) -> Suggested {
    Suggested {
        found,
        left_out: 0,
        whole: true,
    }
}

#[test]
fn what_is_on_the_card_is_not_offered_again() {
    let card = card(
        "{\"saved\": \"2026-01-01\", \"seen\": [\"0d\"], \"details\": {\"weight\": \"70 KG\", \"donor\": \"Yes\"},
          \"detailsFrom\": {\"donor\": \"0e\"},
          \"sections\": {\"medications\": {\"lines\": [{\"text\": \"Examplol\", \"from\": \"0a\"}, \"OTHER 5 mg\", \"Third\"]},
                        \"allergies\": {\"lines\": [{\"text\": \"Penicillin (Hives), moderate\", \"from\": \"0b\"},
                                                  {\"text\": \"Latex gloves\", \"from\": \"0c\"}]}}}",
    )
    .unwrap();
    let mut penicillin = item(
        "1a",
        "allergies",
        "Penicillin (Hives), moderate, criticality high",
    );
    penicillin.called = Some("penicillin".to_owned());
    let mut latex = item("1b", "allergies", "Latex");
    latex.called = Some("Latex".to_owned());
    let mut listed = item("1c", "medications", "Third (listed Mar 2, 2026)");
    listed.note = Some("unsure");
    let mut weight = item("1d", "details", "70 kg");
    weight.field = Some("weight");
    let found = vec![
        item("0a", "medications", "Examplol 2 mg"),
        item("0d", "medications", "Seen before"),
        item("1e", "medications", "other 5 MG"),
        // in another section's words, so offered
        item("1f", "conditions", "Third"),
        penicillin,
        latex,
        listed,
        weight,
    ];
    let Offered { new: got, gone, .. } = offered(&card, all(found));
    let said: Vec<(&str, bool)> = got.iter().map(|s| (s.key.as_str(), s.new)).collect();
    assert_eq!(
        said,
        [("0d", false), ("1f", true), ("1a", true), ("1b", true)]
    );
    assert!(got.iter().all(|s| s.called.is_none()));
    // "Latex gloves" isn't a line naming Latex
    assert_eq!(gone.iter().map(Gone::key).collect::<Vec<_>>(), ["0c", "0e"]);
    // nothing is new to a card never saved
    let got = offered(&empty(), all(vec![item("1a", "blood", "O positive")])).new;
    assert_eq!(got.iter().map(|s| s.new).collect::<Vec<_>>(), [false]);
}

// ---------------------------------------------------------------- the rules by value

#[test]
fn a_key_is_hex_and_short_and_the_seen_are_at_most_600() {
    let line = |from: &str| {
        let card = card(&format!(
            "{{\"sections\": {{\"blood\": {{\"lines\": [{{\"text\": \"O\", \"from\": \"{from}\"}}]}}}}}}"
        ))
        .unwrap();
        let section = card.sections.get("blood").unwrap();
        section.lines.first().unwrap().from.clone()
    };
    assert_eq!(line(&"a".repeat(32)), "a".repeat(32));
    assert_eq!(line(&"a".repeat(33)), "");
    let seen: Vec<String> = (0..601).map(|n| format!("\"{n:x}\"")).collect();
    let card = card(&format!("{{\"seen\": [{}]}}", seen.join(","))).unwrap();
    assert_eq!(card.seen.len(), 600);
}

#[test]
fn the_view_says_how_printed_lines_print_and_codes_only_what_each_file_has() {
    let got = card(
        "{\"qr\": {\"on\": true}, \"sections\": {\"custom-1\": {\"heading\": \"Łapy\", \"lines\": [\"cat\"]},
          \"allergies\": {\"print\": false, \"lines\": [\"Łódź\"]}}}",
    )
    .unwrap();
    let v = view(&got, "Robin", DateFormat::Mdy);
    let lines: Vec<(&str, &str)> = v.pdf_lines.iter().map(|l| (&*l.part, &*l.text)).collect();
    assert_eq!(lines, [("Section heading", "ŁAPY")]);
    assert!(!v.qr.text.contains("Łódź"));
    assert_eq!(v.qr.lock_text, "");
}

#[test]
fn a_full_code_keeps_the_urgent_parts_and_names_what_it_left_in_the_card_s_order() {
    let long = |what: &str| format!("[\"{}\"]", what.repeat(280));
    let got = card(&format!(
        "{{\"qr\": {{\"on\": true}}, \"order\": [\"alerts\", \"custom-1\", \"careteam\", \"medications\", \"allergies\"],
          \"sections\": {{\"custom-1\": {{\"heading\": \"Pets\", \"lines\": {}}}, \"careteam\": {{\"lines\": {}}},
          \"medications\": {{\"lines\": {}}}, \"allergies\": {{\"lines\": {}}}}}}}",
        long("p"), long("c"), long("m"), long("a")
    ))
    .unwrap();
    let v = view(&got, "Robin", DateFormat::Mdy);
    let left: Vec<&str> = v.qr.left.iter().map(|x| x.id).collect();
    assert_eq!(left, ["custom-1", "careteam"]);
    assert_eq!(v.qr.lines_left, 2);
    assert_eq!(v.qr.lock_lines_left, 0);
    assert!(v.qr.text.len() <= 800);
}

#[test]
fn a_card_with_its_code_off_draws_none_and_a_code_has_a_qr_code_s_size() {
    let v = view(&empty(), "Robin", DateFormat::Mdy);
    let made = pdf(&v, Paper::Letter, Form::Page, Some(&code())).unwrap();
    assert!(!drawings(&made).concat().contains(" re f"));
    for n in [17, 181] {
        let rows: Vec<Box<str>> = vec!["0".repeat(n).into(); n];
        assert!(
            pdf(&v, Paper::Letter, Form::Page, Some(&rows)).is_err(),
            "{n}"
        );
    }
}

#[test]
fn the_wallet_card_keeps_allergies_whole_while_anything_else_can_give_way() {
    let made = wallet(
        &card(&format!(
            "{{\"sections\": {{\"allergies\": {{\"lines\": {}}}, \"blood\": {{\"lines\": {}}}}}}}",
            lines(30, "Allergen"),
            lines(40, "Group")
        ))
        .unwrap(),
    )
    .unwrap();
    let said = texts(&made);
    assert_eq!(
        said.iter().filter(|t| t.starts_with("Allergen ")).count(),
        30
    );
    assert!(
        said.iter()
            .any(|t| t.ends_with(" more: see the full-page card"))
    );
}

#[test]
fn of_two_parts_as_long_the_conditions_give_way_before_the_medications() {
    let mut more = 0;
    for alerts in 1..4 {
        let made = wallet(
            &card(&format!(
                "{{\"sections\": {{\"alerts\": {{\"lines\": {}}}, \"medications\": {{\"lines\": {}}},
                   \"conditions\": {{\"lines\": {}}}}}}}",
                lines(alerts, "Alert"),
                lines(40, "Medicine"),
                lines(40, "Condition")
            ))
            .unwrap(),
        )
        .unwrap();
        let said = texts(&made);
        let shown = |word: &str| said.iter().filter(|t| t.starts_with(word)).count();
        let (medicines, conditions) = (shown("Medicine "), shown("Condition "));
        assert!(medicines == conditions || medicines == conditions + 1);
        more += medicines - conditions;
    }
    assert!(more > 0);
}

#[test]
fn a_short_line_comes_back_where_saying_one_more_takes_as_much_room() {
    let long = |word: &str| format!("[\"{}\"]", word.repeat(300));
    let others = [
        "details",
        "contacts",
        "medications",
        "conditions",
        "careteam",
        "devices",
        "insurance",
        "documents",
    ];
    let parts: Vec<String> = others
        .iter()
        .map(|id| format!("\"{id}\": {{\"lines\": {}}}", long("W")))
        .chain(
            CUSTOM
                .iter()
                .map(|id| format!("\"{id}\": {{\"heading\": \"Own\", \"lines\": [\"x\"]}}")),
        )
        .collect();
    let made = wallet(
        &card(&format!(
            "{{\"order\": [\"alerts\", \"allergies\", \"details\", \"contacts\", \"medications\", \"conditions\", \"careteam\",
               \"devices\", \"insurance\", \"documents\", \"blood\"], \"sections\": {{\"alerts\": {{\"lines\": {}}}, \"allergies\": {{\"lines\": {}}},
               \"blood\": {{\"lines\": [\"O negative\"]}}, {}}}}}",
            long("W"),
            long("W"),
            parts.join(",")
        ))
        .unwrap(),
    )
    .unwrap();
    assert_eq!(after(&texts(&made), "BLOOD TYPE"), "O negative");
}

#[test]
fn a_heading_never_ends_a_page() {
    for alerts in 1..30 {
        let got = card(&format!(
            "{{\"sections\": {{\"alerts\": {{\"lines\": {}}}, \"medications\": {{\"lines\": {}}},
               \"conditions\": {{\"lines\": {}}}}}}}",
            lines(alerts, "Alert"),
            lines(30, "Medicine"),
            lines(30, "Condition")
        ))
        .unwrap();
        let v = view(&got, "Robin", DateFormat::Mdy);
        let made = pdf(&v, Paper::Letter, Form::Page, None).unwrap();
        for page in drawings(&made) {
            let last = page.lines().next_back().unwrap_or_default();
            for heading in ["(CURRENT MEDICATIONS)", "(CONDITIONS)"] {
                assert!(!last.contains(heading), "{alerts}");
            }
        }
    }
}

#[test]
fn the_wallet_card_gives_a_name_two_lines_and_sets_alerts_in_bold() {
    let got = card(&format!(
        "{{\"name\": \"{}\", \"sections\": {{\"alerts\": {{\"lines\": [\"DNR\"]}}}}}}",
        "W".repeat(120)
    ))
    .unwrap();
    let made = wallet(&got).unwrap();
    let names = texts(&made).iter().filter(|t| t.starts_with("WWW")).count();
    assert_eq!(names, 2);
    let drawing = drawings(&made).concat();
    let alert = drawing.lines().find(|l| l.contains("(DNR)")).unwrap();
    assert!(alert.starts_with("BT /F2"));
}

// ---------------------------------------------------------------- the medications taken now

fn span(title: &str, from: &str) -> Span {
    let mut s = Span::default();
    s.title = title.to_owned();
    s.from = from.to_owned();
    s.open = true;
    s
}

fn med(name: &str, spans: Vec<Span>) -> Med {
    let mut m = Med::default();
    m.name = name.to_owned();
    m.spans = spans;
    m
}

fn taken(medications: &[Med]) -> Vec<String> {
    let today = Date::parse("2026-11-15");
    let all = today.map(|today| current_medications(medications, today));
    all.into_iter().flatten().map(|m| m.name).collect()
}

#[test]
fn a_listing_is_offered_only_while_it_is_taken() {
    let one = |change: &dyn Fn(&mut Span)| {
        let mut s = span("A 1 mg", "2026-01-01");
        change(&mut s);
        taken(&[med("A", vec![s])]).len()
    };
    assert_eq!(one(&|_| {}), 1);
    assert_eq!(one(&|s| s.from = "2027-01-01".to_owned()), 0);
    assert_eq!(one(&|s| s.status = "Active".to_owned()), 1);
    assert_eq!(one(&|s| s.status = "stopped".to_owned()), 0);
    assert_eq!(one(&|s| s.status = "on-hold".to_owned()), 0);
    // a stop planned for a day to come
    assert_eq!(
        one(&|s| {
            s.status = "stopped".to_owned();
            s.until = Some("2027-01-01".to_owned());
        }),
        1
    );
    // a dose change dated ahead, and a stop
    let ahead = |s: &mut Span| {
        s.open = false;
        s.to = Some("2027-01-01".to_owned());
    };
    assert_eq!(one(&ahead), 1);
    assert_eq!(
        one(&|s| {
            ahead(s);
            s.stopped = true;
        }),
        0
    );
}

#[test]
fn one_of_each_strength_the_known_one_first_and_by_name() {
    let mut known = span("A 1 mg known", "2026-01-01");
    known.open = false;
    known.until = Some("2026-12-01".to_owned());
    // marked as the one it's known by, being the only one of them
    let longer = span("A 1 mg other", "2025-01-01");
    let medications = [
        med("zed", vec![span("zed", "2026-01-01")]),
        med("Amex", vec![longer, known]),
    ];
    assert_eq!(taken(&medications), ["Amex", "zed"]);
}

#[test]
fn a_hidden_visit_s_provider_is_not_of_the_care_team() {
    let (_, world) = person().unwrap();
    let mut rows = Rows {
        bodies: Some(Bodies::default()),
        ..Rows::default()
    };
    import(&mut rows, 1, json("{}"));
    for (id, hidden, who) in [(1, "false", "Dr. Seen"), (2, "true", "Dr. Hidden")] {
        let body = format!(
            "{{\"k\": \"visit\", \"t\": \"2026-01-0{id}\", \"title\": \"Visit\", \"hidden\": {hidden}}}"
        );
        let detail = format!("{{\"who\": \"{who}\"}}");
        event(&mut rows, id, 1, &body, Some(&detail), None);
    }
    let got = offered_to(&mut rows, &world, &[]).unwrap();
    assert_eq!(said_in(&got, "careteam"), ["Dr. Seen"]);
}

// ---------------------------------------------------------------- what couldn't be read

/// A card with a line from a suggestion nothing makes now
fn card_from_before() -> Result<Card, String> {
    card(
        "{\"saved\": \"2026-01-01\", \"sections\": {\"allergies\": {\"lines\": [{\"text\": \"Penicillin, severe\", \"from\": \"0a\"}]}}}",
    )
}

const NONE_KNOWN: &str =
    "{\"problems\": [{\"type\": \"Allergy\", \"name\": \"No known allergies\"}]}";

/// What is offered of the made-up person's rows, whose one import says there are no known allergies, after `change`
fn none_known_and(
    change: impl FnOnce(&mut Rows),
    settings: &[(&str, Value)],
) -> Result<Offered, String> {
    let (_, world) = person()?;
    let mut rows = Rows {
        bodies: Some(Bodies::default()),
        ..Rows::default()
    };
    import(&mut rows, 1, json(NONE_KNOWN));
    change(&mut rows);
    let got = offered_to(&mut rows, &world, settings).map_err(|e| e.to_string())?;
    let card = card_from_before()?;
    Ok(offered(&card, got))
}

/// Whether a none-known line is offered, whether something is named as gone, and whether all was read
fn claims(got: &Offered) -> (bool, bool, bool) {
    let none = got.new.iter().any(|s| s.text == "No known allergies");
    (none, !got.gone.is_empty(), got.whole)
}

#[test]
fn what_was_read_whole_may_say_none_is_known_and_what_is_gone() {
    let got = none_known_and(|_| {}, &[]).unwrap();
    assert_eq!(claims(&got), (true, true, true));
    let said = got.value();
    assert_eq!(field(&said, "whole"), &Value::Bool(true));
    assert_eq!(whole(field(&said, "leftOut")), 0);
}

#[test]
fn an_import_that_cannot_be_read_leaves_no_claim_that_something_is_not_there() {
    // a second import, whose lists held an allergy, as the loader gives one it can't open
    let got = none_known_and(
        |rows| {
            import(rows, 2, Value::Null);
            rows.unread.add("imports", "meta");
        },
        &[],
    )
    .unwrap();
    assert_eq!(claims(&got), (false, false, false));
    assert_eq!(field(&got.value(), "whole"), &Value::Bool(false));
}

#[test]
fn a_row_that_cannot_be_read_of_any_table_the_offers_come_from_is_said() {
    let tables = [
        "imports",
        "events",
        "series",
        "results",
        "edits",
        "med_entries",
        "settings",
        "insurance_plans",
        "documents",
        "doc_catalog",
        "doc_links",
        "doc_rules",
        "labmaps",
        "labmap_changes",
        "same_results",
    ];
    for table in tables {
        let got = none_known_and(|rows| rows.unread.add(table, "id"), &[]).unwrap();
        assert_eq!(claims(&got), (false, false, false), "{table}");
    }
    // a table nothing offered comes from
    let got = none_known_and(|rows| rows.unread.add("journal", "id"), &[]).unwrap();
    assert_eq!(claims(&got), (true, true, true));
}

#[test]
fn a_record_dropped_as_the_records_are_put_together_is_said() {
    let bad = "{\"problems\": [{\"type\": \"Allergy\", \"name\": true, \"substance\": false}]}";
    let sam = json("[{\"name\": \"Sam Example\", \"phone\": \"555 0100\"}]");
    let got = none_known_and(
        |rows| import(rows, 2, json(bad)),
        &[("person.contacts", sam)],
    )
    .unwrap();
    assert_eq!(claims(&got), (false, false, false));
    // and the rest is still offered
    assert!(!got.new.is_empty());
}

#[test]
fn an_allergy_with_no_name_leaves_no_claim_that_none_is_known() {
    let nameless = r#"{"problems": [{"type": "Allergy", "severity": "severe"}]}"#;
    let got = none_known_and(|rows| import(rows, 2, json(nameless)), &[]).unwrap();
    assert_eq!(claims(&got), (false, false, false));
}

#[test]
fn an_entry_of_about_this_person_that_reads_as_nothing_is_counted() {
    for key in ["person.contacts", "person.bloodType", "person.birthDate"] {
        let got = none_known_and(|_| {}, &[(key, Value::Null)]).unwrap();
        assert_eq!(claims(&got), (false, false, false), "{key}");
        assert_eq!(got.left_out, 1, "{key}");
        assert_eq!(whole(field(&got.value(), "leftOut")), 1);
    }
}

// ---------------------------------------------------------------- the saved card

fn setting(key: &str, sealed: Value) -> SettingRow {
    SettingRow {
        id: 1,
        key: key.into(),
        profile_id: Some(1),
        user_id: None,
        value: None,
        sealed: Some(sealed),
        changed: 0,
        changed_by: None,
    }
}

fn saved_of(row: Option<SettingRow>, unread: Option<&'static str>) -> Result<Card, SavedError> {
    let mut rows = Rows::default();
    rows.settings.extend(row);
    if let Some(column) = unread {
        rows.unread.add("settings", column);
    }
    saved(&rows, 1)
}

#[test]
fn a_card_is_empty_only_where_there_is_none() {
    let card_row = |sealed: Value| Some(setting("emergency.card", sealed));
    let named = || card_row(json("{\"name\": \"Robin\"}"));
    assert!(saved_of(None, None) == Ok(empty()));
    assert!(saved_of(Some(setting("other", Value::Null)), None) == Ok(empty()));
    assert!(saved_of(None, Some("changed_by")) == Ok(empty()));
    // a row that holds no object
    for held in [Value::Null, json("\"card\""), json("[]"), json("0")] {
        assert!(saved_of(card_row(held), None) == Err(SavedError::Unreadable));
    }
    let mut bare = setting("emergency.card", Value::Null);
    bare.sealed = None;
    assert!(saved_of(Some(bare), None) == Err(SavedError::Unreadable));
    // a row that couldn't be read may be the card's
    for column in ["id", "key", "profile_id", "user_id", "value", "sealed"] {
        assert!(
            saved_of(None, Some(column)) == Err(SavedError::Unreadable),
            "{column}"
        );
    }
    // not where the card's own row is there
    let there = saved_of(named(), Some("sealed")).unwrap();
    assert_eq!(there.name, "Robin");
    let refused = saved_of(card_row(json("{\"name\": 1}")), None).unwrap_err();
    assert_eq!(refused.to_string(), "The card's name must be text.");
    assert_eq!(
        SavedError::Unreadable.to_string(),
        "The saved card can't be read."
    );
}

// ---------------------------------------------------------------- sections the wallet card has no room for at all

#[test]
fn the_wallet_card_says_beside_the_strip_that_whole_sections_are_missing() {
    let heading = "\u{fdfa}".repeat(40);
    let own: Vec<String> = CUSTOM
        .iter()
        .map(|id| format!("\"{id}\": {{\"heading\": \"{heading}\", \"lines\": [\"x\"]}}"))
        .collect();
    let built_in: Vec<String> = SECTIONS
        .iter()
        .map(|s| format!("\"{}\": {{\"lines\": [\"x\"]}}", s.0))
        .collect();
    let order: Vec<String> = SECTIONS
        .iter()
        .map(|s| s.0)
        .filter(|id| *id != "allergies")
        .chain(CUSTOM)
        .chain(["allergies"])
        .map(|id| format!("\"{id}\""))
        .collect();
    let got = card(&format!(
        "{{\"qr\": {{\"on\": true}}, \"order\": [{}], \"sections\": {{{}, {}}}}}",
        order.join(","),
        built_in.join(","),
        own.join(",")
    ))
    .unwrap();
    let v = view(&got, "Robin", DateFormat::Mdy);
    let made = pdf(&v, Paper::Letter, Form::Wallet, Some(&code())).unwrap();
    let said = texts(&made).join(" ");
    assert!(!said.contains("ALLERGIES"));
    let missing = "Whole sections are missing";
    assert!(said.contains(missing));
    let short = card("{\"sections\": {\"alerts\": {\"lines\": [\"DNR\"]}}}").unwrap();
    assert!(!texts(&wallet(&short).unwrap()).join(" ").contains(missing));
}

// ---------------------------------------------------------------- a blood type worked out from results

/// The blood lines offered of the made-up person's rows, whose one series of results says O positive and whose typed
/// blood type is A negative, each with where it came from, after `change`
fn blood_offered_and(
    change: impl FnOnce(&mut Rows),
) -> Result<Vec<(&'static str, String)>, String> {
    let typed = [("person.bloodType", Value::Str("A-".to_owned()))];
    let got = none_known_and(
        |rows| {
            rows.series.push(SeriesRow {
                id: 1,
                profile_id: 1,
                import_id: 1,
                key_hash: None,
            });
            let body = json(
                "{\"name\": \"Blood type\", \"loinc\": \"882-1\", \"txt\": [[\"2022-05-05\", \"O POS\"]]}",
            );
            let bodies = rows.bodies.get_or_insert_default();
            bodies.series.push(SeriesBody { body });
            change(rows);
        },
        &typed,
    )?;
    let blood = got.new.into_iter().filter(|s| s.section == "blood");
    Ok(blood.map(|s| (s.from, s.text)).collect())
}

const FROM_RESULTS: &str = "O positive (from a lab result of May 5, 2022)";

fn both_blood_lines() -> Vec<(&'static str, String)> {
    vec![
        ("records", FROM_RESULTS.to_owned()),
        ("about", "A negative".to_owned()),
    ]
}

#[test]
fn a_blood_type_is_not_worked_out_from_results_not_all_read() {
    assert_eq!(blood_offered_and(|_| {}).unwrap(), both_blood_lines());
    let typed = vec![("about", "A negative".to_owned())];
    let tables = [
        "imports",
        "events",
        "series",
        "results",
        "edits",
        "labmaps",
        "labmap_changes",
        "same_results",
    ];
    for table in tables {
        let got = blood_offered_and(|rows| rows.unread.add(table, "id")).unwrap();
        assert_eq!(got, typed, "{table}");
    }
    // a record dropped as the records are put together
    let bad = "{\"problems\": [{\"type\": \"Allergy\", \"name\": true, \"substance\": false}]}";
    let got = blood_offered_and(|rows| import(rows, 2, json(bad))).unwrap();
    assert_eq!(got, typed);
}

#[test]
fn a_damaged_row_no_result_comes_from_leaves_the_blood_type() {
    for table in ["documents", "insurance_plans", "med_entries", "settings"] {
        let got = blood_offered_and(|rows| rows.unread.add(table, "id")).unwrap();
        assert_eq!(got, both_blood_lines(), "{table}");
    }
}

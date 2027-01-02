//! What `{:?}` prints of what the lab actions take and answer: kinds and counts, never what a test is called

use actions::labs::{Loaded, columns, names, units};
use pycompat::json::Value;

const TEXT: &str = "zzmarker";

fn shows_nothing(what: &str, printed: String) {
    assert!(printed.contains(what), "{what}: its name isn't printed");
    assert!(!printed.contains(TEXT), "{what}: a text is printed");
}

#[test]
fn what_a_person_sends_of_a_lab_shows_no_name() {
    let new = names::New {
        name: TEXT,
        target: Some(TEXT),
        refile: true,
    };
    shows_nothing("New", format!("{new:?} {new:#?}"));
    let change = names::Change {
        target: Some(TEXT),
        refile: true,
        keep: false,
    };
    shows_nothing("Change", format!("{change:?} {change:#?}"));
    let other = units::Chosen::Other(TEXT);
    shows_nothing("Chosen", format!("{other:?} {other:#?}"));
    let choice = units::Choice {
        test: TEXT,
        code: Some(TEXT),
        unit: TEXT,
        alias: false,
        to_unit: TEXT,
    };
    shows_nothing("Choice", format!("{choice:?} {choice:#?}"));
    let headers = Value::Array(vec![Value::Str(TEXT.to_owned())]);
    let columns = Value::Object([(TEXT, Value::Str(TEXT.to_owned()))].into_iter().collect());
    let matched = columns::Matched {
        headers: &headers,
        columns: &columns,
        from: Some(1),
    };
    shows_nothing("Matched", format!("{matched:?} {matched:#?}"));
}

/// These hold no text: a field that did would have to be made here. `Every`, `Layout` and both `Brought` have no
/// `Debug`
#[test]
fn what_an_act_answers_is_numbers() {
    let matched = names::Matched {
        change: 1,
        matches: vec![2],
        series: 3,
        results: 4,
    };
    shows_nothing("Matched", format!("{matched:?}"));
    shows_nothing("Kept", format!("{:?}", units::Made::Kept(1)));
    let made = units::Made::Matched {
        change: 1,
        results: 2,
    };
    shows_nothing("Matched", format!("{made:?}"));
    shows_nothing("Loaded", format!("{:?}", Loaded { added: 1, here: 2 }));
}

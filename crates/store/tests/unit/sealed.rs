//! Sealing and opening, from inside the crate: from outside a value is sealed only as its row is written

use super::*;
use vault::seal::open_field;

const PLACE: Place = Place {
    table: "events",
    column: "body",
};

fn key(of: u8) -> DataKey {
    DataKey::from_bytes([of; 32])
}

fn ring(of: u8) -> Keyring {
    Keyring::handed_over(vec![key(of)]).unwrap()
}

fn value(text: &str) -> Value {
    let options = json::Options {
        max_depth: 8,
        keep_decimals: false,
    };
    json::read(text, &options).unwrap().value
}

fn stored<T: Body>(text: &str) -> Sealed<T> {
    Sealed::stored_at(PLACE, Some(text.to_owned()))
}

/// `text` sealed as it is, whatever it is
fn sealed<T: Body>(text: &str) -> Sealed<T> {
    stored(&seal_text(PLACE, &key(1), text).unwrap())
}

/// The plaintext of what `value` is stored as
fn written<T: Body>(value: &T) -> String {
    let sealed = Sealed::seal_at(PLACE, &key(1), value).unwrap();
    open_field(&ring(1), sealed.stored().unwrap()).unwrap()
}

#[test]
fn each_style_is_written_as_python_writes_it() {
    let body = r#"{"z":"é","a":[1,2.5,null]}"#;
    assert_eq!(written(&Kept(value(body))), body);
    assert_eq!(
        written(&KeptSpaced(value(body))),
        r#"{"z": "é", "a": [1, 2.5, null]}"#
    );
    assert_eq!(written(&"é \"q\"".to_owned()), "é \"q\"");
}

#[test]
fn a_value_sealed_is_opened_again() {
    let body = Kept(value(r#"{"z":"é","unknown":{"b":1,"a":2}}"#));
    let sealed = Sealed::seal_at(PLACE, &key(1), &body).unwrap();
    assert_eq!(sealed.open(&ring(1)), Ok(body));
}

fn nested(deep: usize) -> String {
    "[".repeat(deep) + &"]".repeat(deep)
}

/// `value` inside `deep` arrays
fn within(deep: usize, mut value: Value) -> Value {
    for _ in 0..deep {
        value = Value::Array(vec![value]);
    }
    value
}

#[test]
fn a_body_is_read_as_deep_as_the_apps_json_is() {
    assert!(sealed::<Kept>(&nested(512)).open(&ring(1)).is_ok());
    assert_eq!(
        sealed::<Kept>(&nested(513)).open(&ring(1)),
        Err(Unread::NotAsWritten)
    );
}

/// Writes a word that its `read` refuses
struct Forgetful;

impl Body for Forgetful {
    const STYLE: Style = Style::Text;

    fn read(_: Value) -> Result<Self, BadBody> {
        Err(BadBody)
    }

    fn write(&self) -> Value {
        Value::Str("SECRET-VALUE".to_owned())
    }
}

#[test]
fn what_could_not_be_read_back_is_not_sealed() {
    let refused = Err(StoreError::Body {
        table: "events",
        column: "body",
    });
    let sealed = |value: Value| Sealed::seal_at(PLACE, &key(1), &Kept(value)).map(drop);
    assert_eq!(sealed(within(512, Value::Null)), Ok(()));
    assert_eq!(sealed(within(513, Value::Null)), refused);
    for number in ["9".repeat(5000), "SECRET-VALUE".to_owned()] {
        let big = Value::Int(json::Int::Big(number.into()));
        assert_eq!(sealed(big), refused);
    }
    let forgotten = Sealed::seal_at(PLACE, &key(1), &Forgetful).map(drop);
    assert_eq!(forgotten, refused);
}

#[test]
fn a_plain_text_is_told_from_the_rest_that_is_not_as_written() {
    assert!(stored::<Kept>("{}").is_plain());
    assert!(stored::<String>("").is_plain());
    // sealed, and what is inside is no JSON
    assert!(!sealed::<Kept>("a").is_plain());
    assert!(!stored::<Kept>("enc:1:").is_plain());
    assert!(!Sealed::<Kept>::stored_at(PLACE, None).is_plain());
}

#[test]
fn a_value_under_a_key_that_is_not_given_names_it() {
    let sealed = sealed::<String>("a");
    assert_eq!(sealed.open(&ring(2)), Err(Unread::NoKey(key(1).id())));
}

#[test]
fn a_damaged_value_is_damaged() {
    let whole = seal_text(PLACE, &key(1), "a longer text").unwrap();
    let cut = whole.get(..whole.len() - 8).unwrap().to_owned();
    for text in [cut.as_str(), "enc:1:", "enc:1:é"] {
        assert_eq!(
            stored::<String>(text).open(&ring(1)),
            Err(Unread::Damaged),
            "{text}"
        );
    }
    assert_eq!(
        Sealed::<String>::stored_at(PLACE, None).open(&ring(1)),
        Err(Unread::Damaged)
    );
}

#[test]
fn a_plain_value_is_left_unread() {
    let plain = stored::<String>("a plain text");
    assert_eq!(plain.open(&ring(1)), Err(Unread::NotAsWritten));
    assert_eq!(plain.stored(), Some("a plain text"));
    let plain = stored::<Kept>(r#"{"a":1}"#);
    assert_eq!(plain.open(&ring(1)), Err(Unread::NotAsWritten));
}

/// A body that takes a number alone, and writes one even where its column takes text
#[derive(Debug, PartialEq)]
struct Number(i64);

impl Body for Number {
    const STYLE: Style = Style::Text;

    fn read(v: Value) -> Result<Self, BadBody> {
        match v {
            Value::Str(text) => text.parse().map(Self).map_err(|_| BadBody),
            _ => Err(BadBody),
        }
    }

    fn write(&self) -> Value {
        Value::Int(json::Int::Small(self.0))
    }
}

#[test]
fn what_is_not_the_columns_type_is_not_as_written() {
    // not JSON; a key twice, or half of a letter pair, which writing it again would lose
    for text in ["", "a", "{", r#"{"a":1,"a":2}"#, r#"{"a":"\ud800"}"#] {
        assert_eq!(
            sealed::<Kept>(text).open(&ring(1)),
            Err(Unread::NotAsWritten),
            "{text}"
        );
        assert_eq!(
            sealed::<KeptSpaced>(text).open(&ring(1)),
            Err(Unread::NotAsWritten),
            "{text}"
        );
    }
    let deep = "[".repeat(600) + &"]".repeat(600);
    assert_eq!(
        sealed::<Kept>(&deep).open(&ring(1)),
        Err(Unread::NotAsWritten)
    );
    assert_eq!(
        sealed::<Number>("x").open(&ring(1)),
        Err(Unread::NotAsWritten)
    );
    assert_eq!(sealed::<Number>("7").open(&ring(1)), Ok(Number(7)));
}

#[test]
fn a_text_column_takes_text_alone() {
    let refused = Sealed::seal_at(PLACE, &key(1), &Number(7)).map(|_| ());
    assert_eq!(
        refused,
        Err(StoreError::Body {
            table: "events",
            column: "body"
        })
    );
}

#[test]
fn debug_says_only_that_it_is_sealed() {
    assert_eq!(format!("{:?}", stored::<String>("SECRET-VALUE")), "Sealed");
    assert_eq!(
        format!("{:?}", Kept(value(r#""SECRET-VALUE""#))),
        "Kept(Value)"
    );
}

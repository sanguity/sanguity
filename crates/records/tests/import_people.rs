//! Whose records an upload says it holds, held to what 0.4.2 says of the same made-up names and birth dates.

use pycompat::json::{self, Options, Value};
use records::import::people::{Person, Said, distinct, is_of, person, said, same_name};

const TABLE: &str = include_str!("data/people.tsv");

fn read(text: &str) -> Value {
    let options = Options {
        max_depth: 8,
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

fn text(v: &Value) -> &str {
    match v {
        Value::Str(s) => s,
        _ => "not a text",
    }
}

fn field<'a>(v: &'a Value, key: &str) -> &'a Value {
    match v {
        Value::Object(map) => map.get(key).unwrap_or(&Value::Null),
        _ => &Value::Null,
    }
}

/// A person as Python writes one: {"name", "born"}, both "" for nobody
fn written(v: &Value) -> Option<Person> {
    let p = Person {
        name: text(field(v, "name")).to_owned(),
        born: text(field(v, "born")).to_owned(),
    };
    (p != Person::default()).then_some(p)
}

/// A person as the arguments give one: [name, born], taken as written
fn given(v: &Value) -> Person {
    let at = |i| list(v).get(i).map_or("", text).to_owned();
    Person {
        name: at(0),
        born: at(1),
    }
}

fn notice(v: &Value) -> Option<Said> {
    (*v != Value::Null).then(|| Said {
        text: list(field(v, "text"))
            .iter()
            .map(|t| text(t).to_owned())
            .collect(),
        differs: *field(v, "differs") == Value::Bool(true),
    })
}

#[test]
fn people_match_python() {
    let mut counts = [0usize; 5];
    let mut differ = Vec::new();
    for (at, line) in TABLE.lines().enumerate() {
        let mut columns = line.split('\t');
        let (name, args, gave) = (
            columns.next().unwrap(),
            read(columns.next().unwrap()),
            read(columns.next().unwrap()),
        );
        let args = list(&args);
        let (kind, same) = match name {
            "person" => (0, person(text(&args[0]), text(&args[1])) == written(&gave)),
            "same_name" => (
                1,
                Value::Bool(same_name(text(&args[0]), text(&args[1]))) == gave,
            ),
            "is_of" => {
                let p = Person {
                    name: text(&args[0]).to_owned(),
                    born: text(&args[1]).to_owned(),
                };
                let is = is_of(&p, text(&args[2]), text(&args[3]));
                (2, Value::Bool(is) == gave)
            }
            "distinct" => {
                let found = list(&args[0]).iter().map(given).collect();
                let expected: Vec<Person> = list(&gave).iter().filter_map(written).collect();
                (3, distinct(found) == expected)
            }
            "said" => {
                let people: Vec<Person> = list(&args[0]).iter().map(given).collect();
                let got = said(&people, text(&args[1]), text(&args[2]));
                (4, got == notice(&gave))
            }
            _ => (0, false),
        };
        counts[kind] += 1;
        if !same {
            differ.push(at + 1);
        }
    }
    assert!(
        differ.is_empty(),
        "{} lines differ, first {:?}",
        differ.len(),
        differ.first()
    );
    assert_eq!(counts, [96, 809, 300, 409, 409]);
}

/// 0.4.2 takes the profile's birth date to be a day or nothing; anything else is taken as none
#[test]
fn a_profiles_birth_date_that_is_no_day_is_not_compared() {
    let people = [Person {
        name: "Robin Example".to_owned(),
        born: "1980-02-29".to_owned(),
    }];
    for born in ["", "unknown"] {
        let notice = said(&people, "Robin Example", born);
        assert!(notice.is_some_and(|n| !n.differs && n.text.len() == 1));
    }
}

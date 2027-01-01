//! The kind of value each field of a record holds

use pycompat::date::Date;
use pycompat::json::{Object, Value, py_str};
use pycompat::repr::repr;
use pycompat::text::first;

use crate::Edition;

/// What of `s` follows `shape`, where a `0` in the shape is any digit and every other character is itself
fn after<'a>(s: &'a [u8], shape: &str) -> Option<&'a [u8]> {
    let (head, rest) = s.split_at_checked(shape.len())?;
    let fits = head.iter().zip(shape.bytes()).all(|(&c, want)| match want {
        b'0' => c.is_ascii_digit(),
        _ => c == want,
    });
    fits.then_some(rest)
}

/// The number the two digits at `at` say
fn two(s: &[u8], at: usize) -> u32 {
    let digit = |i: usize| s.get(i).map_or(0, |c| u32::from(c.wrapping_sub(b'0')));
    digit(at) * 10 + digit(at.saturating_add(1))
}

/// Whether 0.4.2's `kinds.TIME` takes a text: a year, a year and month, or a day, with or without a time of day and its
/// offset, and each of them one there is. An offset is under a day either way, its minutes counted whatever they say.
pub(crate) fn is_time(s: &str) -> bool {
    let bytes = s.as_bytes();
    let day = |day: &str| Date::parse(day).is_some();
    // alone, only digits in their places make a day of these
    match bytes.len() {
        4 => return day(&format!("{s}-01-01")),
        7 => return day(&format!("{s}-01")),
        _ => {}
    }
    let Some(rest) = after(bytes, "0000-00-00") else {
        return false;
    };
    if !s.get(..10).is_some_and(day) {
        return false;
    }
    match rest.split_first() {
        None => true,
        Some((b'T' | b' ', clock)) => is_clock(clock),
        Some(_) => false,
    }
}

/// What follows the day and its `T` in [`is_time`]
fn is_clock(s: &[u8]) -> bool {
    let Some(mut rest) = after(s, "00:00") else {
        return false;
    };
    if two(s, 0) > 23 || two(s, 3) > 59 {
        return false;
    }
    if let Some(more) = after(rest, ":00") {
        if two(rest, 1) > 59 {
            return false;
        }
        rest = more;
        if let Some(fraction) = rest.strip_prefix(b".") {
            let digits = fraction.iter().take_while(|c| c.is_ascii_digit()).count();
            if digits == 0 {
                return false;
            }
            rest = fraction.get(digits..).unwrap_or_default();
        }
    }
    match rest {
        [] | [b'Z'] => true,
        [b'+' | b'-', offset @ ..] => {
            let minutes = if after(offset, "00:00") == Some(&[]) {
                two(offset, 3)
            } else if after(offset, "0000") == Some(&[]) {
                two(offset, 2)
            } else {
                return false;
            };
            two(offset, 0) * 60 + minutes < 24 * 60
        }
        _ => false,
    }
}

/// What a field may hold
#[derive(Clone, Copy, Debug)]
pub enum Kind {
    /// A word the app goes by: a key, a type, an address
    Code,
    /// A source's own name for a record
    Key,
    /// A record's key, of which [`super::check`] asks what it asks of one
    OwnKey,
    /// Words shown
    Text,
    /// A text a file may give as a number too
    Value,
    /// Words a record can't be shown without
    Name,
    /// An event's time, as written
    When,
    Number,
    /// A number a file may give as true too
    Count,
    /// A day of a phone or watch: a number or a list
    Measure,
    Flag,
    /// Text or a number, shown as it is
    Shown,
    /// Text, or true or false
    Yes,
    /// A date
    Day,
    /// A date and time; a year, or a year and month, will do
    Time,
    /// A date and time where a file is asked only for text
    End,
    /// Whatever it holds
    Any,
    /// A field only the phone reads
    Phones(&'static Kind),
    /// A list of one kind of thing
    Items(&'static Kind),
    /// A list, as [`Kind::Items`], of which a text on its own that says something is read as one entry: the text
    /// itself, or an object it names
    Alone(&'static Kind),
    /// A list that says each thing once
    Once(&'static Kind),
    /// A list whose places each hold a thing of their own
    Row(&'static Row),
    /// An object with fields of its own
    Fields(&'static Fields),
    /// An object whose names are anyone's and whose values are all of one kind
    Named(&'static Kind),
}

/// The places of a [`Kind::Row`]
#[derive(Debug)]
pub struct Row {
    pub cells: &'static [(&'static str, Kind)],
    /// The places it is nothing without
    pub must: &'static [usize],
    /// The places its readers count on, given empty where it has fewer
    pub least: usize,
    /// Whether such a place with nothing in it is given as empty text rather than none
    pub blank: bool,
}

/// The fields of a [`Kind::Fields`]
#[derive(Debug)]
pub struct Fields {
    pub fields: &'static [(&'static str, Kind)],
    /// By what `type` says: fields that are added to the others or take their place
    pub by: &'static [(&'static str, &'static [(&'static str, Kind)])],
    /// What its readers can't do without, given empty where it isn't there
    pub empty: &'static [(&'static str, Empty)],
    /// The same for one `type`
    pub empty_by: &'static [(&'static str, &'static [(&'static str, Empty)])],
}

/// What is given where there is nothing
#[derive(Clone, Copy, Debug)]
pub enum Empty {
    Text,
    List,
}

/// A list of texts
const TEXTS_SAID: Kind = Kind::Alone(&Kind::Text);

const OBJECT: Kind = Kind::Fields(&Fields {
    fields: &[],
    by: &[],
    empty: &[],
    empty_by: &[],
});

/// Whose record it is, and as of when
const VER: Kind = Kind::Fields(&Fields {
    fields: &[
        ("server", Kind::Code),
        ("source", Kind::Code),
        ("at", Kind::Code),
        ("of", Kind::Code),
    ],
    by: &[],
    empty: &[],
    empty_by: &[],
});

/// What merges work out and a file may name
const CAME: Kind = Kind::Row(&Row {
    cells: &[("import", Kind::Shown), ("time", Kind::Code)],
    must: &[],
    least: 2,
    blank: false,
});

/// What an event holds
pub const EVENT: Kind = Kind::Fields(&Fields {
    fields: &[
        ("id", Kind::Shown),
        ("imp", Kind::Shown),
        ("t", Kind::When),
        ("end", Kind::End),
        ("k", Kind::Code),
        ("title", Kind::Name),
        ("sub", Kind::Text),
        ("sub_t", Kind::Text),
        ("abn", Kind::Count),
        ("hidden", Kind::Flag),
        ("src", Kind::Text),
        ("key", Kind::OwnKey),
        ("ver", VER),
        ("folded", Kind::Items(&CAME)),
    ],
    by: &[],
    empty: &[
        ("t", Empty::Text),
        ("k", Empty::Text),
        ("title", Empty::Text),
    ],
    empty_by: &[],
});

const LINE: Kind = Kind::Fields(&Fields {
    fields: &[
        ("date", Kind::Text),
        ("desc", Kind::Text),
        ("code", Kind::Text),
        ("billed", Kind::Number),
        ("denied", TEXTS_SAID),
    ],
    by: &[],
    empty: &[],
    empty_by: &[],
});

const RESULT_ROW: Kind = Kind::Row(&Row {
    cells: &[
        ("name", Kind::Text),
        ("value", Kind::Value),
        ("unit", Kind::Name),
        ("range", Kind::Text),
        ("flag", Kind::Text),
    ],
    must: &[],
    least: 5,
    blank: false,
});

const REPORT: Kind = Kind::Row(&Row {
    cells: &[
        ("part", Kind::Text),
        ("text", Kind::Text),
        ("kind", Kind::Flag),
    ],
    must: &[],
    least: 2,
    blank: true,
});

/// What an event's details holds
pub const DETAIL: Kind = Kind::Fields(&Fields {
    fields: &[
        ("type", Kind::Code),
        ("src", Kind::Text),
        ("note", Kind::Text),
        ("status", Kind::Text),
        ("provider", Kind::Text),
        ("name", Kind::Text),
        ("where", Kind::Text),
        ("who", Kind::Text),
        ("end", Kind::Text),
        ("url", Kind::Code),
        ("ext", Kind::Code),
        ("docType", Kind::Code),
        ("ids", Kind::Once(&Kind::Shown)),
        ("rows", Kind::Items(&RESULT_ROW)),
        ("rowsFrom", Kind::Items(&CAME)),
        ("keys", Kind::Items(&Kind::Key)),
        ("report", Kind::Items(&REPORT)),
        ("order", Kind::Text),
        ("collected", Kind::Text),
        ("resulted", Kind::Text),
        ("specimen", Kind::Text),
        ("lab", Kind::Text),
        ("comments", TEXTS_SAID),
        ("dx", Kind::Text),
        (
            "scan",
            Kind::Fields(&Fields {
                fields: &[("doc", Kind::Code)],
                by: &[],
                empty: &[],
                empty_by: &[],
            }),
        ),
        (
            "fixed",
            Kind::Named(&Kind::Fields(&Fields {
                fields: &[("by", Kind::Text), ("was", Kind::Items(&Kind::Any))],
                by: &[],
                empty: &[],
                empty_by: &[],
            })),
        ),
        ("procs", TEXTS_SAID),
        ("admit", Kind::Text),
        ("discharge", Kind::Yes),
        ("how", Kind::Text),
        ("admission", Kind::Text),
        ("transfer_from", Kind::Text),
        ("transfer_to", Kind::Text),
        ("lastResult", Kind::Text),
        ("results", Kind::Shown),
        ("instructions", Kind::Text),
        ("prescriber", Kind::Text),
        ("rxnorm", Kind::Text),
        ("pharmacy", Kind::Text),
        ("daysSupply", Kind::Shown),
        ("quantity", Kind::Shown),
        ("vaccine", Kind::Text),
        ("code", Kind::Text),
        ("system", Kind::Text),
        ("dose", Kind::Text),
        ("amount", Kind::Text),
        ("route", Kind::Text),
        ("site", Kind::Text),
        ("lot", Kind::Text),
        ("manufacturer", Kind::Text),
        ("performer", Kind::Text),
        ("reason", Kind::Text),
        ("subject", Kind::Text),
        (
            "messages",
            Kind::Items(&Kind::Fields(&Fields {
                fields: &[
                    ("t", Kind::Text),
                    ("from", Kind::Text),
                    ("body", Kind::Text),
                    ("att", TEXTS_SAID),
                ],
                by: &[],
                empty: &[("from", Empty::Text), ("body", Empty::Text)],
                empty_by: &[],
            })),
        ),
        ("html", Kind::Text),
        ("text", Kind::Text),
        (
            "parts",
            Kind::Items(&Kind::Fields(&Fields {
                fields: &[("body", Kind::Text), ("sub", Kind::Text)],
                by: &[],
                empty: &[],
                empty_by: &[],
            })),
        ),
        ("insurer", Kind::Text),
        ("kind", Kind::Text),
        ("claimId", Kind::Text),
        ("billed", Kind::Number),
        ("paid", Kind::Number),
        ("owe", Kind::Number),
        ("deductible", Kind::Number),
        (
            "original",
            Kind::Fields(&Fields {
                fields: &[
                    ("billed", Kind::Number),
                    ("paid", Kind::Number),
                    ("owe", Kind::Number),
                ],
                by: &[],
                empty: &[],
                empty_by: &[],
            }),
        ),
        ("plan", Kind::Text),
        ("network", Kind::Text),
        ("drug", Kind::Text),
        ("ndc", Kind::Text),
        ("rxNumber", Kind::Text),
        ("replacedBy", Kind::Text),
        ("denied", TEXTS_SAID),
        ("lines", Kind::Items(&LINE)),
        (
            "visit",
            Kind::Fields(&Fields {
                fields: &[
                    ("date", Kind::Text),
                    ("end", Kind::Text),
                    ("provider", Kind::Text),
                    ("facility", Kind::Flag),
                ],
                by: &[],
                empty: &[],
                empty_by: &[],
            }),
        ),
        (
            "coverage",
            Kind::Fields(&Fields {
                fields: &[
                    ("member", Kind::Text),
                    ("payor", Kind::Text),
                    ("plan", Kind::Text),
                    ("relationship", Kind::Text),
                ],
                by: &[],
                empty: &[],
                empty_by: &[],
            }),
        ),
    ],
    by: &[
        ("result", &[("dx", TEXTS_SAID)]),
        ("visit", &[("billed", Kind::Shown)]),
    ],
    empty: &[],
    empty_by: &[
        ("labday", &[("ids", Empty::List)]),
        ("conversation", &[("messages", Empty::List)]),
        ("letter", &[("html", Empty::Text)]),
    ],
});

/// What a point in numbers holds
pub const POINT: Kind = Kind::Row(&Row {
    cells: &[
        ("time", Kind::Time),
        ("number", Kind::Number),
        ("low", Kind::Number),
        ("high", Kind::Number),
        ("flag", Kind::Text),
        ("value", Kind::Text),
        ("source", Kind::Text),
        ("edge", Kind::Text),
    ],
    must: &[0, 1],
    least: 2,
    blank: false,
});

/// What a point in text holds
pub const TEXT_POINT: Kind = Kind::Row(&Row {
    cells: &[
        ("time", Kind::Time),
        ("text", Kind::Text),
        ("source", Kind::Text),
    ],
    must: &[0, 1],
    least: 2,
    blank: false,
});

/// What a lab series holds
pub const SERIES: Kind = Kind::Fields(&Fields {
    fields: &[
        ("name", Kind::Name),
        ("unit", Kind::Name),
        ("reported", Kind::Name),
        ("panel", Kind::Text),
        ("n", Kind::Number),
        ("loinc", Kind::Code),
        ("key", Kind::OwnKey),
        ("imp", Kind::Shown),
        ("src_fmt", Kind::Code),
        ("records", Kind::Items(&Kind::Code)),
        ("watch", Kind::Flag),
        ("pts", Kind::Items(&POINT)),
        ("txt", Kind::Items(&TEXT_POINT)),
        ("same", OBJECT),
        ("apart", OBJECT),
        ("unlisted", OBJECT),
        ("onDraw", OBJECT),
    ],
    by: &[],
    empty: &[],
    empty_by: &[],
});

/// What a cost holds
pub const COST: Kind = Kind::Fields(&Fields {
    fields: &[
        ("id", Kind::Shown),
        ("d", Kind::Text),
        ("ins", Kind::Text),
        ("billed", Kind::Number),
        ("paid", Kind::Number),
        ("owe", Kind::Number),
        ("ded", Kind::Number),
        ("status", Kind::Text),
        ("kind", Kind::Text),
        ("cat", Kind::Text),
        ("prov", Kind::Text),
        ("title", Kind::Text),
    ],
    by: &[],
    empty: &[("d", Empty::Text)],
    empty_by: &[],
});

const PROBLEM: Kind = Kind::Fields(&Fields {
    fields: &[
        ("name", Kind::Text),
        ("type", Kind::Text),
        ("status", Kind::Text),
        ("date", Kind::Text),
        ("code", Kind::Text),
        ("system", Kind::Text),
        ("substance", Kind::Text),
        ("dated", Kind::Phones(&Kind::Text)),
        ("criticality", Kind::Text),
        ("severity", Kind::Text),
        ("reactions", TEXTS_SAID),
        ("src", Kind::Text),
        ("key", Kind::OwnKey),
        ("ver", VER),
    ],
    by: &[],
    empty: &[],
    empty_by: &[],
});

const UPCOMING: Kind = Kind::Fields(&Fields {
    fields: &[
        ("t", Kind::Text),
        ("title", Kind::Text),
        ("who", Kind::Text),
        ("where", Kind::Text),
        ("dx", Kind::Text),
        ("procs", TEXTS_SAID),
        ("src", Kind::Text),
        ("key", Kind::OwnKey),
        ("ver", VER),
    ],
    by: &[],
    empty: &[("title", Empty::Text)],
    empty_by: &[],
});

const CONDITION: Kind = Kind::Fields(&Fields {
    fields: &[
        ("name", Kind::Text),
        ("code", Kind::Text),
        ("system", Kind::Text),
        ("onset", Kind::Text),
        ("death", Kind::Flag),
        ("note", Kind::Text),
    ],
    by: &[],
    empty: &[],
    empty_by: &[],
});

const RELATIVE: Kind = Kind::Fields(&Fields {
    fields: &[
        ("relation", Kind::Text),
        ("code", Kind::Text),
        ("name", Kind::Text),
        ("conditions", Kind::Alone(&CONDITION)),
        ("deceased", Kind::Flag),
        ("deathAge", Kind::Text),
        ("note", Kind::Text),
        ("src", Kind::Text),
        ("key", Kind::Key),
        ("ver", VER),
    ],
    by: &[],
    empty: &[],
    empty_by: &[],
});

const PAYMENT: Kind = Kind::Fields(&Fields {
    fields: &[
        ("d", Kind::Text),
        ("payee", Kind::Text),
        ("amount", Kind::Number),
        ("group", Kind::Text),
        ("account", Kind::Text),
        ("memo", Kind::Text),
        ("hsa", Kind::Text),
        ("est", Kind::Flag),
        ("before", Kind::Text),
        ("key", Kind::Key),
        ("receipt", Kind::Code),
        ("claim", Kind::Code),
        ("via", Kind::Text),
    ],
    by: &[],
    empty: &[],
    empty_by: &[],
});

/// A profile's own lists
const LISTS: &[(&str, Kind)] = &[
    ("problems", Kind::Items(&PROBLEM)),
    ("upcoming", Kind::Items(&UPCOMING)),
    ("familyHistory", Kind::Items(&RELATIVE)),
    (
        "milestones",
        Kind::Items(&Kind::Fields(&Fields {
            fields: &[
                ("date", Kind::Text),
                ("label", Kind::Text),
                ("primary", Kind::Flag),
            ],
            by: &[],
            empty: &[],
            empty_by: &[],
        })),
    ),
    (
        "clinicWeights",
        Kind::Items(&Kind::Row(&Row {
            cells: &[
                ("time", Kind::Day),
                ("weight", Kind::Number),
                ("source", Kind::Text),
            ],
            must: &[0, 1],
            least: 2,
            blank: false,
        })),
    ),
    (
        "outOfPocket",
        Kind::Fields(&Fields {
            fields: &[("payments", Kind::Items(&PAYMENT))],
            by: &[],
            empty: &[],
            empty_by: &[],
        }),
    ),
    ("source", Kind::Text),
    ("built", Kind::Text),
];

/// Parts of an export that go to tables of their own, which check the rest of them
pub const KEPT: &[(&str, Kind)] = &[
    ("journal", Kind::Items(&OBJECT)),
    (
        "insurance",
        Kind::Items(&Kind::Fields(&Fields {
            fields: &[("kind", Kind::Text), ("relation", Kind::Text)],
            by: &[],
            empty: &[],
            empty_by: &[],
        })),
    ),
    (
        "requests",
        Kind::Items(&Kind::Fields(&Fields {
            fields: &[("rule", Kind::Text)],
            by: &[],
            empty: &[],
            empty_by: &[],
        })),
    ),
];

/// What a profile's own lists, with what else is said of it holds
pub const META: Kind = Kind::Fields(&Fields {
    fields: LISTS,
    by: &[],
    empty: &[],
    empty_by: &[],
});

const BLOOD_PRESSURE: Kind = Kind::Items(&Kind::Row(&Row {
    cells: &[
        ("time", Kind::Day),
        ("systolic", Kind::Number),
        ("diastolic", Kind::Number),
        ("pulse", Kind::Number),
        ("source", Kind::Text),
        ("app", Kind::Text),
    ],
    must: &[0],
    least: 0,
    blank: false,
}));

const MEASURED: Kind = Kind::Items(&Kind::Row(&Row {
    cells: &[
        ("time", Kind::Day),
        ("value", Kind::Number),
        ("source", Kind::Text),
        ("app", Kind::Text),
    ],
    must: &[0],
    least: 0,
    blank: false,
}));

/// What the watch data holds
pub const WATCH: Kind = Kind::Fields(&Fields {
    fields: &[
        ("tz", Kind::Text),
        ("updated", Kind::Text),
        ("last_payload", Kind::Text),
        ("source", Kind::Text),
        (
            "metrics",
            Kind::Items(&Kind::Fields(&Fields {
                fields: &[
                    ("key", Kind::Code),
                    ("name", Kind::Text),
                    ("unit", Kind::Text),
                    ("group", Kind::Text),
                    ("typed", Kind::Items(&Kind::Code)),
                    (
                        "pts",
                        Kind::Items(&Kind::Row(&Row {
                            cells: &[("day", Kind::Day), ("value", Kind::Measure)],
                            must: &[0],
                            least: 2,
                            blank: false,
                        })),
                    ),
                ],
                by: &[],
                empty: &[
                    ("key", Empty::Text),
                    ("name", Empty::Text),
                    ("group", Empty::Text),
                    ("pts", Empty::List),
                ],
                empty_by: &[],
            })),
        ),
        (
            "exercise",
            Kind::Items(&Kind::Fields(&Fields {
                fields: &[
                    ("start", Kind::Text),
                    ("end", Kind::Text),
                    ("kind", Kind::Text),
                    ("name", Kind::Text),
                    ("minutes", Kind::Number),
                    ("key", Kind::Key),
                ],
                by: &[],
                empty: &[("name", Empty::Text)],
                empty_by: &[],
            })),
        ),
        (
            "ecg",
            Kind::Items(&Kind::Fields(&Fields {
                fields: &[
                    ("type", Kind::Text),
                    ("start", Kind::Text),
                    ("end", Kind::Text),
                    ("classification", Kind::Text),
                    ("device", Kind::Text),
                    ("lead", Kind::Text),
                    ("software", Kind::Text),
                    ("symptoms", Kind::Text),
                    ("unit", Kind::Text),
                    ("via", Kind::Text),
                    ("key", Kind::Key),
                    ("rate", Kind::Number),
                    ("samples", Kind::Number),
                    ("avg_hr", Kind::Number),
                    ("wave", Kind::Flag),
                ],
                by: &[],
                empty: &[],
                empty_by: &[],
            })),
        ),
        ("bp_readings", BLOOD_PRESSURE),
        ("temp_readings", MEASURED),
        ("spo2_readings", MEASURED),
        ("glucose_readings", MEASURED),
        (
            "med_doses",
            Kind::Items(&Kind::Row(&Row {
                cells: &[
                    ("time", Kind::Code),
                    ("name", Kind::Text),
                    ("status", Kind::Code),
                    ("dose", Kind::Number),
                    ("unit", Kind::Text),
                    ("app", Kind::Text),
                ],
                must: &[0, 2],
                least: 3,
                blank: false,
            })),
        ),
        (
            "heights",
            Kind::Items(&Kind::Row(&Row {
                cells: &[
                    ("day", Kind::Day),
                    ("height", Kind::Number),
                    ("source", Kind::Text),
                    ("unit", Kind::Text),
                ],
                must: &[0, 1],
                least: 2,
                blank: false,
            })),
        ),
    ],
    by: &[],
    empty: &[],
    empty_by: &[],
});

/// The parts of a record and what each holds (0.4.2's `kinds.PARTS`)
pub const FIELDS: &[(&str, Kind)] = &[
    ("event", EVENT),
    ("detail", DETAIL),
    ("series", SERIES),
    ("point", POINT),
    ("text point", TEXT_POINT),
    ("cost", COST),
    ("watch", WATCH),
    ("meta", META),
];

/// Sentences at most
const SAID: usize = 40;

/// Characters of an id or a key that a sentence quotes
const QUOTED: usize = 4096;

/// A step into a record: a field's name, or a place in a list
#[derive(Clone, Copy)]
enum Step {
    Name(&'static str),
    Place(usize),
}

impl Step {
    fn said(self) -> String {
        match self {
            Step::Name(name) => name.to_owned(),
            Step::Place(i) => i.to_string(),
        }
    }
}

/// What holds a value, in words
#[derive(Clone, Copy)]
enum Holder<'a> {
    Event(usize, &'a Value),
    Detail(&'a str),
    Series(usize),
    Cost(usize),
    Watch,
    /// An entry of a list of the profile's
    Entry(&'static str, usize),
    /// A list of the profile's as a whole
    Part(&'static str),
}

impl Holder<'_> {
    fn said(self) -> String {
        match self {
            // by its id, or by its place where that isn't one
            Holder::Event(i, id) => match id {
                Value::Str(id) => format!("event {}", repr(first(id, QUOTED))),
                Value::Null | Value::Int(_) | Value::Float(_) | Value::Decimal(..) => {
                    format!("event {}", py_str(id))
                }
                _ => format!("event {i}"),
            },
            Holder::Detail(key) => format!("details[{}]", repr(first(key, QUOTED))),
            Holder::Series(i) => format!("lab series {i}"),
            Holder::Cost(i) => format!("costs {i}"),
            Holder::Watch => "the watch data".to_owned(),
            Holder::Entry(part, i) => format!("{part} {i}"),
            Holder::Part(part) => format!("data['{part}']"),
        }
    }
}

/// Where in a record a value is, in words: "its rows 2's unit" is said "the unit in its rows 2"
fn place(at: &[Step]) -> String {
    let mut said: Vec<String> = Vec::new();
    let mut steps = at.iter().peekable();
    while let Some(step) = steps.next() {
        let mut word = step.said();
        if let Some(Step::Place(i)) = steps.next_if(|next| matches!(next, Step::Place(_))) {
            word = format!("{word} {i}");
        }
        said.push(word);
    }
    let last = said.pop().unwrap_or_default();
    match at {
        [.., name, Step::Place(i)] => {
            said.push(name.said());
            format!("entry {i} in its {}", said.join("'s "))
        }
        _ if said.is_empty() => format!("its {last}"),
        _ => format!("the {last} in its {}", said.join("'s ")),
    }
}

/// The sentence for a value of another kind at `at` in what `holder` is
fn sentence(holder: Holder<'_>, at: &[Step], word: &str) -> String {
    let mut what = holder.said();
    let mut at = at;
    if matches!(holder, Holder::Watch) && !at.is_empty() {
        match at {
            [Step::Name(list), Step::Place(i), rest @ ..] if !rest.is_empty() => {
                let list = if *list == "metrics" { "metric" } else { list };
                what = format!("the watch data's {list} {i}");
                at = rest;
            }
            _ => {
                let names: Vec<String> = at.iter().map(|step| step.said()).collect();
                return format!("the watch data's {} must be {word}", names.join(" "));
            }
        }
    }
    if at.is_empty() {
        format!("{what} must be {word}")
    } else {
        format!("{what}: {} must be {word}", place(at))
    }
}

impl Kind {
    /// How a refusal says the kind
    fn word(self) -> &'static str {
        match self {
            Kind::Code | Kind::Key | Kind::OwnKey | Kind::Text | Kind::Value => "text",
            Kind::Name | Kind::When | Kind::End => "text",
            Kind::Number | Kind::Count => "a number",
            Kind::Measure => "a number or a list",
            Kind::Flag => "true or false",
            Kind::Shown => "text or a number",
            Kind::Yes => "text or true or false",
            Kind::Day => "a date, as 2026-03-02",
            Kind::Time => "a date and time, as 2026-03-02T09:00:00",
            // nothing is refused as any
            Kind::Any => "",
            Kind::Phones(of) => of.word(),
            Kind::Items(_) | Kind::Alone(_) | Kind::Once(_) | Kind::Row(_) => "a list",
            Kind::Fields(_) | Kind::Named(_) => "an object",
        }
    }

    /// Whether a value that isn't a list or an object with names of its own to look into is of this kind
    fn holds(self, v: &Value) -> bool {
        let text = matches!(v, Value::Str(_));
        let number = matches!(v, Value::Int(_) | Value::Float(_) | Value::Decimal(..));
        let truth = matches!(v, Value::Bool(_));
        match self {
            Kind::Code | Kind::Key | Kind::Text | Kind::Name | Kind::When | Kind::End => text,
            Kind::Value | Kind::Shown => text || number,
            // what else is asked of a record's key is the check's own
            Kind::OwnKey | Kind::Any => true,
            Kind::Number => number,
            Kind::Count => number || truth,
            Kind::Measure => number || matches!(v, Value::Array(_)),
            Kind::Flag => truth || matches!(v, Value::Int(_)),
            Kind::Yes => text || truth || matches!(v, Value::Int(_)),
            // a year, or a year and month, is no day
            Kind::Day => matches!(v, Value::Str(s) if !matches!(s.len(), 4 | 7) && is_time(s)),
            Kind::Time => matches!(v, Value::Str(s) if is_time(s)),
            Kind::Phones(of) => of.holds(v),
            Kind::Items(_) | Kind::Alone(_) | Kind::Once(_) | Kind::Row(_) => {
                matches!(v, Value::Array(_))
            }
            Kind::Fields(_) | Kind::Named(_) => matches!(v, Value::Object(_)),
        }
    }
}

/// The sentences said so far, and where the value being looked at is
struct Said {
    edition: Edition,
    at: Vec<Step>,
    out: Vec<String>,
}

impl Said {
    fn full(&self) -> bool {
        self.out.len() >= SAID
    }

    fn refuse(&mut self, holder: Holder<'_>, word: &str) {
        if !self.full() {
            self.out.push(sentence(holder, &self.at, word));
        }
    }

    /// [`Said::look`] at what is one step further in
    fn step(&mut self, holder: Holder<'_>, step: Step, kind: Kind, v: &Value) {
        self.at.push(step);
        self.look(holder, kind, v);
        self.at.pop();
    }

    /// Says each value of `v` that isn't of its kind. As deep as the table is, not as `v` is.
    fn look(&mut self, holder: Holder<'_>, kind: Kind, v: &Value) {
        if self.full() {
            return;
        }
        if let Kind::Phones(of) = kind {
            if self.edition == Edition::Phone {
                self.look(holder, *of, v);
            }
            return;
        }
        if !kind.holds(v) {
            self.refuse(holder, kind.word());
            return;
        }
        match (kind, v) {
            (Kind::Items(of) | Kind::Alone(of) | Kind::Once(of), Value::Array(items)) => {
                for (i, item) in items.iter().enumerate() {
                    if *item != Value::Null {
                        self.step(holder, Step::Place(i), *of, item);
                    }
                }
            }
            (Kind::Row(row), Value::Array(items)) => {
                let must = row.must.len();
                for (i, (name, kind)) in row.cells.iter().take(items.len().max(must)).enumerate() {
                    match items.get(i) {
                        Some(item) if *item != Value::Null => {
                            self.step(holder, Step::Name(name), *kind, item);
                        }
                        _ if row.must.contains(&i) => {
                            self.at.push(Step::Name(name));
                            self.refuse(holder, kind.word());
                            self.at.pop();
                        }
                        _ => {}
                    }
                }
            }
            (Kind::Fields(fields), Value::Object(map)) => self.fields(holder, fields, map),
            (Kind::Named(of), Value::Object(map)) => {
                // an entry's name is anyone's words, so it isn't said
                for (_, item) in map.iter() {
                    if *item != Value::Null {
                        self.step(holder, Step::Name("entry"), *of, item);
                    }
                }
            }
            _ => {}
        }
    }

    fn fields(&mut self, holder: Holder<'_>, fields: &Fields, map: &Object) {
        let of_type = match map.get("type") {
            Some(Value::Str(t)) => fields.by.iter().find(|(by, _)| by == t),
            _ => None,
        };
        let more = of_type.map_or(&[][..], |(_, more)| more);
        for (key, item) in map.iter() {
            let found = more
                .iter()
                .chain(fields.fields)
                .find(|(name, _)| *name == key.as_str());
            if let Some((name, kind)) = found
                && *item != Value::Null
            {
                self.step(holder, Step::Name(name), *kind, item);
            }
        }
    }

    /// One of the profile's lists, whole or an entry at a time
    fn part(&mut self, name: &'static str, kind: Kind, v: &Value) {
        match (kind, v) {
            (Kind::Items(of) | Kind::Alone(of), Value::Array(items)) => {
                for (i, item) in items.iter().enumerate() {
                    if *item != Value::Null {
                        self.look(Holder::Entry(name, i), *of, item);
                    }
                }
            }
            _ => self.look(Holder::Part(name), kind, v),
        }
    }
}

/// A sentence for each field of `data` that holds another kind of value than its part says, at most 40 (0.4.2's
/// `kinds.wrong`). A field left out, or null, is fine; one the table doesn't have is left alone. An id or a key is
/// quoted to its first 4,096 characters.
pub fn wrong(data: &Value, edition: Edition) -> Vec<String> {
    let mut said = Said {
        edition,
        at: Vec::new(),
        out: Vec::new(),
    };
    let Value::Object(data) = data else {
        return said.out;
    };
    if let Some(Value::Array(events)) = data.get("events") {
        for (i, event) in events.iter().enumerate() {
            if let Value::Object(map) = event {
                let id = map.get("id").unwrap_or(&Value::Null);
                said.look(Holder::Event(i, id), EVENT, event);
            }
        }
    }
    if let Some(Value::Object(details)) = data.get("details") {
        for (key, detail) in details.iter() {
            if matches!(detail, Value::Object(_)) {
                said.look(Holder::Detail(key.as_str()), DETAIL, detail);
            }
        }
    }
    if let Some(Value::Array(series)) = data.get("labs") {
        for (i, x) in series.iter().enumerate() {
            said.look(Holder::Series(i), SERIES, x);
        }
    }
    if let Some(Value::Array(costs)) = data.get("costs") {
        for (i, x) in costs.iter().enumerate() {
            said.look(Holder::Cost(i), COST, x);
        }
    }
    if let Some(watch) = data.get("watch").filter(|w| **w != Value::Null) {
        said.look(Holder::Watch, WATCH, watch);
    }
    for (name, kind) in LISTS.iter().chain(KEPT) {
        let Some(x) = data.get(name).filter(|x| **x != Value::Null) else {
            continue;
        };
        // the payments are said one by one, as a list's entries are
        let payments = match x {
            Value::Object(map) if *name == "outOfPocket" => map.get("payments"),
            _ => None,
        };
        match payments {
            Some(payments @ Value::Array(_)) => {
                said.part("payment", Kind::Items(&PAYMENT), payments);
            }
            _ => said.part(name, *kind, x),
        }
    }
    said.out
}

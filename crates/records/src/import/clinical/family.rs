//! Immunizations and family history, in the one shape every importer writes

use pycompat::json::{Object, Value, py_str};
use pycompat::number::format_g;
use pycompat::text::{first, join_words, lower, strip, upper};

use super::text;

/// What a record says of one immunization, as text; empty for what it doesn't say
#[derive(Clone, Copy, Default)]
pub struct Immunization<'a> {
    pub vaccine: &'a str,
    pub src: &'a str,
    pub code: &'a str,
    pub system: &'a str,
    /// The dose number as recorded ([`dose_text`])
    pub dose: &'a str,
    /// The dose given ("0.5 mL")
    pub amount: &'a str,
    pub route: &'a str,
    pub site: &'a str,
    pub lot: &'a str,
    pub manufacturer: &'a str,
    /// Who gave it
    pub performer: &'a str,
    /// The clinic or pharmacy: the detail's "where"
    pub place: &'a str,
    pub status: &'a str,
    pub reason: &'a str,
    pub note: &'a str,
}

/// An immunization as the title, sub line and detail of an "immunization" event. The sub line is the dose, who and
/// where.
pub fn immunization(i: &Immunization) -> (String, String, Object) {
    let mut vaccine = join_words(i.vaccine);
    if vaccine.is_empty() {
        "Vaccine".clone_into(&mut vaccine);
    }
    let mut detail = Object::from([
        ("type", text("immunization")),
        ("vaccine", text(vaccine.as_str())),
    ]);
    for (key, value) in [
        ("code", i.code),
        ("system", i.system),
        ("dose", i.dose),
        ("amount", i.amount),
        ("route", i.route),
        ("site", i.site),
        ("lot", i.lot),
        ("manufacturer", i.manufacturer),
        ("performer", i.performer),
        ("where", i.place),
        ("status", i.status),
        ("reason", i.reason),
        ("note", i.note),
    ] {
        put(&mut detail, key, value);
    }
    let dose = join_words(i.dose);
    let dose = if dose.is_empty() {
        dose
    } else {
        format!("Dose {dose}")
    };
    let sub: Vec<String> = [dose, join_words(i.performer), join_words(i.place)]
        .into_iter()
        .filter(|part| !part.is_empty())
        .collect();
    detail.insert("src", text(join_words(i.src)));
    (vaccine, sub.join(" · "), detail)
}

/// The dose number as recorded, with the series' number of doses when given: "2", "2 of 3"
pub fn dose_text(number: &str, of: &str) -> String {
    let (n, m) = (join_words(number), join_words(of));
    if n.is_empty() || m.is_empty() {
        n
    } else {
        format!("{n} of {m}")
    }
}

/// HL7 v3 RoleCode's family codes in plain words
const RELATIONS: &[(&str, &str)] = &[
    ("FAMMEMB", "Family member"),
    ("CHILD", "Child"),
    ("CHLDADOPT", "Adopted child"),
    ("DAUADOPT", "Adopted daughter"),
    ("SONADOPT", "Adopted son"),
    ("CHLDFOST", "Foster child"),
    ("DAUFOST", "Foster daughter"),
    ("SONFOST", "Foster son"),
    ("DAUC", "Daughter"),
    ("DAU", "Daughter"),
    ("NCHILD", "Child"),
    ("SONC", "Son"),
    ("SON", "Son"),
    ("STPCHLD", "Stepchild"),
    ("STPDAU", "Stepdaughter"),
    ("STPSON", "Stepson"),
    ("EXT", "Extended family member"),
    ("AUNT", "Aunt"),
    ("MAUNT", "Maternal aunt"),
    ("PAUNT", "Paternal aunt"),
    ("COUSN", "Cousin"),
    ("MCOUSN", "Maternal cousin"),
    ("PCOUSN", "Paternal cousin"),
    ("GGRPRN", "Great-grandparent"),
    ("GGRFTH", "Great-grandfather"),
    ("MGGRFTH", "Maternal great-grandfather"),
    ("PGGRFTH", "Paternal great-grandfather"),
    ("GGRMTH", "Great-grandmother"),
    ("MGGRMTH", "Maternal great-grandmother"),
    ("PGGRMTH", "Paternal great-grandmother"),
    ("MGGRPRN", "Maternal great-grandparent"),
    ("PGGRPRN", "Paternal great-grandparent"),
    ("GRNDCHILD", "Grandchild"),
    ("GRNDDAU", "Granddaughter"),
    ("GRNDSON", "Grandson"),
    ("GRPRN", "Grandparent"),
    ("GRFTH", "Grandfather"),
    ("MGRFTH", "Maternal grandfather"),
    ("PGRFTH", "Paternal grandfather"),
    ("GRMTH", "Grandmother"),
    ("MGRMTH", "Maternal grandmother"),
    ("PGRMTH", "Paternal grandmother"),
    ("MGRPRN", "Maternal grandparent"),
    ("PGRPRN", "Paternal grandparent"),
    ("NIENEPH", "Niece or nephew"),
    ("NEPHEW", "Nephew"),
    ("NIECE", "Niece"),
    ("UNCLE", "Uncle"),
    ("MUNCLE", "Maternal uncle"),
    ("PUNCLE", "Paternal uncle"),
    ("PRN", "Parent"),
    ("FTH", "Father"),
    ("NFTH", "Father"),
    ("NPRN", "Parent"),
    ("MTH", "Mother"),
    ("NMTH", "Mother"),
    ("ADOPTF", "Adoptive father"),
    ("ADOPTM", "Adoptive mother"),
    ("STPFTH", "Stepfather"),
    ("STPMTH", "Stepmother"),
    ("SIB", "Sibling"),
    ("BRO", "Brother"),
    ("NBRO", "Brother"),
    ("SIS", "Sister"),
    ("NSIS", "Sister"),
    ("HSIB", "Half-sibling"),
    ("HBRO", "Half-brother"),
    ("HSIS", "Half-sister"),
    ("TWIN", "Twin"),
    ("TWINBRO", "Twin brother"),
    ("TWINSIS", "Twin sister"),
    ("FTWIN", "Fraternal twin"),
    ("ITWIN", "Identical twin"),
    ("STPSIB", "Stepsibling"),
    ("STPBRO", "Stepbrother"),
    ("STPSIS", "Stepsister"),
    ("SPS", "Spouse"),
    ("HUSB", "Husband"),
    ("WIFE", "Wife"),
];

/// The system of the RoleCode, as FHIR and C-CDA name it
pub const ROLE_CODE: &str = "http://terminology.hl7.org/CodeSystem/v3-RoleCode";
pub const ROLE_OID: &str = "2.16.840.1.113883.5.111";

/// The code of a relation in plain words, in any case: the first that says it
pub fn relation_code(word: &str) -> Option<&'static str> {
    let word = lower(word);
    RELATIONS
        .iter()
        .find(|(_, said)| lower(said) == word)
        .map(|(code, _)| *code)
}

/// What a relative is to the person, in plain words: the RoleCode's word, else what the record says
pub fn relation_word(code: &str, said: &str) -> String {
    let code = upper(&join_words(code));
    let word = RELATIONS
        .iter()
        .find(|(c, _)| *c == code)
        .map_or_else(|| join_words(said), |(_, word)| (*word).to_owned());
    if word.is_empty() {
        return "Relative".to_owned();
    }
    let head = first(&word, 1);
    let rest = word.get(head.len()..).unwrap_or_default();
    format!("{}{rest}", upper(head))
}

/// A condition a relative had, as the record says it
#[derive(Clone, Copy, Default)]
pub struct Condition<'a> {
    pub name: &'a str,
    pub code: &'a str,
    pub system: &'a str,
    /// The age it began at, as text ("52", "18 months")
    pub onset: &'a str,
    pub note: &'a str,
    /// It contributed to their death
    pub death: bool,
}

/// One relative and what the records say they had
#[derive(Clone, Copy, Default)]
pub struct Relative<'a> {
    pub relation: &'a str,
    pub conditions: &'a [Condition<'a>],
    pub name: &'a str,
    /// They have died, or are living; none where the record doesn't say
    pub deceased: Option<bool>,
    pub death_age: &'a str,
    pub note: &'a str,
    /// When it was recorded
    pub date: Option<&'a str>,
    pub src: &'a str,
    /// Their RoleCode, when given
    pub code: &'a str,
}

/// Puts the words in, on one line, where there are any
fn put(object: &mut Object, key: &'static str, words: &str) {
    let words = join_words(words);
    if !words.is_empty() {
        object.insert(key, text(words));
    }
}

/// An entry of `familyHistory`: facts as recorded, nothing worked out from them
pub fn family_member(r: &Relative) -> Object {
    let mut relation = join_words(r.relation);
    if relation.is_empty() {
        "Relative".clone_into(&mut relation);
    }
    let mut out = Object::from([("relation", text(relation))]);
    let code = upper(&join_words(r.code));
    put(&mut out, "code", &code);
    put(&mut out, "name", r.name);
    let conditions = r
        .conditions
        .iter()
        .filter(|c| !join_words(c.name).is_empty())
        .map(|c| {
            let mut x = Object::new();
            put(&mut x, "name", c.name);
            put(&mut x, "code", c.code);
            put(&mut x, "system", c.system);
            put(&mut x, "onset", c.onset);
            if !strip(c.note).is_empty() {
                x.insert("note", text(strip(c.note)));
            }
            if c.death {
                x.insert("death", Value::Bool(true));
            }
            Value::Object(x)
        })
        .collect();
    out.insert("conditions", Value::Array(conditions));
    if let Some(deceased) = r.deceased {
        out.insert("deceased", Value::Bool(deceased));
    }
    let age = join_words(r.death_age);
    if !age.is_empty() {
        out.insert("deceased", Value::Bool(true));
        out.insert("deathAge", text(age));
    }
    if !strip(r.note).is_empty() {
        out.insert("note", text(strip(r.note)));
    }
    if let Some(date) = r.date.filter(|date| !date.is_empty()) {
        out.insert("date", text(date));
    }
    put(&mut out, "src", r.src);
    out
}

/// An age as the records give it, as text: in years bare ("52"), in any other unit with it ("18 months")
pub fn age_text(value: &Value, unit: &str) -> String {
    match value {
        Value::Null | Value::Bool(_) => String::new(),
        Value::Float(x) | Value::Decimal(x, _) => age_text_of(&format_g(*x, 6), unit),
        value => age_text_of(&py_str(value), unit),
    }
}

/// [`age_text`] of an age written as text
pub fn age_text_of(value: &str, unit: &str) -> String {
    let v = strip(value);
    if v.is_empty() {
        return String::new();
    }
    let unit = lower(&join_words(unit));
    let word = match unit.as_str() {
        "" | "a" | "yr" | "yrs" | "year" | "years" | "y" | "ann" => return v.to_owned(),
        "mo" | "month" => "months",
        "wk" | "week" => "weeks",
        "d" | "day" => "days",
        other => other,
    };
    format!("{v} {word}")
}

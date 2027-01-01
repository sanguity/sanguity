//! Immunizations and family history, in the one shape every importer writes

use pycompat::json::{Object, Value};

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
    (String::new(), String::new(), Object::new())
}

/// The dose number as recorded, with the series' number of doses when given: "2", "2 of 3"
pub fn dose_text(number: &str, of: &str) -> String {
    String::new()
}

/// The system of the RoleCode, as FHIR and C-CDA name it
pub const ROLE_CODE: &str = "http://terminology.hl7.org/CodeSystem/v3-RoleCode";

pub const ROLE_OID: &str = "2.16.840.1.113883.5.111";

/// The code of a relation in plain words, in any case: the first that says it
pub fn relation_code(word: &str) -> Option<&'static str> {
    None
}

/// What a relative is to the person, in plain words: the RoleCode's word, else what the record says
pub fn relation_word(code: &str, said: &str) -> String {
    String::new()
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

/// An entry of `familyHistory`: facts as recorded, nothing worked out from them
pub fn family_member(r: &Relative) -> Object {
    Object::new()
}

/// An age as the records give it, as text: in years bare ("52"), in any other unit with it ("18 months")
pub fn age_text(value: &Value, unit: &str) -> String {
    String::new()
}

/// [`age_text`] of an age written as text
pub fn age_text_of(value: &str, unit: &str) -> String {
    String::new()
}

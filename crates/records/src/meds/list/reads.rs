//! What is read of a medication: the times it was taken, what is listed beside it, and what a fill or a schedule line is
//! checked against

use pycompat::date::Date;

use super::{HiddenMed, Med, Span};

/// Said wherever more than one strength of a medication is listed as current
pub const SEVERAL: &str = "";
/// Said where the one listed as current is an earlier one than a strength since stopped
pub const LATER: &str = "";
/// Said where they're of one strength, with other instructions
pub const DIRECTIONS: &str = "";
/// Said where both
pub const BOTH: &str = "";

/// A time the person started a medication again after a stop
#[derive(Clone, PartialEq, Eq)]
pub struct Restart {
    /// The last day before, where someone gave that day
    pub stopped: Option<String>,
    pub again: String,
}

/// A strength the records say was taken on a day
#[derive(Clone, PartialEq, Eq)]
pub struct TakenStrength {
    pub strength: String,
    /// The day of its latest record that said it had stopped
    pub stopped: Option<String>,
    /// The end planned
    pub end: Option<String>,
}

/// What the records say of a medication on a day, as a schedule line keeps it
#[derive(Clone, PartialEq, Eq)]
pub struct Taken {
    /// The day of the latest record
    pub latest: String,
    /// The latest first
    pub taken: Vec<TakenStrength>,
}

/// The times a medication was taken, each from a day to a day, or none while it's taken
pub fn periods(_med: &Med) -> Vec<(String, Option<String>)> {
    Vec::new()
}

/// The days between those times: the first and last of each gap
pub fn gaps(_med: &Med) -> Vec<(String, String)> {
    Vec::new()
}

/// The times the person started it again after a stop
pub fn restarts(_med: &Med) -> Vec<Restart> {
    Vec::new()
}

/// The other spans to list as current beside the one it's known by
pub fn beside(_spans: &[Span]) -> Vec<&Span> {
    Vec::new()
}

/// What's said beside the spans of a medication listed as current on `day`
pub fn unsure(_med: &Med, _listed: &[&Span], _day: Date) -> Option<&'static str> {
    None
}

/// The listings to say of a medication, the one with the newest record first
pub fn newest_first<'a>(_listed: &[&'a Span], _spans: &[Span]) -> Vec<&'a Span> {
    Vec::new()
}

/// The instructions of the listing it's known by, and of each listed together with it that's current on `day`
pub fn each_directions(_spans: &[Span], _day: Date) -> Vec<&str> {
    Vec::new()
}

/// [`each_directions`] in words
pub fn directions(_spans: &[Span], _day: Date) -> String {
    String::new()
}

/// The strength the person typed in, where it's for the listing it's known by
pub fn typed_strength(_med: &Med) -> String {
    String::new()
}

/// What the records say of the medication on `day`, none with no listing: `as_known`
pub fn taken_on(_med: &Med, _day: Date) -> Option<Taken> {
    None
}

/// Whether the strength `title` (a fill's) gives stopped on or after `since`, as its records have it on `day`; none where
/// they say it stopped and not when
pub fn stopped_since(_med: &Med, _title: &str, _since: Date, _day: Date) -> Option<bool> {
    None
}

/// Whether `title` gives the strength of a listing that's current on `day`, and not one that has stopped
pub fn strength_current(_med: &Med, _title: &str, _day: Date) -> bool {
    false
}

/// Its records, oldest first, its listings after every fill
pub fn ids_of(_med: &Med) -> Vec<i64> {
    Vec::new()
}

/// A medication's name without its strength or form
pub fn bare_name(_name: &str) -> String {
    String::new()
}

/// Whether a name is one of a medication hidden by hand
pub fn hidden_test(_hidden: &[HiddenMed]) -> impl Fn(&str) -> bool + use<> {
    |_: &str| false
}

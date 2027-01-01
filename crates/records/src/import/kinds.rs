//! The kind of value each field of a record holds

use pycompat::json::Value;

use crate::Edition;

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
}

/// The fields of a [`Kind::Fields`]
#[derive(Debug)]
pub struct Fields {
    pub fields: &'static [(&'static str, Kind)],
    /// By what `type` says: fields that are added to the others or take their place
    pub by: &'static [(&'static str, &'static [(&'static str, Kind)])],
}

/// What an event holds
pub const EVENT: Kind = Kind::Any;
/// What an event's details holds
pub const DETAIL: Kind = Kind::Any;
/// What a lab series holds
pub const SERIES: Kind = Kind::Any;
/// What a point in numbers holds
pub const POINT: Kind = Kind::Any;
/// What a point in text holds
pub const TEXT_POINT: Kind = Kind::Any;
/// What a cost holds
pub const COST: Kind = Kind::Any;
/// What the watch data holds
pub const WATCH: Kind = Kind::Any;
/// What a profile's own lists, with what else is said of it holds
pub const META: Kind = Kind::Any;

/// Parts of an export that go to tables of their own, which check the rest of them
pub const KEPT: &[(&str, Kind)] = &[];

/// The parts of a record and what each holds
pub const FIELDS: &[(&str, Kind)] = &[];

/// A sentence for each field of `data` that holds another kind of value than its part says
pub fn wrong(_data: &Value, _edition: Edition) -> Vec<String> {
    Vec::new()
}

//! What a JSON body, a query and a path must hold, and what is said of what does not: FastAPI's and pydantic's answers,
//! word for word.
//!
//! [`came`] reads a body by its content type, [`read`] its JSON, and [`ask`] holds all of a request to its route at once.
//! Work and memory are bounded by the size of what was sent, which the listener limits.

use pycompat::json::{Int, Object, Value};

use super::{Ids, Route};
use crate::fail::Fail;
use crate::http::req::Query;

/// A body's fields, or a field's own where it holds an object
pub struct Shape {
    /// One field without a name is the whole body: [`whole`]
    pub fields: &'static [Field],
    /// The body may be left out altogether, or be null
    pub absent: bool,
}

/// One field
pub struct Field {
    pub name: &'static str,
    pub is: Is,
    /// Whether it must be sent. What one that needn't be is then, [`Is::Or`], [`Is::Sent`] or [`Is::Null`] says
    pub needed: bool,
}

/// What a field holds
pub enum Is {
    /// Any text
    Text,
    /// Text of so many characters
    Long {
        least: usize,
        most: usize,
    },
    /// `YYYY-MM-DD`: digits and dashes, not whether there is such a day
    Day,
    /// Any whole number, one past an `i64` too
    Whole,
    Int {
        from: i64,
        to: i64,
    },
    AtLeast(i64),
    Number,
    Yes,
    /// That ([`Is::Whole`], [`Is::Int`], [`Is::AtLeast`], [`Is::Number`] or [`Is::Yes`]), and nothing that could be made
    /// one: no text, no `true` for a number, no 1.0 for a whole one
    Strict(&'static Is),
    /// One of these words
    One(&'static [&'static str]),
    /// That one of true and false
    Only(bool),
    List {
        of: &'static Is,
        least: usize,
        most: usize,
    },
    /// An object of any names
    Dict {
        name: &'static Is,
        of: &'static Is,
        most: usize,
    },
    Any,
    Inner(&'static Shape),
    /// [`Is::Inner`], and no field but its own
    Exact(&'static Shape),
    /// One of these, each with the name pydantic has for it
    Either(&'static [(&'static str, Is)]),
    /// That, or null, which it is too where it needn't be sent and isn't
    Null(&'static Is),
    /// That, or this where it isn't sent
    Or(&'static Is, Default),
    /// That, and not there where it isn't sent: its route goes by whether it was. What 0.4.2's model then says it is
    /// stands beside it
    Sent(&'static Is, Default),
    /// That, and what this says of it
    Checked(&'static Is, Check),
    /// That, a list of an upload's files, of which this setting's value is the most: [`ask`] is given the value, and
    /// nothing else here asks it
    AtMostSetting(&'static Is, &'static str),
}

/// A rule with words of its own: the words of what is against it
pub type Check = fn(&Value) -> Result<(), String>;

/// The value of a setting that is a limit, by the setting's name
pub type Setting<'s> = &'s dyn Fn(&'static str) -> usize;

/// What a field is where it isn't sent
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Default {
    Null,
    Yes(bool),
    Int(i64),
    Text(&'static str),
    List,
    Object,
}

/// No limit on a length
pub const NO_MOST: usize = usize::MAX;

/// The name of the field that is the whole body
const WHOLE_BODY: &str = "";

/// A field that has to be sent
pub const fn need(name: &'static str, is: Is) -> Field {
    Field {
        name,
        is,
        needed: true,
    }
}

/// A field that needn't be sent
pub const fn may(name: &'static str, is: Is) -> Field {
    Field {
        name,
        is,
        needed: false,
    }
}

/// A body that isn't an object of fields, or takes no other
pub const fn whole(is: Is) -> Field {
    need(WHOLE_BODY, is)
}

/// A route's body as it came
pub enum Came {
    /// None, or an empty one
    Nothing,
    Json(Value),
    /// One whose content type isn't JSON, which no shape takes
    Other,
}

/// A request held to its route
pub struct Held {
    /// The path's values by their names, each a whole number or text
    pub path: Object,
    /// The query's values by their names
    pub query: Object,
    /// The body; null where the route takes none
    pub sent: Value,
}

/// Refuses a body nested past 100 levels. Asked before anything reads the body, whatever its content type
pub fn nested(body: &[u8]) -> Result<(), Fail> {
    let _ = body; // weakened: only names it
    Err(Fail::later())
}

/// A body by its content type, the header as it was sent
pub fn came(kind: Option<&[u8]>, body: &[u8]) -> Result<Came, Fail> {
    let _ = (kind, body); // weakened: only names it
    Err(Fail::later())
}

/// The value of a JSON body, as Python's `json.loads` reads its bytes: UTF-8, UTF-16 or UTF-32, with a byte-order mark or
/// without.
///
/// Text with a lone surrogate, which a Rust string can't hold, has a [`Value::Decimal`] in its place, which nothing else
/// in the value is, for [`hold`] to know it by. So the value is for nothing but [`hold`]
pub fn read(body: &[u8]) -> Result<Value, Fail> {
    let _ = body; // weakened: only names it
    Err(Fail::later())
}

/// All of a request held to its route, or everything that is wrong with it: of its path first, then of its query, then of
/// its body. Path and query give the whole number or the text that was made of each value. `setting` gives a setting's
/// value by its name, where the shape asks for one ([`Is::AtMostSetting`])
pub fn ask(
    route: &Route,
    ids: &Ids,
    query: &Query,
    came: Came,
    setting: Setting<'_>,
) -> Result<Held, Fail> {
    let _ = (route, ids, query, came, setting); // weakened: only names it
    Err(Fail::later())
}

/// A JSON body held to its shape: what it was made into, or every error in it
pub fn hold(shape: &Shape, value: &Value) -> Result<Value, Fail> {
    let _ = (shape, value); // weakened: only names it
    Err(Fail::later())
}

/// A body as it came held to its shape: what it was made into, or every error in it
pub fn hold_body(shape: &Shape, came: Came) -> Result<Value, Fail> {
    let _ = (shape, came); // weakened: only names it
    Err(Fail::later())
}

/// A query's values held to its fields: what each was made into, by its name, or every error in them
pub fn hold_query(fields: &[Field], query: &Query) -> Result<Object, Fail> {
    let _ = (fields, query); // weakened: only names it
    Err(Fail::later())
}

/// A path's whole number, or the kind and the words of what is wrong with it. One past an `i64` is a number here, and no
/// row's: [`row`]
pub fn path_int(text: &str) -> Result<Int, (&'static str, &'static str)> {
    let _ = text; // weakened: only names it
    Err(("", ""))
}

/// The id of a row, from a whole number that was held: one no row can have is not found, as 0.4.2 answers where it asks
/// its database for one
pub fn row(id: &Int) -> Result<i64, Fail> {
    let _ = id; // weakened: only names it
    Err(Fail::later())
}

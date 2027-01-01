//! What a parse read, and how it is given out a piece at a time

use std::borrow::Cow;
use std::fmt;

use pycompat::json::Value;

use crate::labs::build::LabData;

/// What a parse read
#[derive(PartialEq)]
pub enum Data {
    /// A tree of values, held whole
    Value(Value),
    /// A lab spreadsheet's results, held as read
    Labs(LabData),
}

impl Data {
    /// The data as the app loads it, made as it is walked
    pub fn node(&self) -> Node<'_> {
        match self {
            Data::Value(value) => Node::Value(Cow::Borrowed(value)),
            Data::Labs(labs) => labs.node(),
        }
    }
}

/// The kind and counts, no text
impl fmt::Debug for Data {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Data::Value(_) => f.write_str("Value"),
            Data::Labs(labs) => labs.fmt(f),
        }
    }
}

/// The items of a list, each made when asked for
pub type Items<'a> = Box<dyn ExactSizeIterator<Item = Node<'a>> + 'a>;

/// The entries of an object, in order
pub type Entries<'a> = Box<dyn ExactSizeIterator<Item = (Cow<'a, str>, Node<'a>)> + 'a>;

/// A part of the data: a value, or a list or object whose parts are made one at a time
pub enum Node<'a> {
    Value(Cow<'a, Value>),
    List(Items<'a>),
    Map(Entries<'a>),
}

impl<'a> Node<'a> {
    /// The entries of a part that is an object, each made as it is walked; none of anything else
    pub(in crate::import) fn entries(self) -> Entries<'a> {
        match self {
            Node::Map(entries) => entries,
            Node::Value(Cow::Borrowed(Value::Object(map))) => Box::new(
                map.iter()
                    .map(|(k, v)| (Cow::Borrowed(k.as_str()), Node::Value(Cow::Borrowed(v)))),
            ),
            _ => Box::new(std::iter::empty()),
        }
    }

    /// `each` of the items of a part that is a list, each made as it is walked; of anything else none
    pub(in crate::import) fn each_item(self, mut each: impl FnMut(Node<'a>)) {
        match self {
            Node::List(items) => items.for_each(each),
            Node::Value(Cow::Borrowed(Value::Array(items))) => {
                let items = items.iter().map(|v| Node::Value(Cow::Borrowed(v)));
                items.for_each(each);
            }
            Node::Value(Cow::Owned(Value::Array(items))) => {
                for item in items {
                    each(Node::Value(Cow::Owned(item)));
                }
            }
            _ => {}
        }
    }

    /// The whole part as one value. It takes several times the memory of what it is made of.
    pub fn into_value(self) -> Value {
        match self {
            Node::Value(value) => value.into_owned(),
            Node::List(items) => Value::Array(items.map(Node::into_value).collect()),
            Node::Map(entries) => Value::Object(
                entries
                    .map(|(key, node)| (key.into_owned(), node.into_value()))
                    .collect(),
            ),
        }
    }
}

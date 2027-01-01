//! A whole document as a tree, its elements in one list in the order they begin, with text and tail as Python's
//! ElementTree has them

use std::io::Read;

use std::marker::PhantomData;

use super::{Name, Rules, XmlError};
use crate::import::Budget;

/// What 0.4.2 estimates a tree takes: for an element, for its having attributes, for each of those, and for a piece of
/// text beside its characters (each 1 byte, or 4 in a piece that isn't all ASCII)
#[derive(Clone, Copy, Debug)]
pub struct Cost {
    pub element: u64,
    pub attributes: u64,
    pub attribute: u64,
    pub text: u64,
}

impl Cost {
    /// As for a C-CDA document
    pub const CCDA: Cost = Cost {
        element: 100,
        attributes: 300,
        attribute: 64,
        text: 80,
    };
}

#[derive(Default)]
pub struct Tree;

/// Reads one document whole. Its estimate by `cost` may come to [`crate::import::Limits::tree_estimate`]; what the
/// tree takes is held in `b`, and [`Tree::held`] says how much that was.
///
/// `stop` is told of each element as it begins, and of how many are open with it (the document's element is the
/// first). Where it says so, that element and all after it are left unread, and those open end as they stand.
pub fn tree<R: Read>(
    _r: R,
    _rules: Rules,
    _cost: Cost,
    _b: &mut Budget,
    _stop: impl FnMut(Name<'_>, usize) -> bool,
) -> Result<Tree, XmlError> {
    Ok(Tree)
}

impl Tree {
    /// The document's element; none only in a tree that was not read
    pub fn root(&self) -> Option<Element<'_>> {
        None
    }

    /// The bytes held in the budget for this tree
    pub fn held(&self) -> usize {
        0
    }
}

#[derive(Clone, Copy)]
pub struct Element<'a> {
    tree: PhantomData<&'a Tree>,
}

/// Whether [`Element::find`] and [`Element::find_all`] understand `path`: names or `*` parted by `/` or `//`, each
/// with at most one `[@name='value']`, its value in either quote. A path they don't understand finds nothing.
pub fn understood(_path: &str) -> bool {
    false
}

impl<'a> Element<'a> {
    pub fn name(self) -> Name<'a> {
        Name::new(None, "", 0)
    }

    /// Whether its name is `tag`, written `{namespace}name`, or `name` alone where it has none
    pub fn is(self, _tag: &str) -> bool {
        false
    }

    /// The value of the attribute written `{namespace}name`, or `name` alone where it has none
    pub fn attr(self, _name: &str) -> Option<&'a str> {
        None
    }

    pub fn attrs(self) -> impl Iterator<Item = (Name<'a>, &'a str)> {
        std::iter::empty()
    }

    /// What stands inside it before its first element
    pub fn text(self) -> &'a str {
        ""
    }

    /// What follows it, before the next element or its parent's end
    pub fn tail(self) -> &'a str {
        ""
    }

    pub fn children(self) -> impl Iterator<Item = Element<'a>> {
        std::iter::empty()
    }

    /// It and every element inside it, in the order they begin
    pub fn iter(self) -> impl Iterator<Item = Element<'a>> {
        std::iter::empty()
    }

    /// Every element the path names, in ElementTree's order. `*` is any name.
    pub fn find_all<'p>(self, _path: &'p str) -> Box<dyn Iterator<Item = Element<'a>> + 'p>
    where
        'a: 'p,
    {
        Box::new(std::iter::empty())
    }

    pub fn find(self, _path: &str) -> Option<Element<'a>> {
        None
    }

    /// All the text inside it, as ElementTree's `itertext` joined
    pub fn all_text(self) -> String {
        String::new()
    }
}

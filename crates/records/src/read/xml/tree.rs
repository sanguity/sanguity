//! A whole document as a tree, its elements in one list in the order they begin, with text and tail as Python's
//! ElementTree has them

use std::collections::HashSet;
use std::io::Read;
use std::ops::Range;
use std::rc::Rc;

use super::{Event, Name, Reader, Rules, XmlError};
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

struct Node {
    ns: Option<Rc<str>>,
    name: Box<str>,
    local: usize,
    attrs: Range<usize>,
    text: String,
    tail: String,
    /// After the last element inside this one
    end: usize,
}

struct Attribute {
    ns: Option<Rc<str>>,
    name: Box<str>,
    local: usize,
    value: Box<str>,
}

#[derive(Default)]
pub struct Tree {
    nodes: Vec<Node>,
    attrs: Vec<Attribute>,
    held: usize,
}

/// Reads one document whole. Its estimate by `cost` may come to [`crate::import::Limits::tree_estimate`]; what the
/// tree takes is held in `b`, and [`Tree::held`] says how much that was.
///
/// While it reads, what the reader holds is held in `b` too, and of the tree each namespace once.
///
/// `stop` is told of each element as it begins, and of how many are open with it (the document's element is the
/// first). Where it says so, that element and all after it are left unread, and those open end as they stand.
pub fn tree<R: Read>(
    r: R,
    rules: Rules,
    cost: Cost,
    b: &mut Budget,
    stop: impl FnMut(Name<'_>, usize) -> bool,
) -> Result<Tree, XmlError> {
    let mut tree = Tree::default();
    let mut reading = 0;
    let filled = fill(
        &mut tree,
        Reader::new(r, rules),
        cost,
        b,
        &mut reading,
        stop,
    );
    b.release(reading);
    match filled {
        Ok(()) => Ok(tree),
        Err(e) => {
            b.release(tree.held);
            Err(e)
        }
    }
}

fn fill<R: Read>(
    tree: &mut Tree,
    mut reader: Reader<R>,
    cost: Cost,
    b: &mut Budget,
    reading: &mut usize,
    mut stop: impl FnMut(Name<'_>, usize) -> bool,
) -> Result<(), XmlError> {
    let mut left = b.limits().tree_estimate;
    let mut spend = |n: u64| {
        left = left.checked_sub(n).ok_or(XmlError::TooLarge)?;
        Ok(())
    };
    let over = |_| XmlError::OverLimit;
    // the elements still open, and of each the last child that has ended
    let mut open: Vec<(usize, Option<usize>)> = Vec::new();
    // the namespaces held for the tree; it keeps each, so its address stands for it
    let mut namespaces: HashSet<*const u8> = HashSet::new();
    loop {
        let now = reader.held();
        if now > *reading {
            b.hold(now - *reading).map_err(over)?;
        } else {
            b.release(*reading - now);
        }
        *reading = now;
        let Some(event) = reader.next()? else {
            break;
        };
        match event {
            Event::Start { name, attrs, .. } => {
                if stop(name, open.len() + 1) {
                    break;
                }
                let n = u64::try_from(attrs.len()).unwrap_or(u64::MAX);
                spend(cost.element)?;
                if n > 0 {
                    spend(
                        cost.attributes
                            .saturating_add(cost.attribute.saturating_mul(n)),
                    )?;
                }
                b.cells(1 + attrs.len()).map_err(over)?;
                let from = tree.attrs.len();
                let mut bytes = size_of::<Node>() + name.qualified().len();
                let mut first = |ns: &Option<Rc<str>>| match ns {
                    Some(ns) if namespaces.insert(Rc::as_ptr(ns).cast()) => ns.len() + 64,
                    _ => 0,
                };
                let mut uris = first(&name.shared_ns());
                for (attr, value) in attrs.iter() {
                    uris += first(&attr.shared_ns());
                    bytes += size_of::<Attribute>() + attr.qualified().len() + value.len();
                    tree.attrs.push(Attribute {
                        ns: attr.shared_ns(),
                        name: attr.qualified().into(),
                        local: attr.local_at(),
                        value: value.into(),
                    });
                }
                // a list holds up to twice what is in it, and for a moment both the old and the new
                let held = bytes.saturating_mul(2).saturating_add(uris);
                b.hold(held).map_err(over)?;
                tree.held += held;
                open.push((tree.nodes.len(), None));
                tree.nodes.push(Node {
                    ns: name.shared_ns(),
                    name: name.qualified().into(),
                    local: name.local_at(),
                    attrs: from..tree.attrs.len(),
                    text: String::new(),
                    tail: String::new(),
                    end: 0,
                });
            }
            Event::Text { text, .. } => {
                let width = if text.is_ascii() { 1 } else { 4 };
                let chars = u64::try_from(text.chars().count()).unwrap_or(u64::MAX);
                spend(cost.text.saturating_add(chars.saturating_mul(width)))?;
                b.cells(1).map_err(over)?;
                let Some(&(parent, child)) = open.last() else {
                    continue;
                };
                let at = child.unwrap_or(parent);
                if let Some(node) = tree.nodes.get_mut(at) {
                    let to = if child.is_some() {
                        &mut node.tail
                    } else {
                        &mut node.text
                    };
                    let had = to.capacity();
                    to.push_str(&text);
                    let more = to.capacity() - had;
                    b.hold(more).map_err(over)?;
                    tree.held += more;
                }
            }
            Event::End { .. } => {
                let Some((at, _)) = open.pop() else {
                    continue;
                };
                let end = tree.nodes.len();
                if let Some(node) = tree.nodes.get_mut(at) {
                    node.end = end;
                }
                if let Some(parent) = open.last_mut() {
                    parent.1 = Some(at);
                }
            }
        }
    }
    let end = tree.nodes.len();
    for (at, _) in open {
        if let Some(node) = tree.nodes.get_mut(at) {
            node.end = end;
        }
    }
    Ok(())
}

impl Tree {
    /// The document's element; none only where the reading was stopped before it
    pub fn root(&self) -> Option<Element<'_>> {
        self.element(0)
    }

    /// The bytes held in the budget for this tree
    pub fn held(&self) -> usize {
        self.held
    }

    fn element(&self, at: usize) -> Option<Element<'_>> {
        self.nodes.get(at).map(|node| Element {
            tree: self,
            node,
            at,
        })
    }
}

#[derive(Clone, Copy)]
pub struct Element<'a> {
    tree: &'a Tree,
    node: &'a Node,
    at: usize,
}

/// Whether [`Element::find`] and [`Element::find_all`] understand `path`: names or `*` parted by `/` or `//`, each
/// with at most one `[@name='value']`, its value in either quote. A path they don't understand finds nothing.
pub fn understood(path: &str) -> bool {
    parts(path).is_some()
}

/// One step of a path: any descendant or only a child, the name, and an attribute it must have with its value
#[derive(Clone, Copy)]
struct Part<'p> {
    deep: bool,
    tag: &'p str,
    when: Option<(&'p str, &'p str)>,
}

/// The steps of a path such as `{urn}a/{urn}b` or `.//{urn}c[@k='v']`, or none where it isn't understood: a `/` or a
/// bracket inside braces is the namespace's, and inside quotes the value's
fn parts(path: &str) -> Option<Vec<Part<'_>>> {
    let mut found = Vec::new();
    let (mut from, mut braces, mut quote, mut deep) = (0, false, None, false);
    let mut condition = None;
    for (at, c) in path.char_indices().chain([(path.len(), '/')]) {
        let end = at == path.len();
        if end && (braces || quote.is_some()) {
            return None;
        }
        match c {
            _ if quote == Some(c) => quote = None,
            _ if quote.is_some() => {}
            '}' => braces = false,
            _ if braces => {}
            '{' => braces = true,
            '\'' | '"' if condition.is_some() => quote = Some(c),
            '[' if condition.is_none() => condition = Some(at),
            '/' => {
                let step = path.get(from..at)?;
                let (tag, when) = match condition.take() {
                    Some(open) => {
                        let when = path.get(open..at)?;
                        (path.get(from..open)?, Some(condition_of(when)?))
                    }
                    None => (step, None),
                };
                match tag {
                    "" if when.is_none() => deep = from > 0,
                    "." if when.is_none() => {}
                    "" | "." | ".." => return None,
                    tag if is_a_name(tag) => {
                        found.push(Part { deep, tag, when });
                        deep = false;
                    }
                    _ => return None,
                }
                from = at + 1;
            }
            _ => {}
        }
    }
    // the end is a `/` like another, so a bracket left open has failed as a condition
    Some(found)
}

/// The attribute and value of `[@name='value']`
fn condition_of(written: &str) -> Option<(&str, &str)> {
    let inside = written.strip_prefix("[@")?.strip_suffix(']')?;
    let (name, value) = inside.split_once('=')?;
    let quote = value.chars().next().filter(|&c| c == '\'' || c == '"')?;
    let value = value.strip_prefix(quote)?.strip_suffix(quote)?;
    (is_a_name(name) && !value.contains(quote)).then_some((name, value))
}

/// Whether nothing of a path's own signs stands in a name, outside its braces
fn is_a_name(name: &str) -> bool {
    let local = match name.strip_prefix('{') {
        Some(rest) => rest.split_once('}').map_or("", |(_, local)| local),
        None => name,
    };
    !local.is_empty() && !local.contains(['[', ']', '@', '=', '\'', '"', '{', '}', ' '])
}

impl<'a> Element<'a> {
    pub fn name(self) -> Name<'a> {
        Name::new(self.node.ns.as_ref(), &self.node.name, self.node.local)
    }

    /// Whether its name is `tag`, written `{namespace}name`, or `name` alone where it has none
    pub fn is(self, tag: &str) -> bool {
        self.name().matches(tag)
    }

    /// The value of the attribute written `{namespace}name`, or `name` alone where it has none
    pub fn attr(self, name: &str) -> Option<&'a str> {
        self.attrs().find(|(n, _)| n.matches(name)).map(|(_, v)| v)
    }

    pub fn attrs(self) -> impl Iterator<Item = (Name<'a>, &'a str)> {
        let all = self
            .tree
            .attrs
            .get(self.node.attrs.clone())
            .unwrap_or_default();
        all.iter()
            .map(|a| (Name::new(a.ns.as_ref(), &a.name, a.local), &*a.value))
    }

    /// What stands inside it before its first element
    pub fn text(self) -> &'a str {
        &self.node.text
    }

    /// What follows it, before the next element or its parent's end
    pub fn tail(self) -> &'a str {
        &self.node.tail
    }

    pub fn children(self) -> impl Iterator<Item = Element<'a>> {
        let tree = self.tree;
        let end = self.node.end;
        let first = tree.element(self.at + 1).filter(|e| e.at < end);
        std::iter::successors(first, move |e| {
            tree.element(e.node.end).filter(|next| next.at < end)
        })
    }

    /// It and every element inside it, in the order they begin
    pub fn iter(self) -> impl Iterator<Item = Element<'a>> {
        let tree = self.tree;
        (self.at..self.node.end).filter_map(move |at| tree.element(at))
    }

    /// Every element the path names, in ElementTree's order. `*` is any name.
    pub fn find_all<'p>(self, path: &'p str) -> Box<dyn Iterator<Item = Element<'a>> + 'p>
    where
        'a: 'p,
    {
        let mut found: Box<dyn Iterator<Item = Element<'a>> + 'p> = Box::new(std::iter::once(self));
        let Some(parts) = parts(path) else {
            return Box::new(std::iter::empty());
        };
        for Part { deep, tag, when } in parts {
            let named = move |e: &Element<'a>| {
                (tag == "*" || e.is(tag))
                    && when.is_none_or(|(name, value)| e.attr(name) == Some(value))
            };
            found = Box::new(found.flat_map(
                move |e| -> Box<dyn Iterator<Item = Element<'a>> + 'p> {
                    if deep {
                        Box::new(e.iter().skip(1).filter(named))
                    } else {
                        Box::new(e.children().filter(named))
                    }
                },
            ));
        }
        found
    }

    pub fn find(self, path: &str) -> Option<Element<'a>> {
        self.find_all(path).next()
    }

    /// How many elements it is: itself and those inside it
    pub fn size(self) -> usize {
        self.node.end - self.at
    }

    /// The bytes of [`Element::all_text`]
    pub(crate) fn text_len(self) -> usize {
        let within = self.iter().skip(1).map(|e| e.text().len() + e.tail().len());
        self.text().len() + within.sum::<usize>()
    }

    /// All the text inside it, as ElementTree's `itertext` joined
    pub fn all_text(self) -> String {
        let mut out = String::with_capacity(self.text_len());
        // the elements entered and not yet left, each with where it ends
        let mut inside: Vec<Element<'a>> = Vec::new();
        for e in self.iter() {
            while let Some(done) = inside.pop_if(|open| open.node.end <= e.at) {
                out.push_str(done.tail());
            }
            out.push_str(e.text());
            inside.push(e);
        }
        while let Some(done) = inside.pop() {
            if done.at != self.at {
                out.push_str(done.tail());
            }
        }
        out
    }
}

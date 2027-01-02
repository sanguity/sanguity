//! A PDF's objects as pypdf 7.4.1 reads them from their bytes

use indexmap::IndexMap;
use std::rc::Rc;

use super::PdfError;
use crate::import::Budget;

/// A name, with its `/`
#[derive(Clone)]
pub(crate) struct Name(Rc<str>);

impl From<&str> for Name {
    fn from(text: &str) -> Name {
        Name(text.into())
    }
}

impl Name {
    /// Whether it is `what`: no more of it is looked at than that has
    pub fn is(&self, what: &'static str) -> bool {
        let _ = what;
        false
    }

    pub fn text(&self, b: &mut Budget) -> Result<&Rc<str>, PdfError> {
        let _ = b;
        Ok(&self.0)
    }
}

/// A string's bytes
#[derive(Clone)]
pub(crate) struct Str(Rc<[u8]>);

impl From<Vec<u8>> for Str {
    fn from(bytes: Vec<u8>) -> Str {
        Str(bytes.into())
    }
}

impl Str {
    pub fn is_empty(&self) -> bool {
        true
    }

    pub fn len(&self) -> usize {
        0
    }

    /// Whether the two are one string of the file
    pub fn same(&self, other: &Str) -> bool {
        let _ = other;
        false
    }

    pub fn bytes(&self, b: &mut Budget) -> Result<&[u8], PdfError> {
        let _ = b;
        Ok(&self.0)
    }
}

#[derive(Clone, Default)]
pub(crate) struct Array(Rc<Vec<Obj>>);

impl From<Vec<Obj>> for Array {
    fn from(items: Vec<Obj>) -> Array {
        Array(Rc::new(items))
    }
}

impl Array {
    pub fn len(&self) -> usize {
        0
    }

    /// One of them, counted
    pub fn get(&self, at: usize, b: &mut Budget) -> Result<Option<&Obj>, PdfError> {
        let _ = (at, b);
        Ok(None)
    }

    pub fn first(&self) -> Option<&Obj> {
        None
    }

    /// All of them, each counted
    pub fn items(&self, b: &mut Budget) -> Result<&[Obj], PdfError> {
        let _ = b;
        Ok(&self.0)
    }
}

#[derive(Clone, Default)]
pub(crate) struct Dict(IndexMap<Rc<str>, Obj>);

impl Dict {
    pub fn get(&self, key: &'static str) -> Option<&Obj> {
        let _ = key;
        None
    }

    pub fn contains_key(&self, key: &'static str) -> bool {
        let _ = key;
        false
    }

    pub fn len(&self) -> usize {
        0
    }

    pub fn is_empty(&self) -> bool {
        true
    }

    /// The value of a key that the file names
    pub fn find(&self, key: &Name, b: &mut Budget) -> Result<Option<&Obj>, PdfError> {
        let _ = (key, b);
        Ok(None)
    }

    /// All the entries, each counted; a key is counted again where it is read
    pub fn entries<'a>(
        &'a self,
        b: &mut Budget,
    ) -> Result<impl Iterator<Item = (Name, &'a Obj)> + use<'a>, PdfError> {
        let _ = b;
        Ok(std::iter::empty())
    }

    pub fn insert(&mut self, key: &'static str, value: Obj) {
        let _ = (key, value);
    }

    /// Puts in a value for a key of the file's: where the key is there already, its value changes only with `over`
    pub fn put(
        &mut self,
        key: &Name,
        value: Obj,
        over: bool,
        b: &mut Budget,
    ) -> Result<(), PdfError> {
        let _ = (key, value, over, b);
        Ok(())
    }

    /// The same keys with other values
    pub fn try_map(
        &self,
        value: impl FnMut(&Obj) -> Result<Obj, PdfError>,
    ) -> Result<Dict, PdfError> {
        let _ = value;
        Ok(self.clone())
    }
}

/// A reference: the object's number and generation
pub(crate) type Id = (u32, u32);

#[derive(Clone, Default)]
pub(crate) enum Obj {
    #[default]
    Null,
    Bool(bool),
    Int(i64),
    Real(f64),
    Name(Name),
    Str(Str),
    Array(Array),
    Dict(Rc<Dict>),
    Stream(Rc<Stream>),
    Ref(Id),
}

/// A stream's dictionary and where its packed bytes are in the file
pub(crate) struct Stream {
    pub dict: Rc<Dict>,
    pub at: usize,
    pub len: usize,
    pub id: Id,
}

impl Obj {
    pub fn dict(&self) -> Option<&Rc<Dict>> {
        None
    }

    pub fn name(&self) -> Option<&Name> {
        None
    }

    /// Whether it is the name `what`
    pub fn is(&self, what: &'static str) -> bool {
        let _ = what;
        false
    }

    pub fn array(&self) -> Option<&Array> {
        None
    }

    /// A number; not a boolean
    pub fn number(&self) -> Option<f64> {
        None
    }

    pub fn int(&self) -> Option<i64> {
        None
    }
}

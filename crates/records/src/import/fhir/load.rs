//! The resources of an upload, and what refers to what: 0.4.2's `detect`, `_load`, `_latest` and `Index`

use std::borrow::Cow;
use std::hash::{Hash, Hasher};
use std::sync::Arc;

use pycompat::json::{Object, Value};

use super::FhirRefusal;
use crate::import::{Ask, Budget, Files, Rel, Stop, Warning};

mod index;
mod latest;

pub use latest::latest;

/// A resource, with what the Bundle it came in says of it
pub struct Resource {
    pub value: Object,
    /// The file it came from
    pub file: Arc<Rel>,
    /// Its entry's `fullUrl`
    pub full_url: Option<Value>,
    /// The date its Bundle says it was made
    pub bundled: Option<Arc<str>>,
}

impl Resource {
    /// A resource of its own, in no Bundle
    pub fn new(value: Object, file: Arc<Rel>) -> Resource {
        Resource {
            value,
            file,
            full_url: None,
            bundled: None,
        }
    }

    /// The server it came from: `meta.source`, else the base of an absolute `fullUrl`; "" when unknown
    pub fn server(&self) -> Result<String, FhirRefusal> {
        Ok(String::new())
    }

    /// Which version of its record it is: "server", "at" and "of", each where given
    pub fn version(&self) -> Result<Object, FhirRefusal> {
        Ok(Object::new())
    }
}

/// A record a reference names: 0.4.2's `Index.get` gives the very dict it holds, and parse tells records apart by
/// which dict that is (`id(o)`), keys them (`rkey(o)`) and looks "#id" up inside them.
///
/// Two hits are equal where they are the same record: a listed one by its place, a contained one by the object it is.
/// A record held twice over, in two resources or twice in one, is two records, however alike.
#[derive(Clone, Copy)]
pub enum Hit<'a> {
    /// `Set::resources` at this place
    Listed(usize),
    /// One held in the `contained` of a listed record, or of another held one. It is a record of its own with nothing
    /// of its holder's: it has no full URL, Bundle date or file of the holder's. Its key is [`Set::key`]'s, made from
    /// this object alone: "fhir:<type>/<id>" by its own id (so held records of one id share a key, whoever holds
    /// them), else by an identifier or the hash; in an upload from more than one server the server in that key is its
    /// own `meta.source`, else that of a "_fullUrl" the file writes in it, and none otherwise.
    Contained(&'a Object),
}

impl PartialEq for Hit<'_> {
    fn eq(&self, other: &Self) -> bool {
        match (self, other) {
            (Hit::Listed(a), Hit::Listed(b)) => a == b,
            (Hit::Contained(a), Hit::Contained(b)) => std::ptr::eq(*a, *b),
            _ => false,
        }
    }
}

impl Eq for Hit<'_> {}

impl Hash for Hit<'_> {
    fn hash<H: Hasher>(&self, state: &mut H) {
        match self {
            Hit::Listed(at) => (0_u8, at).hash(state),
            Hit::Contained(o) => (1_u8, std::ptr::from_ref(*o)).hash(state),
        }
    }
}

/// An upload's resources, and what their references name
pub struct Set {
    pub resources: Vec<Resource>,
    /// Resources from more than one server
    pub mixed: bool,
    pub warnings: Vec<Warning>,
    /// The files read
    pub took: Vec<Rel>,
    /// Files a warning says weren't read, with its words
    pub told: Vec<(Rel, Option<String>)>,
}

impl Set {
    /// What a Reference names: "Type/id" or a full URL among the upload's resources, or "#id" among the records that
    /// `owner` itself holds in `contained`
    pub fn get<'a>(
        &'a self,
        _reference: &Value,
        _owner: Option<Hit<'a>>,
    ) -> Result<Option<Hit<'a>>, FhirRefusal> {
        Ok(None)
    }

    /// The record found
    pub fn object<'a>(&'a self, _hit: Hit<'a>) -> Option<&'a Object> {
        None
    }

    /// The resource of a listed record, none for a held one
    pub fn resource(&self, _hit: Hit<'_>) -> Option<&Resource> {
        None
    }

    /// 0.4.2's `rkey` of a found record, `mixed` as [`Set::mixed`] says; the dates that making it finds not to be on
    /// the calendar go to `seen`
    pub fn key(
        &self,
        _hit: Hit<'_>,
        _mixed: bool,
        _seen: &mut Vec<String>,
    ) -> Result<String, FhirRefusal> {
        Ok(String::new())
    }

    /// The name a Reference shows
    pub fn name<'a>(
        &'a self,
        _reference: &Value,
        _owner: Option<Hit<'a>>,
        _b: &mut Budget,
    ) -> Result<Cow<'a, Value>, Stop> {
        Ok(Cow::Owned(Value::Str(String::new())))
    }
}

/// How sure it is that the upload is FHIR JSON, from 0 to 1
pub fn detect(_files: &Files, _a: &Ask, _b: &mut Budget) -> Result<f64, Stop> {
    Ok(0.0)
}

/// Every resource of the upload, each record once, ready to be looked up
pub fn load(_files: &Files, _a: &Ask, _b: &mut Budget) -> Result<Set, Stop> {
    Ok(Set {
        resources: Vec::new(),
        mixed: false,
        warnings: Vec::new(),
        took: Vec::new(),
        told: Vec::new(),
    })
}

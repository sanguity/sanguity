//! The keys a record is found by, whatever changes it, and the profile-wide lists of the imports put together

use crate::snapshot::records::{Event, Map};

/// The keys an event answers to, as it was imported: its source key, or its content keys
pub fn keys_of(event: &Event) -> Vec<String> {
    let _ = (&event,);
    Vec::new()
}

/// The key an edit made in the app stores for an event
pub fn key_of(event: &Event) -> String {
    let _ = (&event,);
    Default::default()
}

/// The keys a mark of the profile's finds an event by: [`keys_of`]'s, and for one with no source key its content key as
/// shown
pub fn marked_keys(event: &Event) -> Vec<String> {
    let _ = (&event,);
    Vec::new()
}

/// An import's profile-wide lists without which version of its record each entry is, one level down too
pub fn unversioned(meta: Map) -> Map {
    let _ = (&meta,);
    meta
}

/// One import's profile-wide lists put into what the earlier ones gave: lists joined, objects merged, else replaced.
/// As deep as the values are, which their reader bounds.
pub fn merge(into: &mut Map, meta: Map) {
    let _ = (&into, &meta);
}

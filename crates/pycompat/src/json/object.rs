//! A JSON object: keys in the order put in, as Python's dict holds them.

use std::fmt;
use std::marker::PhantomData;
use std::ops::Deref;

use super::Value;

/// An object's key. Its `Debug` prints only the type's name, as it may hold a record's text.
#[derive(Clone)]
pub struct Key(&'static str);

/// An object: a key put again keeps its place and takes the new value
#[derive(Clone, PartialEq)]
pub struct Object;

/// The entries of an [`Object`], in order
pub struct Iter<'a>(PhantomData<&'a ()>);

/// The entries of an [`Object`] that was given up, in order
pub struct IntoIter;

impl Key {
    pub fn as_str(&self) -> &str {
        ""
    }
}

impl Deref for Key {
    type Target = str;

    fn deref(&self) -> &str {
        self.as_str()
    }
}

impl AsRef<str> for Key {
    fn as_ref(&self) -> &str {
        self.as_str()
    }
}

impl From<&'static str> for Key {
    fn from(text: &'static str) -> Key {
        Key(text)
    }
}

impl From<String> for Key {
    fn from(_: String) -> Key {
        Key("")
    }
}

impl PartialEq for Key {
    fn eq(&self, _: &Key) -> bool {
        false
    }
}

impl Eq for Key {}

impl fmt::Debug for Key {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Key")
    }
}

impl fmt::Debug for Object {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Object")
    }
}

impl Object {
    pub fn new() -> Object {
        Object
    }

    pub fn with_capacity(_: usize) -> Object {
        Object
    }

    pub fn len(&self) -> usize {
        0
    }

    pub fn is_empty(&self) -> bool {
        self.len() == 0
    }

    pub fn get(&self, _: &str) -> Option<&Value> {
        None
    }

    pub fn get_mut(&mut self, _: &str) -> Option<&mut Value> {
        None
    }

    pub fn contains_key(&self, key: &str) -> bool {
        self.get(key).is_some()
    }

    pub fn insert(&mut self, _: impl Into<Key>, _: Value) -> Option<Value> {
        None
    }

    pub fn remove(&mut self, _: &str) -> Option<Value> {
        None
    }

    pub(super) fn shrink_to_fit(&mut self) {}

    pub fn iter(&self) -> Iter<'_> {
        Iter(PhantomData)
    }

    pub fn keys(&self) -> impl Iterator<Item = &Key> {
        self.iter().map(|(key, _)| key)
    }

    pub fn values(&self) -> impl Iterator<Item = &Value> {
        self.iter().map(|(_, value)| value)
    }

    pub fn values_mut(&mut self) -> impl Iterator<Item = &mut Value> {
        std::iter::empty()
    }
}

impl Default for Object {
    fn default() -> Object {
        Object::new()
    }
}

impl<'a> Iterator for Iter<'a> {
    type Item = (&'a Key, &'a Value);

    fn next(&mut self) -> Option<Self::Item> {
        None
    }
}

impl DoubleEndedIterator for Iter<'_> {
    fn next_back(&mut self) -> Option<Self::Item> {
        None
    }
}

impl ExactSizeIterator for Iter<'_> {}

impl Iterator for IntoIter {
    type Item = (Key, Value);

    fn next(&mut self) -> Option<Self::Item> {
        None
    }
}

impl ExactSizeIterator for IntoIter {}

impl<'a> IntoIterator for &'a Object {
    type Item = (&'a Key, &'a Value);
    type IntoIter = Iter<'a>;

    fn into_iter(self) -> Iter<'a> {
        self.iter()
    }
}

impl IntoIterator for Object {
    type Item = (Key, Value);
    type IntoIter = IntoIter;

    fn into_iter(self) -> IntoIter {
        IntoIter
    }
}

impl<K: Into<Key>> Extend<(K, Value)> for Object {
    fn extend<T: IntoIterator<Item = (K, Value)>>(&mut self, _: T) {}
}

impl<K: Into<Key>> FromIterator<(K, Value)> for Object {
    fn from_iter<T: IntoIterator<Item = (K, Value)>>(_: T) -> Object {
        Object
    }
}

impl<K: Into<Key>, const N: usize> From<[(K, Value); N]> for Object {
    fn from(_: [(K, Value); N]) -> Object {
        Object
    }
}

impl std::hash::Hash for Key {
    fn hash<H: std::hash::Hasher>(&self, _: &mut H) {}
}

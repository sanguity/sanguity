//! A JSON object: keys in the order put in, as Python's dict holds them, in less memory than a hash table takes.

use std::borrow::Borrow;
use std::hash::{Hash, Hasher};
use std::ops::Deref;
use std::{fmt, mem, slice, vec};

use indexmap::{IndexMap, map};

use super::Value;

/// The most keys that are searched one by one; an object of more has an index, so that a large one read from a hostile
/// file takes time in proportion to it
const MOST_IN_A_LIST: usize = 32;

/// An object's key: a text fixed in the program, which takes no memory of its own, or one that is owned. Both are equal
/// and hashed by the text. Its `Debug` prints only the type's name, as it may hold a record's text.
#[derive(Clone)]
pub struct Key(Text);

#[derive(Clone)]
enum Text {
    Fixed(&'static str),
    Owned(Box<str>),
}

/// An object: a key put again keeps its place and takes the new value, as in Python's dict. `==` passes over the
/// order. Its `Debug` prints only the type's name.
#[derive(Clone)]
pub struct Object(Held);

#[derive(Clone)]
enum Held {
    /// At most [`MOST_IN_A_LIST`] entries, no key twice
    Few(Vec<(Key, Value)>),
    /// Boxed, as it takes 72 bytes, which every value would then take
    Many(Box<IndexMap<Key, Value>>),
}

/// The entries of an [`Object`], in order
pub struct Iter<'a>(Borrowed<'a>);

enum Borrowed<'a> {
    Few(slice::Iter<'a, (Key, Value)>),
    Many(map::Iter<'a, Key, Value>),
}

/// The entries of an [`Object`] that was given up, in order
pub struct IntoIter(Owned);

enum Owned {
    Few(vec::IntoIter<(Key, Value)>),
    Many(map::IntoIter<Key, Value>),
}

impl Key {
    /// How long the text is that takes memory of the key's own: 0 for one fixed in the program
    pub fn owned_len(&self) -> usize {
        match &self.0 {
            Text::Fixed(_) => 0,
            Text::Owned(text) => text.len(),
        }
    }

    pub fn as_str(&self) -> &str {
        match &self.0 {
            Text::Fixed(text) => text,
            Text::Owned(text) => text,
        }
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

/// So that an index of keys is asked by a `&str`; `==` and the hash are the text's, as this needs
impl Borrow<str> for Key {
    fn borrow(&self) -> &str {
        self.as_str()
    }
}

impl From<&'static str> for Key {
    fn from(text: &'static str) -> Key {
        Key(Text::Fixed(text))
    }
}

impl From<String> for Key {
    fn from(text: String) -> Key {
        Key(Text::Owned(text.into_boxed_str()))
    }
}

impl PartialEq for Key {
    fn eq(&self, other: &Key) -> bool {
        self.as_str() == other.as_str()
    }
}

impl Eq for Key {}

impl Hash for Key {
    fn hash<H: Hasher>(&self, state: &mut H) {
        self.as_str().hash(state);
    }
}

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
        Object(Held::Few(Vec::new()))
    }

    /// Room for `keys` keys
    pub fn with_capacity(keys: usize) -> Object {
        Object(if keys > MOST_IN_A_LIST {
            Held::Many(Box::new(IndexMap::with_capacity(keys)))
        } else {
            Held::Few(Vec::with_capacity(keys))
        })
    }

    pub fn len(&self) -> usize {
        match &self.0 {
            Held::Few(list) => list.len(),
            Held::Many(map) => map.len(),
        }
    }

    pub fn is_empty(&self) -> bool {
        self.len() == 0
    }

    pub fn get(&self, key: &str) -> Option<&Value> {
        match &self.0 {
            Held::Few(list) => list
                .iter()
                .find(|(held, _)| held.as_str() == key)
                .map(|(_, value)| value),
            Held::Many(map) => map.get(key),
        }
    }

    pub fn get_mut(&mut self, key: &str) -> Option<&mut Value> {
        match &mut self.0 {
            Held::Few(list) => list
                .iter_mut()
                .find(|(held, _)| held.as_str() == key)
                .map(|(_, value)| value),
            Held::Many(map) => map.get_mut(key),
        }
    }

    pub fn contains_key(&self, key: &str) -> bool {
        self.get(key).is_some()
    }

    /// Puts `value` at `key`, and gives back what was there
    pub fn insert(&mut self, key: impl Into<Key>, value: Value) -> Option<Value> {
        let key = key.into();
        match &mut self.0 {
            Held::Few(list) => {
                if let Some((_, held)) = list.iter_mut().find(|(held, _)| *held == key) {
                    return Some(mem::replace(held, value));
                }
                if list.len() < MOST_IN_A_LIST {
                    list.push((key, value));
                } else {
                    let mut map = IndexMap::with_capacity(list.len() + 1);
                    map.extend(mem::take(list));
                    map.insert(key, value);
                    self.0 = Held::Many(Box::new(map));
                }
                None
            }
            Held::Many(map) => map.insert(key, value),
        }
    }

    /// Takes `key` out; the others keep their order. It moves every entry after it, so taking out most of a large
    /// object's keys one by one takes the square of the time.
    pub fn remove(&mut self, key: &str) -> Option<Value> {
        match &mut self.0 {
            Held::Few(list) => {
                let at = list.iter().position(|(held, _)| held.as_str() == key)?;
                Some(list.remove(at).1)
            }
            Held::Many(map) => map.shift_remove(key),
        }
    }

    /// The bytes of the blocks an object made with room for `keys` keys holds of its own, each as `block` rounds it,
    /// not those its keys and values point to
    pub fn bytes_for(keys: usize, block: fn(usize) -> usize) -> usize {
        if keys <= MOST_IN_A_LIST {
            return block(keys * size_of::<(Key, Value)>());
        }
        // the entries, each with its hash, and a table of places: a power of two of them, at most 7 of 8 taken, each
        // with a byte beside it
        let places = (keys * 8 / 7).next_power_of_two();
        let entry = size_of::<(Key, Value)>() + size_of::<usize>();
        block(size_of::<IndexMap<Key, Value>>())
            + block(keys * entry)
            + block(places * (size_of::<usize>() + 1) + 16)
    }

    /// Gives back the room that holds nothing
    pub(super) fn shrink_to_fit(&mut self) {
        match &mut self.0 {
            Held::Few(list) => list.shrink_to_fit(),
            Held::Many(map) => map.shrink_to_fit(),
        }
    }

    pub fn iter(&self) -> Iter<'_> {
        Iter(match &self.0 {
            Held::Few(list) => Borrowed::Few(list.iter()),
            Held::Many(map) => Borrowed::Many(map.iter()),
        })
    }

    pub fn keys(&self) -> impl Iterator<Item = &Key> {
        self.iter().map(|(key, _)| key)
    }

    pub fn values(&self) -> impl Iterator<Item = &Value> {
        self.iter().map(|(_, value)| value)
    }

    pub fn values_mut(&mut self) -> impl Iterator<Item = &mut Value> {
        // one of the two is None
        let (list, map) = match &mut self.0 {
            Held::Few(list) => (Some(list.iter_mut()), None),
            Held::Many(map) => (None, Some(map.values_mut())),
        };
        let listed = list.into_iter().flatten().map(|(_, value)| value);
        listed.chain(map.into_iter().flatten())
    }
}

impl Default for Object {
    fn default() -> Object {
        Object::new()
    }
}

impl PartialEq for Object {
    fn eq(&self, other: &Object) -> bool {
        self.len() == other.len()
            && self
                .iter()
                .all(|(key, value)| other.get(key) == Some(value))
    }
}

impl<'a> Iterator for Iter<'a> {
    type Item = (&'a Key, &'a Value);

    fn next(&mut self) -> Option<Self::Item> {
        match &mut self.0 {
            Borrowed::Few(list) => list.next().map(|(key, value)| (key, value)),
            Borrowed::Many(map) => map.next(),
        }
    }

    fn size_hint(&self) -> (usize, Option<usize>) {
        match &self.0 {
            Borrowed::Few(list) => list.size_hint(),
            Borrowed::Many(map) => map.size_hint(),
        }
    }
}

impl DoubleEndedIterator for Iter<'_> {
    fn next_back(&mut self) -> Option<Self::Item> {
        match &mut self.0 {
            Borrowed::Few(list) => list.next_back().map(|(key, value)| (key, value)),
            Borrowed::Many(map) => map.next_back(),
        }
    }
}

impl ExactSizeIterator for Iter<'_> {}

impl Iterator for IntoIter {
    type Item = (Key, Value);

    fn next(&mut self) -> Option<Self::Item> {
        match &mut self.0 {
            Owned::Few(list) => list.next(),
            Owned::Many(map) => map.next(),
        }
    }

    fn size_hint(&self) -> (usize, Option<usize>) {
        match &self.0 {
            Owned::Few(list) => list.size_hint(),
            Owned::Many(map) => map.size_hint(),
        }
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
        IntoIter(match self.0 {
            Held::Few(list) => Owned::Few(list.into_iter()),
            Held::Many(map) => Owned::Many(map.into_iter()),
        })
    }
}

impl<K: Into<Key>> Extend<(K, Value)> for Object {
    fn extend<T: IntoIterator<Item = (K, Value)>>(&mut self, entries: T) {
        for (key, value) in entries {
            self.insert(key, value);
        }
    }
}

impl<K: Into<Key>> FromIterator<(K, Value)> for Object {
    fn from_iter<T: IntoIterator<Item = (K, Value)>>(entries: T) -> Object {
        let entries = entries.into_iter();
        let mut object = Object::with_capacity(entries.size_hint().0);
        object.extend(entries);
        object.shrink_to_fit();
        object
    }
}

impl<K: Into<Key>, const N: usize> From<[(K, Value); N]> for Object {
    fn from(entries: [(K, Value); N]) -> Object {
        entries.into_iter().collect()
    }
}

#[cfg(test)]
#[path = "../../tests/unit/json_object_room.rs"]
mod room;

//! What is offered to choose payments by, and what was chosen

use std::fmt;

use std::collections::{BTreeSet, HashSet};

use pycompat::json::{Key, Object, Value};

use super::{MAX_OFFERED, MAX_WORD, MAX_WORDS, PaymentsRefusal, clean, even};
use crate::import::{Refusal, Stop};

/// A kind of value that shows no text
macro_rules! sent {
    ($($(#[$doc:meta])* $name:ident),+) => {$(
        $(#[$doc])*
        #[derive(Clone, PartialEq)]
        pub struct $name(Value);

        impl $name {
            pub fn new(value: Value) -> $name {
                $name(value)
            }

            pub fn value(&self) -> &Value {
                &self.0
            }
        }

        impl fmt::Debug for $name {
            fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
                f.write_str(stringify!($name))
            }
        }
    )+};
}

sent!(
    /// The rows chosen, as the review sends them back
    Choice,
    /// What a first read offers to choose from
    Offered,
    /// The choice a read was made with
    Applied,
    /// Which sign is money paid out, as chosen: for every file, or for each
    MoneyOut,
    /// How each file's signs were read
    Signs
);

/// The member `key` of an object
fn member<'a>(v: &'a Value, key: &str) -> Option<&'a Value> {
    match v {
        Value::Object(map) => map.get(key),
        _ => None,
    }
}

/// The objects of the offered list `key`, each with its own key
fn offered_of<'a>(offered: &'a Value, key: &str) -> impl Iterator<Item = (&'a str, &'a Value)> {
    let items = match member(offered, key) {
        Some(Value::Array(items)) => items.as_slice(),
        _ => &[],
    };
    items.iter().filter_map(|item| match member(item, "key") {
        Some(Value::Str(key)) => Some((key.as_str(), item)),
        _ => None,
    })
}

fn refused() -> Stop {
    Refusal::Payments(PaymentsRefusal::NotOffered).into()
}

/// The names of a list sent back, each one of those offered
fn names<'a>(sent: &'a Value, offered: &HashSet<&str>) -> Result<BTreeSet<&'a str>, Stop> {
    let Value::Array(sent) = sent else {
        return Err(refused());
    };
    if sent.len() > MAX_OFFERED {
        return Err(refused());
    }
    sent.iter()
        .map(|name| match name {
            Value::Str(name) if offered.contains(name.as_str()) => Ok(name.as_str()),
            _ => Err(refused()),
        })
        .collect()
}

/// The words sent, cleaned, each once
fn words(sent: Option<&Value>) -> Result<Value, Stop> {
    let sent = match sent {
        None => &[],
        Some(Value::Array(sent)) if sent.len() <= MAX_WORDS => sent.as_slice(),
        Some(_) => return Err(refused()),
    };
    let mut seen = HashSet::new();
    let mut out = Vec::new();
    for word in sent {
        let Value::Str(word) = word else {
            return Err(refused());
        };
        if word.chars().count() > MAX_WORD {
            return Err(refused());
        }
        let word = clean(word, MAX_WORD);
        let evened = even(&word);
        if evened.is_empty() {
            return Err(refused());
        }
        if seen.insert(evened) {
            out.push(Value::Str(word));
        }
    }
    Ok(Value::Array(out))
}

/// A choice sent back, held to what was offered: the choice to read with, which has every list and switch offered,
/// and the words where words were offered. What is refused is never repeated.
pub fn check(sent: &Choice, offered: &Offered) -> Result<Applied, Stop> {
    let Value::Object(sent) = sent.value() else {
        return Err(refused());
    };
    if sent.is_empty() {
        return Err(refused());
    }
    let offered = offered.value();
    let lists: Vec<(&str, HashSet<&str>)> = offered_of(offered, "lists")
        .map(|(key, list)| {
            let items = match member(list, "items") {
                Some(Value::Array(items)) => items.as_slice(),
                _ => &[],
            };
            let names = items.iter().filter_map(|i| match member(i, "name") {
                Some(Value::Str(name)) => Some(name.as_str()),
                _ => None,
            });
            (key, names.collect())
        })
        .collect();
    let flags: Vec<(&str, bool)> = offered_of(offered, "flags")
        .map(|(key, flag)| (key, member(flag, "on") == Some(&Value::Bool(true))))
        .collect();
    let has_words =
        member(offered, "words").is_some_and(|w| matches!(w, Value::Object(o) if !o.is_empty()));
    let mut out: Vec<(Key, Value)> = Vec::new();
    for (key, value) in sent.iter() {
        let key = key.as_str();
        if let Some((_, names_offered)) = lists.iter().find(|(k, _)| *k == key) {
            names(value, names_offered)?;
        } else if flags.iter().any(|(k, _)| *k == key) {
            if !matches!(value, Value::Bool(_)) {
                return Err(refused());
            }
        } else if !(key == "words" && has_words) {
            return Err(refused());
        }
    }
    for (key, names_offered) in &lists {
        let chosen = match sent.get(key) {
            Some(value) => names(value, names_offered)?,
            None => BTreeSet::new(),
        };
        let chosen = chosen.into_iter().map(|n| Value::Str(n.to_owned()));
        out.push((Key::from((*key).to_owned()), Value::Array(chosen.collect())));
    }
    for (key, on) in flags {
        let value = sent.get(key).cloned().unwrap_or(Value::Bool(on));
        out.push((Key::from(key.to_owned()), value));
    }
    if has_words {
        out.push((Key::from("words".to_owned()), words(sent.get("words"))?));
    }
    Ok(Applied::new(Value::Object(
        out.into_iter().collect::<Object>(),
    )))
}

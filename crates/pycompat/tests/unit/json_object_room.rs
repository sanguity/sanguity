//! An object that is complete holds no room to spare. Only here is its room to be seen.

use super::super::{More, Options, Value, read, read_with};
use super::{Held, Object};

/// Few enough keys for a list, and enough for an index
const SIZES: [usize; 4] = [5, 18, 40, 100];

/// How many entries there is room for
fn room(object: &Object) -> usize {
    match &object.0 {
        Held::Few(list) => list.capacity(),
        Held::Many(map) => map.capacity(),
    }
}

fn entries(n: usize) -> impl Iterator<Item = (String, Value)> {
    (0..n).map(|i| (format!("k{i}"), Value::Null))
}

/// Filled a key at a time, which leaves room to spare
fn grown(n: usize) -> Object {
    let mut object = Object::new();
    object.extend(entries(n));
    assert!(room(&object) > n);
    object
}

#[test]
fn an_object_read_has_no_room_to_spare() {
    let options = Options {
        max_depth: 8,
        keep_decimals: false,
    };
    for n in SIZES {
        let keys: Vec<String> = entries(n).map(|(key, _)| format!("\"{key}\":1")).collect();
        let text = format!("{{{}}}", keys.join(","));
        let got = read(&text, &options).map(|read| read.value);
        assert!(matches!(&got, Ok(Value::Object(o)) if o.len() == n && room(o) == n));
    }
}

#[test]
fn an_object_collected_has_no_room_to_spare() {
    for n in SIZES {
        // a filter doesn't say how many it gives
        let object: Object = entries(n).filter(|_| true).collect();
        assert_eq!((object.len(), room(&object)), (n, n));
        // nor do keys given twice say how many are one
        let twice: Object = entries(n).chain(entries(n)).collect();
        assert_eq!((twice.len(), room(&twice)), (n, n));
    }
}

#[test]
fn an_object_copied_has_no_room_to_spare() {
    for n in SIZES {
        let copy = Value::Object(grown(n)).clone();
        assert!(matches!(&copy, Value::Object(o) if o.len() == n && room(o) == n));
    }
}

/// Where the memory is told, an object is made with room for every key written
#[test]
fn an_object_read_with_its_memory_told_has_no_room_to_spare() {
    let options = Options {
        max_depth: 8,
        keep_decimals: false,
    };
    for n in SIZES {
        let keys: Vec<String> = entries(n).map(|(key, _)| format!("\"{key}\":1")).collect();
        let text = format!("{{{},{}}}", keys.join(","), keys.join(","));
        let mut charge = |_| true;
        let more = More {
            charge: Some(&mut charge),
            ..More::default()
        };
        let got = read_with(&text, &options, more).map(|read| read.value);
        assert!(matches!(&got, Ok(Value::Object(o)) if o.len() == n && room(o) == n));
    }
}

//! Corrections at the limits of what is read, which no test from outside sets

use std::collections::BTreeSet;

use pycompat::json::Object;

use super::put::Same;

/// Of corrections that share a key, those that held some of the same give way, and those that don't say
#[test]
fn which_corrections_give_way() {
    let set = |all: &[&'static str]| Some(BTreeSet::from_iter(all.iter().copied()));
    let same = || {
        let mut same = Same::default();
        same.add(1, set(&["a", "b"]), None);
        same.add(2, set(&["c"]), Some(Object::new()));
        same.add(3, None, None);
        same.add(4, set(&["b", "d"]), None);
        same
    };
    let ids = |same: &mut Same, mine: Option<BTreeSet<&str>>| {
        let gone = same.replaced(mine.as_ref()).into_iter();
        gone.map(|(id, moved)| (id, moved.is_some()))
            .collect::<Vec<_>>()
    };
    let all = [(1, false), (2, true), (3, false), (4, false)];
    assert_eq!(ids(&mut same(), None), all);
    let mut left = same();
    assert_eq!(
        ids(&mut left, set(&["b"])),
        [(1, false), (3, false), (4, false)]
    );
    // those gone are gone for what comes next
    assert_eq!(ids(&mut left, set(&["a", "d", "e"])), []);
    assert_eq!(ids(&mut left, set(&["a", "c"])), [(2, true)]);
    assert_eq!(ids(&mut left, None), []);
}

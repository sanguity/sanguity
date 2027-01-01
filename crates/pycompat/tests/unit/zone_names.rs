//! Which names are looked up at all. The database holds no name of another shape, so only here is this to be seen.

use super::shaped;

#[test]
fn a_name_is_up_to_three_parts_of_plain_characters() {
    let longest = format!("A/{}", "b".repeat(62));
    for name in [
        "UTC",
        "Etc/GMT+12",
        "America/Argentina/La_Rioja",
        "GB-Eire",
        &longest,
    ] {
        assert!(shaped(name), "{name}");
    }
    let longer = format!("{longest}b");
    for name in [
        "", "/UTC", "UTC/", "A//B", "A/B/C/D", "../UTC", "A/..", "A.B", "A B", "9A", "+A", "é",
        &longer,
    ] {
        assert!(!shaped(name), "{name}");
    }
}

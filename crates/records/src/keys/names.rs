//! Test names and units as keys are made of them, as `server/importers/common.py`, `importers/csv_labs.py` and
//! `units.py` make them. A name or unit that is missing is `""`.
//!
//! What is frozen says so: hashes of it are stored, so a change loses links and corrections people made.

use pycompat::text::{Major, casefold, is_word, join_words, lower, major, nfkc, strip};

/// `name_norm`: lower case, all but words and `%` as spaces, runs of spaces as one. How a reported lab name is
/// remembered, by a hash of it: a change loses the links people made.
pub fn name_norm(name: &str) -> String {
    let spaced: String = lower(name)
        .chars()
        .map(|c| if is_word(c) || c == '%' { c } else { ' ' })
        .collect();
    join_words(&spaced)
}

/// A header as it is compared with the known spellings
pub fn norm(header: &str) -> String {
    let mut out = String::new();
    let mut gap = false;
    for c in lower(header).chars() {
        let c = if c == 'µ' { 'u' } else { c };
        if c.is_ascii_digit() || c.is_ascii_lowercase() {
            if gap && !out.is_empty() {
                out.push(' ');
            }
            gap = false;
            out.push(c);
        } else {
            gap = true;
        }
    }
    out
}

/// `even_header`: a column's header evened out, only letters, marks and digits in NFKC, case folded, runs of the rest
/// one space. A CSV mapping is kept by a hash of it: a change loses the mappings people made.
pub fn even_header(h: &str) -> String {
    let kept: String = casefold(&nfkc(h))
        .chars()
        .map(|c| match major(c) {
            Major::L | Major::M | Major::N => c,
            _ => ' ',
        })
        .collect();
    join_words(&kept)
}

/// `s` with each of `tokens` written as `to`, from the left. No token may be the start of another: at most one of them
/// is at any place.
fn replace_any(s: &str, tokens: &[&str], to: &str) -> String {
    let mut out = String::with_capacity(s.len());
    let mut rest = s;
    loop {
        if let Some(after) = tokens.iter().find_map(|token| rest.strip_prefix(token)) {
            out.push_str(to);
            rest = after;
        } else {
            let mut chars = rest.chars();
            let Some(c) = chars.next() else { return out };
            out.push(c);
            rest = chars.as_str();
        }
    }
}

/// `s.replace(a, c)` for each pair in turn
fn replace_each(mut s: String, pairs: &[(&str, &str)]) -> String {
    for (a, c) in pairs {
        s = s.replace(a, c);
    }
    s
}

/// The ways of writing thousands of, before a volume
const THOUSANDS: &[&str] = &[
    "x103/",
    "x10*3/",
    "x10^3/",
    "x10e3/",
    "x10**3/",
    "103/",
    "10*3/",
    "10^3/",
    "10e3/",
    "10**3/",
    "x10³/",
    "10³/",
    "tho/",
    "thou/",
    "thous/",
    "thousand/",
];
/// The ways of writing millions of, before a volume
const MILLIONS: &[&str] = &[
    "x106/", "x10*6/", "x10^6/", "x10e6/", "x10**6/", "106/", "10*6/", "10^6/", "10e6/", "10**6/",
    "x10⁶/", "10⁶/", "mil/",
];
/// `THOUSANDS` as it was before #1102. Frozen.
const THOUSANDS_SPLIT: &[&str] = &[
    "x103/", "x10*3/", "x10^3/", "x10e3/", "x10**3/", "103/", "10*3/", "10^3/", "10e3/", "10**3/",
    "x10³/", "10³/", "thou/",
];
/// `MILLIONS` as it was before #1102, its own list so that widening `MILLIONS` leaves it. Frozen.
const MILLIONS_SPLIT: &[&str] = &[
    "x106/", "x10*6/", "x10^6/", "x10e6/", "x10**6/", "106/", "10*6/", "10^6/", "10e6/", "10**6/",
    "x10⁶/", "10⁶/", "mil/",
];
/// Per cubic millimetre, at a unit's end
const PER_CMM: &[&str] = &["/cmm", "/cumm", "/cu.mm", "/mm3", "/mm^3", "/mm³"];

/// `_unit_key` of `importers/csv_labs.py` (and its copy in `pdf_labs.py`): lower case, no spaces, either micro sign a u.
/// This one and not [`unit_key`] for a CSV series' name, which goes into stored keys. Frozen: a change would give a
/// re-uploaded file's series other keys than before. [`unit_key`] and [`unit_split`] start from it too.
pub fn unit_plain(u: &str) -> String {
    lower(strip(u)).replace(' ', "").replace(['µ', 'μ'], "u")
}

/// `mm[Hg]` as mmHg. Frozen, as `unit_split` and `unit_key` are made with it.
fn mmhg(u: String) -> String {
    if u == "mm[hg]" { "mmhg".to_owned() } else { u }
}

/// `_counts` by `_COUNTS`
fn counts(u: &str) -> String {
    let u = replace_any(&unit_plain(u), THOUSANDS, "k/");
    let u = replace_any(&u, MILLIONS, "m/");
    let per_cmm = PER_CMM.iter().find_map(|end| u.strip_suffix(end));
    mmhg(per_cmm.map(|top| format!("{top}/ul")).unwrap_or(u))
}

/// `_counts` by `_COUNTS_SPLIT`. Frozen: a series an importer split is kept under a key with its unit, and a change
/// would add a re-uploaded file's results again.
fn counts_split(u: &str) -> String {
    let u = replace_any(&unit_plain(u), THOUSANDS_SPLIT, "k/");
    mmhg(replace_any(&u, MILLIONS_SPLIT, "m/"))
}

/// `_NORM`. Frozen, as `unit_ident` is made of it.
const NORM: &[(&str, &str)] = &[
    ("gm/dl", "g/dl"),
    ("x10e3/ul", "k/ul"),
    ("10*3/ul", "k/ul"),
    ("x10e6/ul", "m/ul"),
    ("10*6/ul", "m/ul"),
    ("iu/l", "u/l"),
    ("ml/min/1.73m2", "ml/min"),
    ("/100wbc", ""),
];

/// `_KEY`. Frozen, as `unit_split` and `unit_key` are made of it.
const KEY: &[(&str, &str)] = &[
    ("x10e3/ul", "k/ul"),
    ("10*3/ul", "k/ul"),
    ("thou/ul", "k/ul"),
    ("x10e6/ul", "m/ul"),
    ("10*6/ul", "m/ul"),
    ("mil/ul", "m/ul"),
    ("iu/l", "u/l"),
    ("ml/min/1.73m2", "ml/min"),
    ("ml/min/1.73m^2", "ml/min"),
    ("ratio", ""),
];

/// `unit_ident`: a unit's form in what is kept by a hash of it (a remembered lab name, a same or not-the-same
/// decision). Frozen: only the micro sign is a u, not the Greek mu, and a change loses the links people made.
pub fn unit_ident(u: &str) -> String {
    replace_each(lower(strip(u)).replace(' ', "").replace('µ', "u"), NORM)
}

/// `unit_norm`: a unit reduced to a comparable form. For comparing only: a hash that is kept uses [`unit_ident`].
pub fn unit_norm(u: &str) -> String {
    replace_each(counts(u), NORM)
}

/// `unit_for`: [`unit_norm`] plus the spellings that mean the same for the series of the test `canon`
pub fn unit_for(canon: &str, u: &str) -> String {
    let mut u = replace_each(unit_norm(u), &[("seconds", "sec"), ("secs", "sec")]);
    // mEq/L and mmol/L are one for an ion of one charge
    if matches!(
        canon,
        "Sodium, Blood" | "Potassium, Blood" | "Chloride, Blood" | "Anion Gap" | "CO2"
    ) {
        u = u.replace("meq/l", "mmol/l");
    }
    if canon == "MCHC" {
        u = u.replace('%', "g/dl");
    }
    u
}

/// `_split_for`: [`unit_for`] as it was before per cubic millimetre was one unit with per microlitre, for whether
/// `resolve_name` names a second unit's series "<test> (<lab>)". Not [`unit_for`]. Frozen, as [`unit_split`] is: a
/// change would give a re-uploaded file's series other names than before.
pub fn split_for(canon: &str, u: &str) -> String {
    let u = replace_each(counts_split(u), NORM);
    let mut u = replace_each(u, CMM_SPLIT);
    u = replace_each(u, &[("seconds", "sec"), ("secs", "sec")]);
    if matches!(
        canon,
        "Sodium, Blood" | "Potassium, Blood" | "Chloride, Blood" | "Anion Gap" | "CO2"
    ) {
        u = u.replace("meq/l", "mmol/l");
    }
    if canon == "MCHC" {
        u = u.replace('%', "g/dl");
    }
    u
}

/// `_CMM_SPLIT`: per cubic millimetre as `split_for` alone reads it. Frozen.
const CMM_SPLIT: &[(&str, &str)] = &[
    ("tho/cmm", "k/ul"),
    ("thou/cmm", "k/ul"),
    ("k/cmm", "k/ul"),
    ("mil/cmm", "m/ul"),
    ("m/cmm", "m/ul"),
];

/// `unit_key`: a looser comparable form than [`unit_norm`], for whether two sources' series can share a chart. It is
/// stored too, in the hash a unit choice is found by (`unitchoices.lookup`): frozen, with what it is made of, as a
/// change loses people's unit choices.
pub fn unit_key(u: &str) -> String {
    replace_each(counts(u), KEY)
}

/// `unit_split`: whether an importer keeps a test's results in two units apart. Frozen: a change would give a
/// re-uploaded file's series other keys than before, and lose what people did with them.
pub fn unit_split(u: &str) -> String {
    replace_each(counts_split(u), KEY)
}

/// `test_of`: the test a lab series is of, which its results' keys find it by. `asked` is the series' `unitAsk`'s
/// `test` where that is text (a series named for its unit), `name` the series' name. A caller passes as `name` the text
/// of Python's `str(name or "")`, not `""` for every name that isn't text: a number is its digits.
pub fn test_of(asked: Option<&str>, name: &str) -> String {
    asked.unwrap_or(name).to_owned()
}

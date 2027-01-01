//! What corrections read and copy is counted, however long a file makes it

use pycompat::json::Value;
use records::base::names::ROWS_FROM;
use records::fixes::apply::{apply, corrections};
use records::snapshot::records::Records;
use records::snapshot::unread::Unread;
use records::{Limit, LogicError};

use crate::common::recorded::{case, world};
use crate::edits;

const TOO_MUCH: Option<LogicError> = Some(LogicError::TooMuch(Limit::Corrections));
const MIB: usize = 1 << 20;
/// Where the ids of lab events and lab days made here start
const SYNTH: usize = 1_000_000_000;

const PAD_HELD: u64 = 3_950_000;
const PAD_COMPARED: u64 = 3_922_000;
const PAD_MOVED: u64 = 3_974_000;
const PAD_FOLDED: u64 = 3_974_000;
const PAD_FIXED: u64 = 3_960_000;
const PAD_FRESH: u64 = 3_962_000;
const PAD_LISTED: u64 = 3_960_000;
const PAD_LEFT: u64 = 3_960_000;
const PAD_KEPT: u64 = 3_956_000;
const PAD_DATED: u64 = 3_981_000;
const COPY_PAIRS: u64 = 131_918_787;
const COPY_SUB: u64 = 132_120_179;
const COPY_TIME: u64 = 132_120_544;
const COPY_STAY: u64 = 132_120_544;
const COPY_SPLIT: u64 = 132_119_936;
const COPY_ROWS: u64 = 132_119_881;
const COPY_SAME: u64 = 132_116_821;
type Scene = fn() -> Parts;
const COPY_LISTS: u64 = 133_341_287;
const COPY_ADDRESS: u64 = 132_120_576;
const COPY_KEPT: u64 = 132_119_969;

/// Records and corrections of them, each part in JSON
#[derive(Default)]
struct Parts {
    events: Vec<String>,
    details: Vec<String>,
    labs: Vec<String>,
    /// [target key, action, other key, value], in the order of their ids
    edits: Vec<[String; 4]>,
    imports: Vec<String>,
}

impl Parts {
    fn event(&mut self, id: usize, kind: &str, t: &str, more: &str) {
        self.events.push(format!(
            r#"{{"id": {id}, "k": "{kind}", "t": "{t}"{more}}}"#
        ));
    }

    /// A visit under its own key, `k` and its id
    fn visit(&mut self, id: usize) {
        self.event(id, "visit", "2026-03-08", &format!(r#", "key": "k{id}""#));
    }

    fn detail(&mut self, id: usize, detail: String) {
        self.details.push(format!(r#""{id}": {detail}"#));
    }

    fn edit(&mut self, key: &str, action: &str, other: Option<&str>, value: &str) {
        let other = other.map_or_else(|| "null".to_owned(), |o| format!(r#""{o}""#));
        self.edits.push([
            format!(r#""{key}""#),
            format!(r#""{action}""#),
            other,
            value.to_owned(),
        ]);
    }

    fn merge(&mut self, into: usize, other: usize) {
        self.edit(
            &format!("k{into}"),
            "merge",
            Some(&format!("k{other}")),
            "{}",
        );
    }

    /// The first day of a lab day's events given a new time
    fn dated(&mut self, key: &str) {
        self.edit(key, "date", None, r#"{"t": "2026-03-10T09:00:00"}"#);
    }

    /// A result of the series `name` at `t` moved a day back
    fn moved(&mut self, name: &str, unit: &str, t: &str, value: &str, day: i64) {
        let from = pycompat::date::Date::parse("2026-03-08").map_or(0, |d| d.ordinal());
        let to = pycompat::date::Date::from_ordinal(from - day)
            .map_or_else(String::new, |d| d.isoformat());
        let key = format!("pt\\u001fn:{name}\\u001f{unit}\\u001f{t}\\u001f{value}");
        let moved = format!(r#"{{"day": "{to}", "days": -{day}}}"#);
        self.edit(&key, "result_day", None, &moved);
    }

    /// `looks` more looks: rules that each look at a thousand entries and move none
    fn pad(&mut self, looks: u64) {
        for id in 0..1000 {
            self.event(500_000 + id, "visit", "2026-03-08", r#", "title": "Pad""#);
        }
        for _ in 0..looks / 1000 {
            let rule = r#"{"title": "Pad", "from": "letter", "k": "visit"}"#;
            self.edit("rule", "kind_rule", None, rule);
        }
    }

    /// `bytes` more copied: a long title given over and over to the entries of one key
    fn pad_copied(&mut self, bytes: u64) {
        for id in 0..8 {
            self.event(600_000 + id, "visit", "2026-03-08", r#", "key": "pad""#);
        }
        let title = "p".repeat(bytes as usize / 128);
        let value = format!(r#"{{"title": "{title}", "was": {{"k": "visit"}}}}"#);
        for _ in 0..16 {
            self.edit("pad", "rename", None, &value);
        }
    }

    fn records(&self) -> Result<(Records, Vec<records::snapshot::rows::EditRow>), String> {
        let rows: Vec<String> = self
            .edits
            .iter()
            .zip(1..)
            .map(|([key, action, other, value], id)| {
                format!("[{id}, {key}, {action}, {other}, {value}, 1, 0]")
            })
            .collect();
        let value = crate::common::recorded::parsed(&format!(
            r#"{{"data": {{"events": [{}], "details": {{{}}}, "labs": [{}], "costs": [],
                          "imports": {{{}}}}},
                 "edits": [{}]}}"#,
            self.events.join(","),
            self.details.join(","),
            self.labs.join(","),
            self.imports.join(","),
            rows.join(",")
        ))?;
        let data = edits::object(&edits::field(&value, "data"));
        let records = Records::read(data, &mut Unread::default());
        let rows = edits::list(&edits::field(&value, "edits"))
            .iter()
            .map(edits::edit)
            .collect();
        Ok((records, rows))
    }

    /// The error the corrections end in; `Taken` stands for a scene that can't be made
    fn outcome(&self) -> Option<LogicError> {
        let (Ok((mut records, edits)), Ok(world)) =
            (self.records(), world(&case("server/made/person")))
        else {
            return Some(LogicError::Taken);
        };
        let mut rows = edits::rows();
        rows.edits = edits;
        apply(&mut records, &rows, None, &world.ctx()).err()
    }
}

// ---------------------------------------------------------------- copies

/// A lab event whose details say a long thing of a test, and `n` results of it each given a day of its own
fn fixed_split(n: usize) -> Parts {
    let mut parts = Parts::default();
    parts.event(1, "labitem", "2026-03-08", r#", "title": "Panel""#);
    let rows: Vec<String> = (0..n).map(|i| format!(r#"["alt", "{i}", "u"]"#)).collect();
    parts.detail(
        1,
        format!(
            r#"{{"fixed": {{"alt": "{}"}}, "rows": [{}]}}"#,
            "n".repeat(MIB),
            rows.join(",")
        ),
    );
    let points: Vec<String> = (0..n)
        .map(|i| format!(r#"["2026-03-08", {i}, null, null, "", "{i}"]"#))
        .collect();
    parts.labs.push(format!(
        r#"{{"name": "alt", "unit": "u", "pts": [{}]}}"#,
        points.join(",")
    ));
    for (i, day) in (0..n).zip(1..) {
        parts.moved("alt", "u", "2026-03-08", &i.to_string(), day);
    }
    parts
}

#[test]
fn what_a_test_says_copied_to_many_new_days_has_a_limit() {
    assert_eq!(fixed_split(100).outcome(), None);
    assert_eq!(fixed_split(135).outcome(), TOO_MUCH);
}

// ---------------------------------------------------------------- long texts read over and over

#[test]
fn a_long_name_found_again_after_each_merge_has_a_limit() {
    let mut parts = Parts::default();
    parts.event(1, "labitem", "2026-03-08", r#", "key": "s""#);
    parts.detail(
        1,
        format!(r#"{{"rows": [["{}", "1"]]}}"#, "n".repeat(4 * MIB)),
    );
    for i in 0..80 {
        let (a, b) = (10 + 2 * i, 11 + 2 * i);
        parts.visit(a);
        parts.visit(b);
        parts.merge(a, b);
        // not applied, for nothing else has the key; what the first holds is found again
        let held = r#"{"holds": ["test:gone"]}"#;
        parts.edit("s", "merge", Some("gone"), held);
    }
    assert_eq!(parts.outcome(), TOO_MUCH);
}

#[test]
fn a_long_end_read_by_each_date_has_a_limit() {
    let mut parts = Parts::default();
    let end = format!(r#", "key": "k1", "end": "{}""#, "e".repeat(MIB));
    parts.event(1, "stay", "2026-03-08T09:00:00", &end);
    for _ in 0..300 {
        parts.dated("k1");
    }
    assert_eq!(parts.outcome(), TOO_MUCH);
}

#[test]
fn a_long_kind_read_by_each_rule_has_a_limit() {
    let mut parts = Parts::default();
    parts.event(1, &"k".repeat(MIB), "2026-03-08", r#", "title": "A""#);
    for _ in 0..300 {
        let rule = r#"{"title": "A", "from": "letter", "k": "visit"}"#;
        parts.edit("rule", "kind_rule", None, rule);
    }
    assert_eq!(parts.outcome(), TOO_MUCH);
}

#[test]
fn a_long_source_read_for_each_entry_has_a_limit() {
    let mut parts = Parts::default();
    parts
        .imports
        .push(format!(r#""1": {{"origin": "{}"}}"#, "o".repeat(MIB)));
    for id in 1..=300 {
        parts.event(id, "visit", "2026-03-08", r#", "imp": 1, "title": "A""#);
    }
    let rule = r#"{"title": "A", "from": "letter", "k": "visit"}"#;
    parts.edit("rule", "kind_rule", None, rule);
    assert_eq!(parts.outcome(), TOO_MUCH);
}

#[test]
fn a_long_id_read_by_each_merge_has_a_limit() {
    let mut parts = Parts::default();
    for id in 1..=301 {
        parts.event(id, "lab", "2026-03-08", &format!(r#", "key": "k{id}""#));
        let ids = if id == 1 {
            format!(r#""{}""#, "i".repeat(MIB))
        } else {
            String::new()
        };
        parts.detail(id, format!(r#"{{"type": "labday", "ids": [{ids}]}}"#));
    }
    for id in 2..=301 {
        parts.merge(1, id);
    }
    assert_eq!(parts.outcome(), TOO_MUCH);
}

#[test]
fn a_long_address_read_by_each_merge_has_a_limit() {
    let mut parts = Parts::default();
    for id in 1..=301 {
        parts.visit(id);
        let url = if id == 1 {
            "u".repeat(MIB)
        } else {
            format!("u{id}")
        };
        parts.detail(id, format!(r#"{{"type": "file", "url": "{url}"}}"#));
    }
    for id in 2..=301 {
        parts.merge(1, id);
    }
    assert_eq!(parts.outcome(), TOO_MUCH);
}

/// A series with `points` results at one time, each its own value
fn series(parts: &mut Parts, name: &str, unit: &str, points: usize) {
    let points: Vec<String> = (0..points)
        .map(|i| format!(r#"["2026-03-08", {i}, null, null, "", "{i}"]"#))
        .collect();
    parts.labs.push(format!(
        r#"{{"name": "{name}", "unit": "{unit}", "pts": [{}]}}"#,
        points.join(",")
    ));
}

#[test]
fn a_long_series_name_read_for_each_result_moved_has_a_limit() {
    let mut parts = Parts::default();
    series(&mut parts, &"n".repeat(MIB), "u", 300);
    parts.moved("gone", "u", "2026-03-08", "1", 1);
    assert_eq!(parts.outcome(), TOO_MUCH);
}

#[test]
fn a_long_series_name_read_for_each_result_dated_has_a_limit() {
    let mut parts = Parts::default();
    series(&mut parts, &"n".repeat(MIB), "u", 300);
    parts.event(1, "lab", "2026-03-08", r#", "key": "d""#);
    parts.dated("d");
    assert_eq!(parts.outcome(), TOO_MUCH);
}

#[test]
fn a_long_unit_read_for_each_result_has_a_limit() {
    let mut parts = Parts::default();
    parts.event(1, "labitem", "2026-03-08", "");
    let unit = "u".repeat(MIB);
    parts.detail(
        1,
        format!(r#"{{"rows": [["alt", "1", "{unit}"], ["alt", "1", "u"]]}}"#),
    );
    let points = vec![r#"["2026-03-08", 1, null, null, "", "1"]"#; 300];
    parts.labs.push(format!(
        r#"{{"name": "alt", "unit": "u", "pts": [{}]}}"#,
        points.join(",")
    ));
    parts.event(2, "lab", "2026-03-08", r#", "key": "d""#);
    parts.detail(2, r#"{"type": "labday", "ids": [1]}"#.to_owned());
    parts.dated("d");
    // most of the limit taken before the pairing, so that the test need not read so much: dates of entries that hold
    // nothing, each looked for among a thousand
    for id in 0..1000 {
        parts.event(500_000 + id, "visit", "2026-03-08", r#", "key": "early""#);
    }
    for _ in 0..3800 {
        let value = r#"{"t": "2026-03-10", "holds": ["test:gone"]}"#;
        parts.edit("early", "date", None, value);
    }
    assert_eq!(parts.outcome(), TOO_MUCH);
}

#[test]
fn a_long_time_copied_to_many_results_has_a_limit() {
    let mut parts = Parts::default();
    parts.event(1, "labitem", &format!("2026-03-08{}", "t".repeat(MIB)), "");
    parts.detail(1, r#"{"rows": [["alt", "1", "u"]]}"#.to_owned());
    let points = vec![r#"["2026-03-08", 1, null, null, "", "1"]"#; 300];
    parts.labs.push(format!(
        r#"{{"name": "alt", "unit": "u", "pts": [{}]}}"#,
        points.join(",")
    ));
    parts.event(2, "lab", "2026-03-08", r#", "key": "d""#);
    parts.detail(2, r#"{"type": "labday", "ids": [1]}"#.to_owned());
    parts.dated("d");
    assert_eq!(parts.outcome(), TOO_MUCH);
}

// ---------------------------------------------------------------- each count, at the limit

// Each scene below is taken to just past a limit by what else it does, so that it passes the limit only where the one
// count it is of is made.

/// A lab event of `rows` rows with nothing in them, listed by a hundred lab days of one key, and a correction of those
fn empty_rows_held() -> Parts {
    let mut parts = Parts::default();
    parts.event(1, "labitem", "2026-03-08", "");
    parts.detail(
        1,
        format!(r#"{{"rows": [{}]}}"#, vec!["[]"; 16_000].join(",")),
    );
    for id in 2..102 {
        parts.event(id, "lab", "2026-03-08", r#", "key": "s""#);
        parts.detail(id, r#"{"ids": [1]}"#.to_owned());
    }
    parts.edit(
        "s",
        "rename",
        None,
        r#"{"title": "x", "holds": ["test:gone"]}"#,
    );
    parts
}

#[test]
fn each_row_found_to_be_held_counts() {
    let mut parts = empty_rows_held();
    parts.pad(PAD_HELD);
    assert_eq!(parts.outcome(), TOO_MUCH);
}

#[test]
fn each_thing_held_that_is_compared_counts() {
    let mut parts = Parts::default();
    parts.event(1, "labitem", "2026-03-08", "");
    let rows: Vec<String> = (0..2000).map(|i| format!(r#"["n{i}", "1"]"#)).collect();
    parts.detail(1, format!(r#"{{"rows": [{}]}}"#, rows.join(",")));
    for id in 2..52 {
        parts.event(id, "lab", "2026-03-08", r#", "key": "s""#);
        parts.detail(id, r#"{"ids": [1]}"#.to_owned());
    }
    let held: Vec<String> = (0..2000).map(|i| format!(r#""test:z{i}""#)).collect();
    let value = format!(r#"{{"title": "x", "holds": [{}]}}"#, held.join(","));
    parts.edit("s", "rename", None, &value);
    parts.pad(PAD_COMPARED);
    assert_eq!(parts.outcome(), TOO_MUCH);
}

/// Lab events merged one into the next, the last one's details and fields as given
fn merged_in_turn(n: usize, detail: &str, more: &str) -> Parts {
    let mut parts = Parts::default();
    for id in 1..=n {
        let (own, last) = if id == n {
            (more, detail)
        } else {
            ("", r#""1""#)
        };
        parts.event(
            id,
            "labitem",
            "2026-03-08",
            &format!(r#", "key": "k{id}"{own}"#),
        );
        parts.detail(id, format!(r#"{{"rows": [{last}]}}"#));
    }
    for id in (1..n).rev() {
        parts.merge(id, id + 1);
    }
    parts
}

#[test]
fn each_row_a_merge_moves_counts() {
    let mut parts = merged_in_turn(100, &vec!["[]"; 8000].join(","), "");
    parts.pad(PAD_MOVED);
    assert_eq!(parts.outcome(), TOO_MUCH);
}

#[test]
fn each_merge_a_merged_one_brings_counts() {
    let folded = format!(r#", "folded": [{}]"#, vec!["0"; 8000].join(","));
    let mut parts = merged_in_turn(100, r#"["a", "1"]"#, &folded);
    parts.pad(PAD_FOLDED);
    assert_eq!(parts.outcome(), TOO_MUCH);
}

/// A lab event of 20 results each given a day of its own, its details saying something of 4000 tests it hasn't
fn fixed_of_others() -> Parts {
    let mut parts = Parts::default();
    parts.event(1, "labitem", "2026-03-08", "");
    let rows: Vec<String> = (0..20).map(|i| format!(r#"["alt", "{i}", "u"]"#)).collect();
    let fixed: Vec<String> = (0..4000).map(|i| format!(r#""z{i}": 1"#)).collect();
    parts.detail(
        1,
        format!(
            r#"{{"fixed": {{{}}}, "rows": [{}]}}"#,
            fixed.join(","),
            rows.join(",")
        ),
    );
    series(&mut parts, "alt", "u", 20);
    for (i, day) in (0..20).zip(1..) {
        parts.moved("alt", "u", "2026-03-08", &i.to_string(), day);
    }
    parts
}

#[test]
fn each_thing_said_of_a_test_that_is_looked_at_counts() {
    let mut parts = fixed_of_others();
    parts.pad(PAD_FIXED);
    assert_eq!(parts.outcome(), TOO_MUCH);
}

#[test]
fn each_id_passed_over_for_a_new_one_counts() {
    let mut parts = Parts::default();
    parts.event(1, "labitem", "2026-03-08", "");
    let rows: Vec<String> = (0..20).map(|i| format!(r#"["alt", "{i}", "u"]"#)).collect();
    parts.detail(1, format!(r#"{{"rows": [{}]}}"#, rows.join(",")));
    series(&mut parts, "alt", "u", 20);
    for (i, day) in (0..20).zip(1..) {
        parts.moved("alt", "u", "2026-03-08", &i.to_string(), day);
    }
    // the ids a split lab event would be given first are taken
    for i in 0..4000 {
        parts.event(SYNTH + 3 + 2 * i, "visit", "2026-03-08", "");
    }
    parts.pad(PAD_FRESH);
    assert_eq!(parts.outcome(), TOO_MUCH);
}

/// Twenty lab events, each of one result moved a day back
fn moved_whole(parts: &mut Parts, days: impl Fn(usize) -> i64) {
    for i in 0..20 {
        parts.event(10 + i, "labitem", "2026-03-08", "");
        parts.detail(10 + i, format!(r#"{{"rows": [["t{i}", "1", "u"]]}}"#));
        parts.labs.push(format!(
            r#"{{"name": "t{i}", "unit": "u", "pts": [["2026-03-08", 1, null, null, "", "1"]]}}"#
        ));
        parts.moved(&format!("t{i}"), "u", "2026-03-08", "1", days(i));
    }
}

/// `n` ids of no event
fn no_events(n: usize) -> String {
    let ids: Vec<String> = (0..n).map(|i| (700_000 + i).to_string()).collect();
    ids.join(",")
}

#[test]
fn each_id_a_lab_day_already_lists_counts() {
    let mut parts = Parts::default();
    moved_whole(&mut parts, |_| 1);
    parts.event(2, "lab", "2026-03-07", "");
    parts.detail(
        2,
        format!(r#"{{"type": "labday", "ids": [{}]}}"#, no_events(4000)),
    );
    parts.pad(PAD_LISTED);
    assert_eq!(parts.outcome(), TOO_MUCH);
}

#[test]
fn each_lab_day_of_a_day_one_leaves_counts() {
    let mut parts = Parts::default();
    moved_whole(&mut parts, |i| 1 + i as i64);
    for i in 0..20 {
        parts.event(40 + i, "lab", "2026-03-08", "");
        parts.detail(
            40 + i,
            format!(r#"{{"type": "labday", "ids": [{}]}}"#, 10 + i),
        );
    }
    for i in 0..4000 {
        parts.event(1000 + i, "lab", "2026-03-08", "");
    }
    parts.pad(PAD_LEFT);
    assert_eq!(parts.outcome(), TOO_MUCH);
}

#[test]
fn each_id_a_lab_day_keeps_counts() {
    let mut parts = Parts::default();
    moved_whole(&mut parts, |i| 1 + i as i64);
    parts.event(2, "lab", "2026-03-08", "");
    let items: Vec<String> = (10..30).map(|id| id.to_string()).collect();
    parts.detail(
        2,
        format!(
            r#"{{"type": "labday", "ids": [{},{}]}}"#,
            items.join(","),
            no_events(4000)
        ),
    );
    parts.pad(PAD_KEPT);
    assert_eq!(parts.outcome(), TOO_MUCH);
}

#[test]
fn each_lab_event_listed_beside_one_dated_counts() {
    let mut parts = Parts::default();
    let mut ids = Vec::new();
    for id in 10..4010 {
        let key = if id == 10 { r#", "key": "i""# } else { "" };
        parts.event(id, "labitem", "2026-03-08", key);
        ids.push(id.to_string());
    }
    parts.event(1, "lab", "2026-03-08", "");
    parts.detail(
        1,
        format!(r#"{{"type": "labday", "ids": [{}]}}"#, ids.join(",")),
    );
    parts.dated("i");
    parts.pad(PAD_DATED);
    assert_eq!(parts.outcome(), TOO_MUCH);
}

fn each_import_and_time_a_merged_row_is_given() -> Parts {
    let t = format!("2026-03-08{}", "t".repeat(MIB / 16));
    let mut parts = Parts::default();
    for (id, t, rows) in [(1, "2026-03-08", 0), (2, t.as_str(), 64)] {
        parts.event(id, "labitem", t, &format!(r#", "key": "k{id}""#));
        parts.detail(
            id,
            format!(r#"{{"rows": [{}]}}"#, vec!["[]"; rows].join(",")),
        );
    }
    parts.merge(1, 2);
    parts
}

fn the_day_a_merged_line_is_from() -> Parts {
    let mut parts = Parts::default();
    parts.visit(1);
    let sub = format!(
        r#", "key": "k2", "sub": "x", "sub_t": "{}""#,
        "t".repeat(4 * MIB)
    );
    parts.event(2, "visit", "2026-03-08", &sub);
    parts.merge(1, 2);
    parts
}

fn a_time_typed_for_an_entry() -> Parts {
    let mut parts = Parts::default();
    parts.visit(1);
    let value = format!(
        r#"{{"t": "{}", "was": {{"k": "visit"}}}}"#,
        "t".repeat(4 * MIB)
    );
    parts.edit("k1", "date", None, &value);
    parts
}

fn a_title_given_to_a_stay() -> Parts {
    let mut parts = Parts::default();
    parts.event(1, "stay", "2026-03-08", r#", "key": "k1""#);
    let value = format!(
        r#"{{"title": "{}", "was": {{"k": "stay"}}}}"#,
        "t".repeat(4 * MIB)
    );
    parts.edit("k1", "not_stay", None, &value);
    parts
}

fn a_lab_event_split_in_two_counts_what_the_new_one_has() -> Parts {
    let mut parts = Parts::default();
    let sub = format!(r#", "sub": "{}""#, "s".repeat(4 * MIB));
    parts.event(1, "labitem", "2026-03-08", &sub);
    parts.detail(
        1,
        r#"{"rows": [["alt", "0", "u"], ["alt", "1", "u"]]}"#.to_owned(),
    );
    series(&mut parts, "alt", "u", 2);
    parts.moved("alt", "u", "2026-03-08", "0", 1);
    parts
}

fn where_each_result_off_its_event_s_day_came_in() -> Parts {
    let mut parts = Parts::default();
    let imp = format!(r#", "imp": "{}""#, "i".repeat(MIB / 2));
    parts.event(1, "labitem", "2026-03-08", &imp);
    let rows: Vec<String> = (0..4).map(|i| format!(r#"["alt", "{i}", "u"]"#)).collect();
    let from: Vec<String> = (0..4)
        .map(|_| format!(r#"["{}", "2026-03-07"]"#, "i".repeat(MIB / 2)))
        .collect();
    parts.detail(
        1,
        format!(
            r#"{{"rows": [{}], "{ROWS_FROM}": [{}]}}"#,
            rows.join(","),
            from.join(",")
        ),
    );
    let points: Vec<String> = (0..4)
        .map(|i| format!(r#"["2026-03-07", {i}, null, null, "", "{i}"]"#))
        .collect();
    parts.labs.push(format!(
        r#"{{"name": "alt", "unit": "u", "imp": "{}", "pts": [{}]}}"#,
        "i".repeat(MIB / 2),
        points.join(",")
    ));
    parts.event(2, "lab", "2026-03-08", r#", "key": "d""#);
    parts.detail(2, r#"{"type": "labday", "ids": [1]}"#.to_owned());
    parts.dated("d");
    parts
}

fn what_tells_results_apart() -> Parts {
    let mut parts = Parts::default();
    parts.event(1, "labitem", "2026-03-08", "");
    let name = "n".repeat(MIB / 16);
    let rows: Vec<String> = (0..64)
        .map(|i| format!(r#"["{name}", "{i}", "u"]"#))
        .collect();
    parts.detail(1, format!(r#"{{"rows": [{}]}}"#, rows.join(",")));
    series(&mut parts, &name, "u", 64);
    parts.event(2, "lab", "2026-03-08", r#", "key": "d""#);
    parts.detail(2, r#"{"type": "labday", "ids": [1]}"#.to_owned());
    parts.dated("d");
    parts
}

/// Lab days merged one into the next, each listing a lab event hidden
fn the_lists_of_hidden_lab_days_merged() -> Parts {
    let mut parts = Parts::default();
    for i in 0..300 {
        let (day, item) = (1 + i, 1000 + i);
        parts.event(day, "lab", "2026-03-08", &format!(r#", "key": "k{day}""#));
        parts.event(
            item,
            "labitem",
            "2026-03-08",
            &format!(r#", "key": "k{item}""#),
        );
        parts.detail(day, format!(r#"{{"ids": [{item}]}}"#));
        parts.edit(&format!("k{item}"), "hide", None, "{}");
    }
    for day in (1..300).rev() {
        parts.merge(day, day + 1);
    }
    parts
}

/// Entries of one id, which share the address of their file
fn the_address_of_entries_of_one_id() -> Parts {
    let mut parts = Parts::default();
    for _ in 0..8 {
        parts.event(1, "visit", "2026-03-08", "");
    }
    let url = "u".repeat(MIB / 2);
    parts.detail(1, format!(r#"{{"type": "file", "url": "{url}"}}"#));
    parts
}

/// An entry holding a file, kept where another that holds one is hidden
fn an_entry_kept_for_its_file() -> Parts {
    let mut parts = Parts::default();
    let sub = format!(r#", "sub": "{}""#, "s".repeat(4 * MIB));
    parts.event(1, "visit", "2026-03-08", &sub);
    parts.visit(2);
    for id in [1, 2] {
        parts.detail(id, r#"{"type": "file", "url": "u"}"#.to_owned());
    }
    parts.edit("k2", "hide", None, "{}");
    parts
}

// one after another: each takes much memory
#[test]
fn each_copy_counts() {
    let scenes: [(&str, Scene, u64); 10] = [
        (
            "each_import_and_time_a_merged_row_is_given",
            each_import_and_time_a_merged_row_is_given,
            COPY_PAIRS,
        ),
        (
            "the_day_a_merged_line_is_from",
            the_day_a_merged_line_is_from,
            COPY_SUB,
        ),
        (
            "a_time_typed_for_an_entry",
            a_time_typed_for_an_entry,
            COPY_TIME,
        ),
        (
            "a_title_given_to_a_stay",
            a_title_given_to_a_stay,
            COPY_STAY,
        ),
        (
            "a_lab_event_split_in_two_counts_what_the_new_one_has",
            a_lab_event_split_in_two_counts_what_the_new_one_has,
            COPY_SPLIT,
        ),
        (
            "where_each_result_off_its_event_s_day_came_in",
            where_each_result_off_its_event_s_day_came_in,
            COPY_ROWS,
        ),
        (
            "what_tells_results_apart",
            what_tells_results_apart,
            COPY_SAME,
        ),
        (
            "the_lists_of_hidden_lab_days_merged",
            the_lists_of_hidden_lab_days_merged,
            COPY_LISTS,
        ),
        (
            "the_address_of_entries_of_one_id",
            the_address_of_entries_of_one_id,
            COPY_ADDRESS,
        ),
        (
            "an_entry_kept_for_its_file",
            an_entry_kept_for_its_file,
            COPY_KEPT,
        ),
    ];
    for (name, scene, pad) in scenes {
        let mut parts = scene();
        parts.pad_copied(pad);
        assert_eq!(parts.outcome(), TOO_MUCH, "{name}");
    }
}

#[test]
fn the_keys_an_export_says_a_rule_moves_count() {
    let mut parts = Parts::default();
    parts.event(
        1,
        "visit",
        "2026-03-08",
        &format!(r#", "key": "{}""#, "k".repeat(MIB / 32)),
    );
    parts.edit("rule", "kind_rule", None, "{}");
    let Ok((records, edits)) = parts.records() else {
        return assert_eq!(parts.outcome(), TOO_MUCH);
    };
    let mut rows = edits::rows();
    rows.edits = edits;
    let listed = format!(r#"[{{"id": 1, "ids": [{}]}}]"#, vec!["1"; 4096].join(","));
    let listed = crate::common::recorded::parsed(&listed).unwrap_or(Value::Null);
    let got = corrections(&rows, edits::list(&listed), &records.events);
    assert_eq!(got.err(), TOO_MUCH);
}

#[test]
fn a_long_typed_time_given_to_many_entries_has_a_limit() {
    let mut parts = Parts::default();
    for id in 0..300 {
        parts.event(10 + id, "labitem", "2026-03-08", r#", "key": "i""#);
    }
    // read as a time, its parts of a second cut off
    let typed = format!(r#"{{"t": "2026-03-10T09:00:00.{}"}}"#, "1".repeat(MIB));
    parts.edit("i", "date", None, &typed);
    assert_eq!(parts.outcome(), TOO_MUCH);
}

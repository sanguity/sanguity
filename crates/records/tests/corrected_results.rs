//! A result found again by the value the page shows, and the hour a record's time shows on a person's clock

use pycompat::json::{Options, Value, read};
use pycompat::zone::Zone;
use records::labs::same::says;
use records::labs::series::clock_of;

fn point(said: &str) -> Vec<Value> {
    let options = Options {
        max_depth: 4,
        keep_decimals: false,
    };
    match read(said, &options).map(|read| read.value) {
        Ok(Value::Array(cells)) => cells,
        _ => Vec::new(),
    }
}

/// `routes_edits._result_matches`: the same words, else the same number with the same comparator
#[test]
fn a_value_is_found_however_its_number_is_written() {
    let number = point(r#"["2026-03-07", 5.0, null, null, "", "5.00", ""]"#);
    for said in ["5.00", " 5 ", "5.0"] {
        assert!(says(&number, said), "{said}");
    }
    for said in ["", "<5", "5.1", "five"] {
        assert!(!says(&number, said), "{said}");
    }
    let bound = point(r#"["2026-03-07", 6, null, null, "", "<6", ""]"#);
    assert!(says(&bound, "< 6.0") && !says(&bound, "6"));
    let words = point(r#"["2026-03-07", "Trace", "", ""]"#);
    assert!(says(&words, "Trace ") && !says(&words, "trace"));
}

/// `phone_timeline._Times.at`, what follows the day
#[test]
fn the_hour_a_record_shows() {
    let zone = Zone::named("America/New_York").unwrap();
    let shown = [
        ("2026-03-01T10:05:59", Some("T10:05")),
        ("2026-03-01T02:30:00Z", Some("T21:30")),
        ("2026-07-01T02:30:00Z", Some("T22:30")),
        ("2026-03-01", Some("")),
        ("March 1, 2026 10:30", None),
        ("1/2/2026", None),
        ("", None),
    ];
    for (t, clock) in shown {
        assert_eq!(clock_of(t, &zone).as_deref(), clock, "{t}");
    }
}

//! The hour a record's time shows on a person's clock

use pycompat::zone::Zone;
use records::labs::series::clock_of;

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

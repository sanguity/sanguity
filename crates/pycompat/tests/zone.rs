//! Zones against the table Python wrote (`python3 tools/pycompat_data.py zones`, which says what its lines hold), and
//! against themselves for the years whose rules may still change.

use pycompat::date::{Date, DateTime, Offset};
use pycompat::zone::{Transition, Zone};

const TABLE: &str = include_str!("data/zones.tsv");
const ZONES: usize = 14;
/// 1970-01-01's `toordinal()`
const EPOCH: i64 = 719_163;

/// The time `seconds` from 1970-01-01T00:00, without an offset
fn wall(seconds: i64) -> DateTime {
    let within = seconds.rem_euclid(86_400);
    DateTime {
        date: Date::from_ordinal(EPOCH + seconds.div_euclid(86_400)).unwrap_or(Date {
            year: 0,
            month: 0,
            day: 0,
        }),
        hour: u8::try_from(within / 3600).unwrap_or(99),
        minute: u8::try_from(within / 60 % 60).unwrap_or(99),
        second: u8::try_from(within % 60).unwrap_or(99),
        micro: 0,
        offset: None,
    }
}

fn utc(seconds: i64) -> DateTime {
    DateTime {
        offset: Some(Offset(0, 0)),
        ..wall(seconds)
    }
}

fn seconds(time: &DateTime) -> i64 {
    (time.date.ordinal() - EPOCH) * 86_400
        + i64::from(time.hour) * 3600
        + i64::from(time.minute) * 60
        + i64::from(time.second)
}

fn offset(time: Option<DateTime>) -> String {
    match time.and_then(|time| time.offset) {
        Some(Offset(seconds, 0)) => seconds.to_string(),
        _ => "!".to_owned(),
    }
}

fn folds(zone: &Zone, wall: &DateTime) -> [String; 2] {
    [false, true].map(|fold| offset(Some(zone.instant(wall, fold))))
}

/// Ireland's summer time is its winter in the tzdata's main form, and its summer in the other
fn dst(name: &str, change: &Transition) -> String {
    match name {
        "Europe/Dublin" => "-".to_owned(),
        _ => u8::from(change.dst).to_string(),
    }
}

/// A change as the table writes it, with what the zone says about it
fn about(zone: &Zone, change: &Transition) -> Vec<String> {
    let t = seconds(&change.at);
    let (before, after) = (i64::from(change.before.0), i64::from(change.after.0));
    let mut fields = vec![
        "c".to_owned(),
        t.to_string(),
        before.to_string(),
        after.to_string(),
        change.name.clone(),
        dst(zone.name(), change),
    ];
    fields.extend([-60, 0, 60].map(|by| offset(zone.local(&utc(t + by)))));
    let (low, high) = (t + before.min(after), t + before.max(after));
    let walls = [
        low - 60,
        low,
        (low + high).div_euclid(2),
        high - 60,
        high,
        high + 60,
    ];
    fields.extend(walls.map(|at| folds(zone, &wall(at)).join("/")));
    fields
}

#[test]
fn walls_match_python() -> Result<(), &'static str> {
    let mut zone = Zone::utc();
    let mut changes = Vec::new();
    let (mut zones, mut compared, mut differ) = (0, 0, Vec::new());
    let mut lines = TABLE.lines().peekable();
    while let Some(line) = lines.next() {
        let row: Vec<&str> = line.split('\t').collect();
        let said: Vec<String> = match row.as_slice() {
            ["z", name] => {
                zone = Zone::named(name).ok_or("a zone of the table isn't known")?;
                changes = zone.transitions(1970, 2026);
                changes.reverse();
                zones += 1;
                row.iter().map(|&field| field.to_owned()).collect()
            }
            ["c", ..] => {
                let found = changes.pop();
                let said = found
                    .map(|change| about(&zone, &change))
                    .unwrap_or_default();
                if !lines.peek().is_some_and(|next| next.starts_with("c\t")) && !changes.is_empty()
                {
                    differ.push(format!(
                        "{}: {} changes too many",
                        zone.name(),
                        changes.len()
                    ));
                }
                said
            }
            ["w", at, ..] => {
                let mut said = vec!["w".to_owned(), (*at).to_owned()];
                said.extend(folds(&zone, &DateTime::parse(at).ok_or("a time")?));
                said
            }
            ["u", at, ..] => {
                let instant = DateTime::parse(at).ok_or("a time")?;
                let local = zone.local(&instant).map(|local| local.isoformat());
                let name = zone.abbreviation(&instant);
                let none = || "!".to_owned();
                vec![
                    "u".to_owned(),
                    (*at).to_owned(),
                    local.unwrap_or_else(none),
                    name.unwrap_or_else(none),
                ]
            }
            _ => return Err("a line of no known kind"),
        };
        compared += 1;
        if said != row {
            differ.push(format!("{}: Python {line}, Rust {said:?}", zone.name()));
        }
    }
    assert_eq!(zones, ZONES);
    assert_eq!(compared, TABLE.lines().count());
    assert!(compared > 1000, "{compared}");
    let first: Vec<&String> = differ.iter().take(5).collect();
    assert!(
        differ.is_empty(),
        "{} differ, the first: {first:#?}",
        differ.len()
    );
    Ok(())
}

fn names() -> Vec<&'static str> {
    TABLE
        .lines()
        .filter_map(|line| line.strip_prefix("z\t"))
        .collect()
}

/// Whatever a zone's rules come to be: its clock at and around each change, and a wall clock time there
#[test]
fn rules_hold_in_years_still_to_come() -> Result<(), &'static str> {
    let mut seen = 0;
    for name in names() {
        let zone = Zone::named(name).ok_or("unknown")?;
        for change in zone.transitions(2027, 2037) {
            seen += 1;
            let t = seconds(&change.at);
            let (before, after) = (change.before.0, change.after.0);
            assert!(before != after, "{name}");
            assert_eq!(
                offset(zone.local(&utc(t - 1))),
                before.to_string(),
                "{name}"
            );
            assert_eq!(offset(zone.local(&utc(t))), after.to_string(), "{name}");
            let middle = t + i64::from(before + after).div_euclid(2);
            let both = [before.to_string(), after.to_string()];
            assert_eq!(folds(&zone, &wall(middle)), both, "{name}");
        }
        for month in 1..=12 {
            let noon = wall(seconds(
                &DateTime::parse(&format!("9999-{month:02}-15T12:00")).ok_or("a time")?,
            ));
            let there = zone.instant(&noon, false);
            let back = there.to_utc().and_then(|utc| zone.local(&utc));
            assert_eq!(
                back.map(|back| back.isoformat()),
                Some(there.isoformat()),
                "{name}"
            );
        }
    }
    assert!(seen > 100, "{seen}");
    Ok(())
}

#[test]
fn new_york_repeats_and_skips() -> Result<(), &'static str> {
    let zone = Zone::named("America/New_York").ok_or("unknown")?;
    let at = |wall: &str, fold| {
        let wall = DateTime::parse(wall).ok_or("a time")?;
        Ok::<_, &str>(zone.instant(&wall, fold).isoformat())
    };
    assert_eq!(at("2026-11-01T01:30", false)?, "2026-11-01T01:30:00-04:00");
    assert_eq!(at("2026-11-01T01:30", true)?, "2026-11-01T01:30:00-05:00");
    assert_eq!(at("2026-03-08T02:30", false)?, "2026-03-08T02:30:00-05:00");
    assert_eq!(at("2026-03-08T02:30", true)?, "2026-03-08T02:30:00-04:00");
    // an offset the time came with is passed over, and the microseconds stay
    assert_eq!(
        at("2026-07-01T12:00:00.000005+09:00", false)?,
        "2026-07-01T12:00:00.000005-04:00"
    );
    let local = |instant: &str| {
        let instant = DateTime::parse(instant).ok_or("a time")?;
        Ok::<_, &str>(zone.local(&instant).map(|local| local.isoformat()))
    };
    assert_eq!(
        local("2026-11-01T08:30:00.25+03:00")?.as_deref(),
        Some("2026-11-01T01:30:00.250000-04:00")
    );
    // a time without an offset is no instant, and these fall outside the years there are
    assert_eq!(local("2026-11-01T01:30")?, None);
    assert_eq!(local("0001-01-01T00:00:00+00:00")?, None);
    assert_eq!(local("0001-01-01T00:00:00+01:00")?, None);
    Ok(())
}

/// `tzname()` is of an instant: a time without an offset is none, as are the ones outside the years there are
#[test]
fn a_zone_names_its_time() -> Result<(), &'static str> {
    let named = |zone: &str, at: &str| {
        let zone = Zone::named(zone).ok_or("unknown")?;
        Ok::<_, &str>(zone.abbreviation(&DateTime::parse(at).ok_or("a time")?))
    };
    let new_york = |at| named("America/New_York", at);
    assert_eq!(
        new_york("2026-11-01T05:59:59+00:00")?.as_deref(),
        Some("EDT")
    );
    assert_eq!(
        new_york("2026-11-01T01:00:00-05:00")?.as_deref(),
        Some("EST")
    );
    assert_eq!(named("UTC", "2026-01-01T00:00Z")?.as_deref(), Some("UTC"));
    assert_eq!(new_york("2026-11-01T01:30")?, None);
    assert_eq!(new_york("0001-01-01T00:00:00+00:00")?, None);
    Ok(())
}

#[test]
fn utc_is_a_zone_of_its_own() -> Result<(), &'static str> {
    let named = Zone::named("UTC").ok_or("unknown")?;
    for zone in [Zone::utc(), named] {
        assert_eq!(zone.name(), "UTC");
        assert!(zone.transitions(1970, 2026).is_empty());
        let first = DateTime::parse("0001-01-01T00:00").ok_or("a time")?;
        assert_eq!(
            zone.instant(&first, true).isoformat(),
            "0001-01-01T00:00:00+00:00"
        );
    }
    Ok(())
}

#[test]
fn only_the_years_asked_for() -> Result<(), &'static str> {
    let zone = Zone::named("America/New_York").ok_or("unknown")?;
    let years = |from, to| {
        let found = zone.transitions(from, to);
        found
            .iter()
            .map(|change| change.at.isoformat())
            .collect::<Vec<_>>()
    };
    assert_eq!(
        years(2026, 2026),
        ["2026-03-08T07:00:00+00:00", "2026-11-01T06:00:00+00:00"]
    );
    assert!(years(2026, 2025).is_empty());
    // Python has no time before year 1 or after 9999 to start or end at
    assert!(years(0, 1).is_empty());
    assert!(years(9999, 9999).is_empty());
    assert!(years(i32::MIN, i32::MAX).is_empty());
    assert!(years(9998, 9998).len() < 5);
    Ok(())
}

#[test]
fn an_unknown_zone_is_none() {
    let long = "A".repeat(4096);
    for name in [
        "",
        "Nowhere/Town",
        "America",
        "America/",
        "america/new_york",
        "utc",
        "Etc/Unknown",
        " UTC",
        "America/New_York ",
        "America/New_York\0",
        "/usr/share/zoneinfo/UTC",
        "../zoneinfo/UTC",
        "America/../America/New_York",
        "./UTC",
        "America//New_York",
        "America\\New_York",
        "posix/America/New_York",
        "right/America/New_York",
        "zone.tab",
        "UTC0",
        "<+05>-5",
        "EST5EDT,M3.2.0,M11.1.0",
        "Amérique/Montréal",
        long.as_str(),
    ] {
        assert!(Zone::named(name).is_none(), "{name:?}");
    }
}

#[test]
fn a_known_name_is_kept_as_written() {
    // names every system's tzdata has: some older ones are in a package of their own, which need not be installed
    for name in [
        "Etc/UTC",
        "Etc/GMT",
        "Etc/GMT+12",
        "America/Argentina/La_Rioja",
        "America/Port-au-Prince",
    ] {
        assert_eq!(
            Zone::named(name)
                .map(|zone| zone.name().to_owned())
                .as_deref(),
            Some(name)
        );
    }
}

/// Should a later tzdata correct a past year of one of these zones, the machine's rules and the compiled-in ones differ
/// until `jiff-tzdb` has that release too: bring it up to it (`cargo update -p jiff-tzdb`)
#[test]
fn phone_and_system_rules_agree() -> Result<(), &'static str> {
    for name in names() {
        let system = Zone::named(name).ok_or("unknown to the system")?;
        let phone = Zone::bundled(name).ok_or("not compiled in")?;
        assert_eq!(phone.name(), name);
        let changes = |zone: &Zone| {
            let found = zone.transitions(1970, 2026);
            let about = |c: &Transition| {
                (
                    seconds(&c.at),
                    c.before.0,
                    c.after.0,
                    c.name.clone(),
                    dst(name, c),
                )
            };
            found.iter().map(about).collect::<Vec<_>>()
        };
        assert_eq!(changes(&system), changes(&phone), "{name}");
        for at in ["0001-01-01T00:00", "1970-01-01T00:00", "2026-12-31T23:59"] {
            let at = DateTime::parse(at).ok_or("a time")?;
            assert_eq!(folds(&system, &at), folds(&phone, &at), "{name}");
        }
    }
    assert!(Zone::bundled("america/new_york").is_none());
    assert!(Zone::bundled("../UTC").is_none());
    Ok(())
}

#[test]
fn debug_says_the_type_alone() {
    let zone = Zone::named("Europe/Paris");
    let changes = zone.as_ref().map(|zone| zone.transitions(2026, 2026));
    assert_eq!(format!("{zone:?}"), "Some(Zone)");
    assert_eq!(format!("{changes:?}"), "Some([Transition, Transition])");
}

/// Recife had summer time for one week in 2000, and Python, which looks day by day, finds both changes
#[test]
fn changes_a_week_apart() -> Result<(), &'static str> {
    let zone = Zone::named("America/Recife").ok_or("unknown")?;
    let found = zone.transitions(2000, 2000);
    let at: Vec<String> = found.iter().map(|change| change.at.isoformat()).collect();
    assert_eq!(
        at,
        [
            "2000-02-27T02:00:00+00:00",
            "2000-10-08T03:00:00+00:00",
            "2000-10-15T02:00:00+00:00"
        ]
    );
    Ok(())
}

/// The last day of 9999 keeps the offset of the weeks before it, whatever that comes to be
#[test]
fn the_last_day_there_is() -> Result<(), &'static str> {
    let zone = Zone::named("Australia/Sydney").ok_or("unknown")?;
    let there = |instant: &str| {
        let instant = DateTime::parse(instant).ok_or("a time")?;
        Ok::<_, &str>(offset(zone.local(&instant)))
    };
    assert_eq!(
        there("9999-12-31T12:00:00+00:00")?,
        there("9999-12-15T12:00:00+00:00")?
    );
    Ok(())
}

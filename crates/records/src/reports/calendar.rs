//! The calendar feed: a person's appointments, expected labs, reminders and dates on one profile, as iCalendar text
//! (`server/calendar.py`)

mod reminders;
mod sources;
mod zones;

use pycompat::date::{Date, DateTime, Offset};
use pycompat::json::{Value, py_str};
use pycompat::number::round_to;
use pycompat::text::{is_space, join_words, upper};
use pycompat::zone::Zone;
use vault::lookup::CalendarIds;

use crate::assemble::Assembled;
use crate::error::{LogicError, Table};
use crate::snapshot::ctx::{Ctx, Settings};
use crate::snapshot::records::Map;
use crate::snapshot::rows::Rows;
use reminders::{Reminders, Told, reminders, supplies};
use sources::{Dated, appointments, claim_appeals, draws, expected, followups, records_requests};
pub use zones::vtimezone;

/// The days a recurring reminder or an expected draw may be of
const FIRST_DAY: Date = Date {
    year: 1900,
    month: 1,
    day: 1,
};
const LAST_DAY: Date = Date {
    year: 2200,
    month: 12,
    day: 31,
};
/// The calendar's own last day, which has no next one for an event to end on
const CALENDAR_END: Date = Date {
    year: 9999,
    month: 12,
    day: 31,
};
const WEEK: [&str; 7] = ["mo", "tu", "we", "th", "fr", "sa", "su"];

/// A row or a schedule line that can't be read, and so is not in the feed
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct LeftOut {
    pub table: Table,
    pub id: i64,
}

/// A feed's text, and what is left out of it
#[derive(Clone, PartialEq, Eq)]
pub struct Built {
    pub text: String,
    pub left_out: Vec<LeftOut>,
}

/// The type's name only: it holds a person's dates
impl std::fmt::Debug for Built {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str("Built")
    }
}

/// One person's feed of one profile, as it is set
#[derive(Clone, Copy)]
pub struct Feed<'a> {
    pub profile: i64,
    pub profile_name: &'a str,
    /// Whose feed it is; none shows no one's words
    pub user: Option<i64>,
    /// Full detail, else minimal
    pub full: bool,
    pub labs: bool,
    pub meds: bool,
    /// The zone of the browser that set it up
    pub tz: Option<&'a str>,
}

/// The type's name only: it holds a person's names
impl std::fmt::Debug for Feed<'_> {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str("Feed")
    }
}

/// `str()` of a value that may be missing
fn text_of(value: Option<&Value>) -> String {
    py_str(value.unwrap_or(&Value::Null))
}

fn truthy(value: Option<&Value>) -> bool {
    value.is_some_and(pycompat::json::truthy)
}

/// `str(value or "")`
fn said_of(value: Option<&Value>) -> String {
    value
        .filter(|v| pycompat::json::truthy(v))
        .map_or_else(String::new, py_str)
}

fn object(value: &Value) -> Option<&Map> {
    match value {
        Value::Object(map) => Some(map),
        _ => None,
    }
}

fn items(value: Option<&Value>) -> &[Value] {
    match value {
        Some(Value::Array(items)) => items,
        _ => &[],
    }
}

fn unreadable(table: &'static str) -> LogicError {
    LogicError::Unreadable(Table(table))
}

/// The identifier of an upcoming item of the records
pub fn ident(upcoming: &Map) -> String {
    let named = said_of(upcoming.get("key"));
    if !named.is_empty() {
        return format!("upcoming|{named}");
    }
    let [t, title, place] = ["t", "title", "where"].map(|k| text_of(upcoming.get(k)));
    format!("upcoming|{t}|{title}|{place}")
}

/// A content line folded at 75 bytes, never inside a character, with its CRLF
pub fn fold(line: &str) -> String {
    let mut out = String::with_capacity(line.len() + 2);
    // continuation lines start with the space
    let (mut held, mut most) = (0, 75);
    for c in line.chars() {
        if held + c.len_utf8() > most {
            out.push_str("\r\n ");
            (held, most) = (0, 74);
        }
        out.push(c);
        held += c.len_utf8();
    }
    out.push_str("\r\n");
    out
}

/// A control character other than a tab or a line break
fn is_control(c: char) -> bool {
    matches!(c, '\0'..='\u{8}' | '\u{b}' | '\u{c}' | '\u{e}'..='\u{1f}' | '\u{7f}'..='\u{9f}')
}

/// A control that turns the words after it round
pub(super) fn is_direction(c: char) -> bool {
    matches!(c, '\u{61c}' | '\u{200e}' | '\u{200f}' | '\u{202a}'..='\u{202e}' | '\u{2066}'..='\u{2069}')
}

/// A TEXT value
fn escape(text: &str) -> String {
    let mut out = String::with_capacity(text.len());
    let mut chars = text
        .chars()
        .filter(|&c| !is_control(c) && !is_direction(c))
        .peekable();
    while let Some(c) = chars.next() {
        match c {
            '\\' | ';' | ',' => out.extend(['\\', c]),
            '\r' => {
                if chars.peek() == Some(&'\n') {
                    chars.next();
                }
                out.push_str("\\n");
            }
            '\n' => out.push_str("\\n"),
            c => out.push(c),
        }
    }
    out
}

/// A medication's text for a summary: direction and control characters left out (a whitespace one becomes a space),
/// spaces one
fn feed_name(text: &str) -> String {
    let kept: String = text
        .chars()
        .filter(|&c| !is_direction(c))
        .filter_map(|c| match c {
            c if is_control(c) => is_space(c).then_some(' '),
            c => Some(c),
        })
        .collect();
    join_words(&kept)
}

fn later(day: Date, by: i64) -> Option<Date> {
    Date::from_ordinal(day.ordinal().checked_add(by)?)
}

fn day_stamp(day: Date) -> String {
    format!("{}{:02}{:02}", day.year, day.month, day.day)
}

/// `%Y%m%dT%H%M%S`, the year unpadded as the server writes it
fn time_stamp(time: &DateTime) -> String {
    let (hour, minute, second) = (time.hour, time.minute, time.second);
    format!("{}T{hour:02}{minute:02}{second:02}", day_stamp(time.date))
}

fn utc_stamp(time: &DateTime) -> Option<String> {
    Some(time_stamp(&time.to_utc()?) + "Z")
}

/// The wall time `by` minutes on, on the same offset
fn minutes_on(time: DateTime, by: i64) -> Option<DateTime> {
    let total = i64::from(time.hour) * 60 + i64::from(time.minute) + by;
    Some(DateTime {
        date: later(time.date, total.div_euclid(1440))?,
        hour: u8::try_from(total.div_euclid(60).rem_euclid(24)).ok()?,
        minute: u8::try_from(total.rem_euclid(60)).ok()?,
        ..time
    })
}

fn wall(date: Date, hour: u8, minute: u8, second: u8) -> DateTime {
    DateTime {
        date,
        hour,
        minute,
        second,
        micro: 0,
        offset: None,
    }
}

/// The clock `offset` ahead of a time in UTC
fn ahead(utc: &DateTime, offset: Offset) -> Option<DateTime> {
    let seconds = i64::from(utc.hour) * 3600
        + i64::from(utc.minute) * 60
        + i64::from(utc.second)
        + i64::from(offset.0);
    let past = seconds.rem_euclid(86_400);
    Some(wall(
        later(utc.date, seconds.div_euclid(86_400))?,
        u8::try_from(past / 3600).ok()?,
        u8::try_from(past / 60 % 60).ok()?,
        u8::try_from(past % 60).ok()?,
    ))
}

/// When an event is
enum When {
    AllDay(Date),
    /// A start, aware where the record gave an offset; it ends an hour later
    At(DateTime),
    /// A reminder's own DTSTART, DTEND and RRULE, with its alarm
    Recurring(Vec<String>),
}

struct Event {
    ident: String,
    summary: String,
    description: String,
    when: When,
    location: Option<String>,
    tentative: bool,
}

impl Event {
    fn all_day(ident: String, summary: String, description: String, day: Date) -> Event {
        Event {
            ident,
            summary,
            description,
            when: When::AllDay(day),
            location: None,
            tentative: false,
        }
    }
}

/// The feed's lines as its events are written into it
struct Written<'a> {
    text: String,
    profile: i64,
    ids: &'a CalendarIds,
    /// DTSTAMP of each event
    stamp: String,
    /// The zone of the browser that set the feed up
    zone: Option<Zone>,
    link: Option<String>,
}

impl Written<'_> {
    fn line(&mut self, line: &str) {
        self.text.push_str(&fold(line));
    }

    /// A DTSTART and a DTEND; none where one is past the calendar's ends
    fn times(&self, start: DateTime) -> Option<[String; 2]> {
        let end = minutes_on(start, 60)?;
        let in_utc = |time: DateTime| match (&time.offset, &self.zone) {
            (Some(_), _) => utc_stamp(&time),
            (None, Some(zone)) => utc_stamp(&zone.instant(&time, false)),
            // floating local time
            (None, None) => Some(time_stamp(&time)),
        };
        Some([
            format!("DTSTART:{}", in_utc(start)?),
            format!("DTEND:{}", in_utc(end)?),
        ])
    }

    /// Writes an event; one whose end is past the calendar's last day is left out
    fn event(&mut self, event: Event) {
        let recurring = matches!(event.when, When::Recurring(_));
        let all_day = matches!(event.when, When::AllDay(_));
        let when = match event.when {
            When::AllDay(day) => later(day, 1).map(|next| {
                vec![
                    format!("DTSTART;VALUE=DATE:{}", day_stamp(day)),
                    format!("DTEND;VALUE=DATE:{}", day_stamp(next)),
                ]
            }),
            When::At(start) => self.times(start).map(Vec::from),
            When::Recurring(lines) => Some(lines),
        };
        let Some(when) = when else { return };
        let uid = self.ids.uid(&format!("{}|{}", self.profile, event.ident));
        self.line("BEGIN:VEVENT");
        self.line(&format!("UID:{uid}"));
        self.line(&format!("DTSTAMP:{}", self.stamp));
        for line in when {
            self.line(&line);
        }
        let summary = escape(&event.summary);
        self.line(&format!("SUMMARY:{summary}"));
        self.line(&format!("DESCRIPTION:{}", escape(&event.description)));
        if let Some(link) = self.link.clone() {
            self.line(&format!("URL:{link}"));
        }
        self.line("CLASS:PRIVATE");
        // what is tentative is all day
        let free = all_day || recurring;
        self.line(if free {
            "TRANSP:TRANSPARENT"
        } else {
            "TRANSP:OPAQUE"
        });
        self.line(if event.tentative {
            "STATUS:TENTATIVE"
        } else {
            "STATUS:CONFIRMED"
        });
        if let Some(location) = event.location.filter(|l| !l.is_empty()) {
            self.line(&format!("LOCATION:{}", escape(&location)));
        }
        if recurring {
            // the calendar app reminds at the time itself
            self.line("BEGIN:VALARM");
            self.line("ACTION:DISPLAY");
            self.line(&format!("DESCRIPTION:{summary}"));
            self.line("TRIGGER:PT0M");
            self.line("END:VALARM");
        }
        self.line("END:VEVENT");
    }
}

/// A feed's zone by name: UTC under its own names, else the one of the database. `_zone`.
fn feed_zone(name: &str) -> Option<Zone> {
    match upper(name).as_str() {
        "UTC" | "ETC/UTC" | "GMT" => Some(Zone::utc()),
        _ => Zone::named(name),
    }
}

/// The feed as iCalendar text. `rows` still hold the results' and series' bodies; `watch` is the merged watch summary,
/// null where there is none, and whether some of the phone's doses were left out of it; `base` is where the app is
/// opened, for the link back. `assembled` is none for a profile with no records, which may still have dates of its own.
/// A line or a row that can't be read is left out and named.
pub fn build(
    assembled: Option<&Assembled>,
    rows: &Rows,
    watch: (&Value, bool),
    feed: &Feed<'_>,
    base: Option<&str>,
    ids: &CalendarIds,
    ctx: &Ctx<'_>,
) -> Result<Built, LogicError> {
    let tz = feed.tz.filter(|tz| !tz.is_empty());
    let zone = tz.and_then(feed_zone);
    // days are taken in the person's own zone, as the pages take them, else in the feed's
    let theirs = feed.user.and_then(|user| {
        let settings = Settings::resolve(rows, None, Some(user), ctx.edition);
        feed_zone(settings.text("dates.timeZone"))
    });
    let days_in = theirs.as_ref().or(zone.as_ref());
    let utc = Zone::utc();
    let now = days_in.unwrap_or(&utc).local(&ctx.now);
    let today = now.map_or(ctx.today, |now| now.date);
    let stamp = utc_stamp(&ctx.now).ok_or(LogicError::Clock)?;
    let link = base
        .filter(|base| !base.is_empty())
        .map(|base| format!("{}/?profile={}", base.trim_end_matches('/'), feed.profile));
    // "Details are in Sanguity: <link>", or "Details are in Sanguity."
    let there = link
        .as_ref()
        .map_or_else(|| ".".to_owned(), |l| format!(": {l}"));
    let opened = link
        .as_ref()
        .map_or_else(String::new, |l| format!("\nOpen Sanguity: {l}"));

    let mut left_out = Vec::new();
    let scheduled = match assembled {
        Some(assembled) if feed.meds => {
            let told = Told {
                full: feed.full,
                today,
                server: ctx.zone,
                there: &there,
                link: link.as_deref(),
            };
            reminders(assembled, &told, &mut left_out)?
        }
        _ => Reminders::default(),
    };

    let mut out = Written {
        text: String::new(),
        profile: feed.profile,
        ids,
        stamp,
        zone: zone.clone(),
        link: link.clone(),
    };
    for line in [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//Sanguity//Calendar feed//EN",
        "CALSCALE:GREGORIAN",
        "METHOD:PUBLISH",
    ] {
        out.line(line);
    }
    let name = match feed.full {
        true => format!("Sanguity \u{b7} {}", feed.profile_name),
        false => "Sanguity".to_owned(),
    };
    out.line(&format!("X-WR-CALNAME:{}", escape(&name)));
    out.line("REFRESH-INTERVAL;VALUE=DURATION:PT6H");
    out.line("X-PUBLISHED-TTL:PT6H");
    if let Some(tz) = tz.filter(|_| zone.is_none()) {
        out.line(&format!("X-WR-TIMEZONE:{}", escape(tz)));
    }
    for (zone, from, to) in scheduled.zones.values() {
        out.text.push_str(&vtimezone(zone, *from, *to));
    }

    if let Some(assembled) = assembled {
        for one in appointments(assembled.records(), rows, today, days_in, ctx.zone) {
            let (summary, description) = if feed.full {
                let bits = [("With", &one.who), ("From", &one.source)];
                let mut bits: Vec<String> = bits
                    .into_iter()
                    .filter(|(_, said)| !said.is_empty())
                    .map(|(what, said)| format!("{what} {said}"))
                    .collect();
                bits.extend(link.as_ref().map(|l| format!("Open Sanguity: {l}")));
                let summary = match one.title.as_str() {
                    "" => "Appointment".to_owned(),
                    title => title.to_owned(),
                };
                let description = match bits.join("\n") {
                    said if said.is_empty() => "Details are in Sanguity.".to_owned(),
                    said => said,
                };
                (summary, description)
            } else {
                let description = format!("Details are in Sanguity{there}");
                ("Appointment".to_owned(), description)
            };
            out.event(Event {
                ident: one.ident,
                summary,
                description,
                when: one.at.map_or(When::AllDay(one.day), When::At),
                location: feed.full.then_some(one.place),
                tentative: false,
            });
        }
    }

    if feed.labs {
        for on in expected(draws(rows, ctx)?, today) {
            // a gap is 400 days at most
            let gap = f64::from(u16::try_from(on.gap).unwrap_or_default());
            let weeks = round_to(gap / 7.0, 0);
            let rhythm = if weeks < 9.0 {
                format!("about every {weeks:.0} weeks")
            } else {
                format!("about every {:.0} months", round_to(gap / 30.4, 0))
            };
            let (summary, description) = if feed.full {
                (
                    format!("Labs expected ({})", on.panels.join(", ")),
                    format!(
                        "Expected, not scheduled. These labs have been drawn {rhythm}; the last was on {}. Nothing is \
                         booked: check with your care team.{opened}",
                        on.last.isoformat()
                    ),
                )
            } else {
                (
                    "Labs expected".to_owned(),
                    format!(
                        "Expected, not scheduled: a guess from the usual rhythm of past draws. Details are in \
                         Sanguity{there}"
                    ),
                )
            };
            let ident = format!("labs|{}", on.panels.join("|"));
            out.event(Event {
                tentative: true,
                ..Event::all_day(ident, summary, description, on.day)
            });
        }
    }

    for event in scheduled.events {
        out.event(event);
    }
    if let Some(assembled) = assembled.filter(|_| feed.meds) {
        // a supply running low: its name only in a full feed
        let of = (feed.profile, today);
        let (low, uncounted) = supplies(assembled, rows, watch, of, ctx, &mut left_out);
        for (day, ident, name, end) in low {
            let summary = match name.as_str() {
                name if feed.full && !name.is_empty() => {
                    format!("Supply: {name}, counted to {end}")
                }
                _ => "Sanguity refill".to_owned(),
            };
            let description = format!(
                "Remind me, set on a medication's supply in Sanguity: its count is running low. Details are in \
                 Sanguity.{opened}"
            );
            out.event(Event::all_day(ident, summary, description, day));
        }
        for ident in uncounted {
            let description = format!(
                "Remind me, set on a medication's supply in Sanguity: its count can't be made, because something in \
                 the records couldn't be read. Details are in Sanguity.{opened}"
            );
            let summary = "Sanguity refill".to_owned();
            out.event(Event::all_day(ident, summary, description, today));
        }
    }

    // the words only in the feed of the person who chose them, and only while it is full
    let whose = feed.user.filter(|_| feed.full);
    let dated =
        |out: &mut Written<'_>, all: Vec<Dated>, generic: &str, said: &dyn Fn(bool) -> String| {
            for one in all {
                let theirs = one.words.is_some();
                let summary = one.words.unwrap_or_else(|| generic.to_owned());
                let description = said(theirs) + &opened;
                out.event(Event::all_day(one.ident, summary, description, one.day));
            }
        };
    dated(
        &mut out,
        followups(rows, whose, &mut left_out),
        "Sanguity follow-up",
        &|theirs| {
            if theirs {
                "You noted this follow-up in Sanguity.".to_owned()
            } else {
                "A follow-up you noted. Details are in Sanguity.".to_owned()
            }
        },
    );
    dated(
        &mut out,
        records_requests(rows, whose, &mut left_out),
        "Sanguity records request",
        &|_| {
            "The response date of the rule you picked for a records request. Details are in Sanguity.".to_owned()
        },
    );
    if let Some(assembled) = assembled {
        let appeals = claim_appeals(rows, assembled.records(), whose, &mut left_out);
        dated(&mut out, appeals, "Sanguity appeal", &|_| {
            "A date from the rule picked for an appeal of a claim or a dispute of a bill. Details are in Sanguity."
                .to_owned()
        });
    }
    out.line("END:VCALENDAR");
    Ok(Built {
        text: out.text,
        left_out,
    })
}

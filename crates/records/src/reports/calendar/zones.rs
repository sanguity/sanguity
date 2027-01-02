//! A zone's VTIMEZONE, its changes written as yearly rules (`server/med_reminders.vtimezone`)

use pycompat::zone::Zone;

/// A VTIMEZONE of the zone over the years `from` to `to`, as folded content lines
pub fn vtimezone(zone: &Zone, from: i32, to: i32) -> String {
    let _ = (zone, from, to);
    String::new()
}

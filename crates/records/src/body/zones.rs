//! Heart rate zones on workouts, as `server/hrzones.py` works them out: the common five zones, from the maximum heart
//! rate the person entered, or else 220 minus the age on the workout's day.

use crate::snapshot::records::Map;
use pycompat::json::Value;

/// Work out each workout's zones for the page, in place: a workout's "hr" becomes its average and maximum and, with a
/// maximum to go by, "zmax", "basis", "age" and with readings "zones", the readings left out. "hrZones" says what the
/// zones come from. `birth` is the birth date or "", `measured` the maximum entered, if any.
pub fn annotate(summary: &mut Map, birth: &str, measured: Option<&Value>) {}

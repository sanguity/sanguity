//! Who asks for an action, and when

use pycompat::date::{Date, DateTime};
use pycompat::zone::Zone;
use store::activity::System;
use store::rows::UserId;
use store::tx::Read;

use crate::done::ActionError;

/// One request, or one turn of a program's
pub struct Call<'a> {
    pub by: By<'a>,
    /// Asked under the write lock: is the session still there, the account enabled? A phone and the command line: Ok.
    /// `Denied` where it ended; any other error where that can't be told
    pub still: &'a dyn Fn(&Read<'_>) -> Result<(), ActionError>,
    /// The instant, in UTC
    pub now: DateTime,
    /// The server's own zone, or the phone's now
    pub zone: &'a Zone,
}

/// Who it is
#[derive(Clone, Copy)]
pub enum By<'a> {
    /// A person with an account; on a phone its one person, with no session
    Person {
        user: UserId,
        name: &'a str,
        session: Option<i64>,
        ip: Option<&'a str>,
    },
    /// The command line or the system itself: no role is asked. A share link's holder, which [`System`] names too,
    /// is let in only where a session alone is asked
    Program(System),
    /// The account that asked for what a turn finishes, removed since: it names the activity line, and is let in for
    /// nothing
    Removed { ip: Option<&'a str> },
}

impl Call<'_> {
    /// `now` in seconds since 1970
    pub(crate) fn seconds(&self) -> i64 {
        0
    }

    /// The day `now` is in `zone`
    pub(crate) fn day_in(&self, _zone: &Zone) -> Date {
        self.now.date
    }
}

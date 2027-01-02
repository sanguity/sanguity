//! What every request and timer is given

use std::any::Any;
use std::path::PathBuf;
use std::sync::Arc;

use actions::{Desk, Ears, Heard};
use pycompat::date::DateTime;
use pycompat::zone::Zone;
use store::error::StoreError;
use store::rows::{ProfileId, UserId};
use store::tx::Write;

use crate::log::Log;
use crate::routes::States;
use crate::settings::Settings;
use crate::signin::SignIn;
use crate::table::guard::Names;
use crate::table::once::Once;
use crate::workers::Wake;
use crate::{
    backups, build_load, demo, diagnostic, feeds, links, notify, ocr, offsite, outside,
    receiver_file, sharing, updates,
};

/// The time, asked of no one else
pub type Clock = Arc<dyn Fn() -> DateTime + Send + Sync>;

/// The folders the program works in
pub struct Places {
    pub data: PathBuf,
}

/// An open install as the server runs it. It is made in this order: the settings, the log and the wake; [`Hears`];
/// the desk; [`Rules`]; the gateway; then this
pub struct App {
    pub desk: Arc<Desk>,
    pub settings: Arc<Settings>,
    /// The server's own zone
    pub zone: Zone,
    pub now: Clock,
    pub out: Arc<net::Gateway>,
    pub freeze: Arc<dyn Freeze>,
    pub signin: SignIn,
    pub log: Arc<Log>,
    pub wake: Arc<Wake>,
    pub once: Once,
    /// The public addresses, as last read
    pub names: Arc<Names>,
    pub demo: demo::State,
    pub sharing: sharing::Window,
    pub links: links::ShareThrottle,
    pub feeds: feeds::FeedThrottle,
    pub offsite: offsite::runs::State,
    pub updates: updates::State,
    pub notify: notify::State,
    pub reading: ocr::reading::State,
    pub diagnostic: diagnostic::Errors,
    pub outside: outside::State,
    pub backups: backups::State,
    pub builds: build_load::Failed,
    pub receiver_file: receiver_file::State,
    /// Each area's own
    pub areas: States,
}

/// What hears what the desk saves
pub struct Hears {
    pub settings: Arc<Settings>,
    pub log: Arc<Log>,
    pub wake: Arc<Wake>,
    pub names: Arc<Names>,
}

impl Ears for Hears {
    fn heard(&self, what: Heard) {
        if matches!(what, Heard::SettingsChanged(_)) {
            self.names.forget();
        }
    }

    fn imported(
        &self,
        w: &Write<'_>,
        p: ProfileId,
        import: i64,
        by: Option<UserId>,
    ) -> Result<(), StoreError> {
        notify::imported(&self.settings, w, p, import, by)
    }
}

/// An update's hold on writing, and the count of what is writing
pub trait Freeze: Send + Sync {
    /// A write that `what` names may start, and is counted until what is given back is dropped. None once the freeze
    /// is on, unless it is `exempt`: let through, and counted all the same. A timer's turn asks this too, not exempt,
    /// and is skipped on None
    fn admit(&self, what: &'static str, exempt: bool) -> Option<Admitted>;
    /// A queue's turn: waits while the freeze is on, then counted as [`Freeze::admit`] counts
    fn hold(&self, what: &'static str) -> Admitted;
    /// What is writing now, by name, sorted: what the freeze waits for
    fn busy(&self) -> Vec<&'static str>;
    /// The freeze, while it is on
    fn frozen(&self) -> Option<Frozen>;
}

/// The name a request's change is counted by
pub const SAVING: &str = "a change being saved";

/// A write that may run
pub struct Admitted(pub Box<dyn Any + Send>);

/// A freeze that is on
pub struct Frozen {
    /// The version being updated to
    pub to: String,
}

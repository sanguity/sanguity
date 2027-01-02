//! Imports: what one brought, its undo, and an export loaded back

pub mod archive;
pub mod brought;
pub mod changed;
pub mod documents;
pub mod rows;
pub mod unapply;
pub mod undo;
pub mod watch;

use store::rows::UserId;

pub use crate::uploads::back;
pub use archive::{Loaded, load_archive, load_folder};
pub use changed::{Renamed, rename};
pub use undo::{Undone, undo};

/// The stored key of the notice that tells `user` of an import's new records
pub fn news_key(import: i64, user: UserId) -> String {
    format!("results:{import}:{}", user.0)
}

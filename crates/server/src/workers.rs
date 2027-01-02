//! The timers, one thread each

use std::time::Duration;

use crate::app::App;

/// Wakes a timer before its time
#[derive(Default)]
pub struct Wake;

/// A timer's work
pub struct Worker {
    pub name: &'static str,
    pub every: Duration,
    pub turn: fn(&App) -> Next,
}

/// When a timer's turn comes again
pub struct Next;

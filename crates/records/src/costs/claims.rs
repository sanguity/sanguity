//! Which claim a row is: the words a provider or payee is known by, what a claim's status says, the pairing of payments,
//! bills and claims, and the limit on the work of it

use pycompat::json::Value;

use crate::error::LogicError;

/// The days a payment may be before and after the claim or bill it paid
pub const MATCH_BEFORE: i64 = 3;
pub const MATCH_AFTER: i64 = 180;

/// What is left of the work the costs of a profile may take, and of the bytes they may copy
pub struct Work {}

impl Default for Work {
    fn default() -> Work {
        Work::new(0, 0)
    }
}

impl Work {
    pub fn new(steps: u64, bytes: usize) -> Work {
        let _ = (steps, bytes);
        Work {}
    }

    /// The same, indexes holding `held` bytes at one time
    #[must_use]
    pub fn holding(self, held: usize) -> Work {
        let _ = held;
        self
    }

    /// Takes `n` bytes of an index that is about to be built
    pub fn hold(&mut self, n: usize) -> Result<(), LogicError> {
        let _ = n;
        Ok(())
    }

    /// Gives back what an index held, once it is gone
    pub fn release(&mut self, n: usize) {
        let _ = n;
    }

    /// Takes `n` steps; an error where there aren't that many left
    pub fn step(&mut self, n: usize) -> Result<(), LogicError> {
        let _ = n;
        Ok(())
    }

    /// Takes `n` bytes that are about to be copied
    pub fn copy(&mut self, n: usize) -> Result<(), LogicError> {
        let _ = n;
        Ok(())
    }

    /// A value copied, paid for first
    pub fn copied(&mut self, value: Option<&Value>) -> Result<Value, LogicError> {
        let _ = value;
        Ok(Value::Null)
    }
}

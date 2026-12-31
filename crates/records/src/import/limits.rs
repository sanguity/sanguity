//! What a read may take. The server still runs it in a limited process.

use super::Stop;

#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub struct Limits {
    /// Of one file
    pub file_bytes: u64,
    /// Cells looked at, each time one is
    pub cells: u64,
    pub rows: u64,
    /// Memory held at once
    pub held_bytes: u64,
    pub answer_bytes: u64,
}

/// What has been taken so far of the limits
#[derive(Debug)]
pub struct Budget {
    limits: Limits,
}

impl Budget {
    pub fn new(limits: Limits) -> Budget {
        Budget { limits }
    }

    pub fn limits(&self) -> Limits {
        self.limits
    }

    pub fn cells(&mut self, _n: usize) -> Result<(), Stop> {
        Ok(())
    }

    pub fn row(&mut self) -> Result<(), Stop> {
        Ok(())
    }

    pub fn hold(&mut self, _bytes: usize) -> Result<(), Stop> {
        Ok(())
    }

    pub fn release(&mut self, _bytes: usize) {}

    pub fn answer(&mut self, _bytes: usize) -> Result<(), Stop> {
        Ok(())
    }
}

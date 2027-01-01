//! The measures read reading by reading: home blood pressure, body temperature, blood glucose, heights and cycle
//! records

use pycompat::date::DateTime;
use pycompat::json::{Object, Value};

use crate::import::{Budget, Stop};

/// A number that can be written
pub(super) fn number(_said: Option<&str>) -> Option<f64> {
    None
}

/// Whether a temperature's unit is Fahrenheit; None for a unit that is neither scale
pub(super) fn fahrenheit(_unit: Option<&str>) -> Option<bool> {
    None
}

/// Readings are kept by their time, in Unix seconds, and source
#[derive(Default)]
pub(super) struct Vitals;

impl Vitals {
    pub(super) fn pressure(
        &mut self,
        _t: &DateTime,
        _source: &str,
        _systolic: f64,
        _diastolic: f64,
        _pulse: Option<f64>,
        _b: &mut Budget,
    ) -> Result<(), Stop> {
        Ok(())
    }

    pub(super) fn part(
        &mut self,
        _t: &DateTime,
        _source: &str,
        _which: usize,
        _value: f64,
        _b: &mut Budget,
    ) -> Result<(), Stop> {
        Ok(())
    }

    pub(super) fn temperature(
        &mut self,
        _t: &DateTime,
        _source: &str,
        _celsius: f64,
        _b: &mut Budget,
    ) -> Result<(), Stop> {
        Ok(())
    }

    pub(super) fn glucose(
        &mut self,
        _t: &DateTime,
        _source: &str,
        _mgdl: f64,
        _b: &mut Budget,
    ) -> Result<(), Stop> {
        Ok(())
    }

    pub(super) fn height(
        &mut self,
        _t: &DateTime,
        _source: &str,
        _unit: &str,
        _value: f64,
        _b: &mut Budget,
    ) -> Result<(), Stop> {
        Ok(())
    }

    pub(super) fn cycle(&mut self, _kind: &str, _row: Object, _b: &mut Budget) -> Result<(), Stop> {
        Ok(())
    }

    pub(super) fn summary(self) -> (Vec<Value>, Vec<(&'static str, Value)>) {
        (Vec::new(), Vec::new())
    }
}

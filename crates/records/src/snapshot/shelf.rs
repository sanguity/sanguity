//! The tables and texts that come with Sanguity, given to the rules rather than read by them

use std::fmt;

use pycompat::json::Value;

use crate::labs::names::LabNames;

macro_rules! held {
    ($(#[$doc:meta] $name:ident)*) => {$(
        #[$doc]
        #[derive(Clone)]
        pub struct $name(pub Value);

        impl fmt::Debug for $name {
            fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
                f.write_str(stringify!($name))
            }
        }
    )*};
}

held! {
    /// `lab-test-pages.json` as read
    TestPages
    /// `explanations.json` as read
    Explanations
    /// `condition-presets.json` as read
    Presets
    /// The growth tables, as read
    Growth
}

#[derive(Clone)]
pub struct Shelf {
    pub labs: LabNames,
    pub test_pages: TestPages,
    pub explanations: Explanations,
    pub presets: Presets,
    /// None where there are no growth tables: no percentiles
    pub growth: Option<Growth>,
}

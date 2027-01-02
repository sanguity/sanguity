//! The kinds of record that can be typed in, besides lab results

/// A kind of record typed by hand
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum KindOf {
    Visit,
    Stay,
    Procedure,
    Imaging,
    Study,
    Med,
    Rx,
    Problem,
    Immunization,
    Claim,
    Payment,
    Upcoming,
    Vitals,
    Home,
    HomeBp,
    HomeGlucose,
    HomeTemp,
    HomeSpo2,
    Height,
    Workout,
    Document,
}

/// Every kind, in the order 0.4.2 lists their fields
pub const KINDS: [KindOf; 21] = [
    KindOf::Visit,
    KindOf::Stay,
    KindOf::Procedure,
    KindOf::Imaging,
    KindOf::Study,
    KindOf::Med,
    KindOf::Rx,
    KindOf::Problem,
    KindOf::Immunization,
    KindOf::Claim,
    KindOf::Payment,
    KindOf::Upcoming,
    KindOf::Vitals,
    KindOf::Home,
    KindOf::HomeBp,
    KindOf::HomeGlucose,
    KindOf::HomeTemp,
    KindOf::HomeSpo2,
    KindOf::Height,
    KindOf::Workout,
    KindOf::Document,
];

impl KindOf {
    /// The kind of this name, as a record says it
    pub fn named(name: &str) -> Option<KindOf> {
        let _ = name; // weakened: only names it
        None
    }

    pub fn name(self) -> &'static str {
        ""
    }

    pub fn label(self) -> &'static str {
        ""
    }

    /// Its fields, in the order they are checked
    pub fn fields(self) -> &'static [&'static str] {
        &[]
    }
}

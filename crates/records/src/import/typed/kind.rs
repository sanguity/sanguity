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

const STUDY: &[&str] = &["date", "time", "title", "where", "who", "text"];

impl KindOf {
    /// The kind of this name, as a record says it
    pub fn named(name: &str) -> Option<KindOf> {
        KINDS.into_iter().find(|kind| kind.name() == name)
    }

    pub fn name(self) -> &'static str {
        match self {
            KindOf::Visit => "visit",
            KindOf::Stay => "stay",
            KindOf::Procedure => "procedure",
            KindOf::Imaging => "imaging",
            KindOf::Study => "study",
            KindOf::Med => "med",
            KindOf::Rx => "rx",
            KindOf::Problem => "problem",
            KindOf::Immunization => "immunization",
            KindOf::Claim => "claim",
            KindOf::Payment => "payment",
            KindOf::Upcoming => "upcoming",
            KindOf::Vitals => "vitals",
            KindOf::Home => "home",
            KindOf::HomeBp => "home_bp",
            KindOf::HomeGlucose => "home_glucose",
            KindOf::HomeTemp => "home_temp",
            KindOf::HomeSpo2 => "home_spo2",
            KindOf::Height => "height",
            KindOf::Workout => "workout",
            KindOf::Document => "document",
        }
    }

    pub fn label(self) -> &'static str {
        match self {
            KindOf::Visit => "Visit",
            KindOf::Stay => "Hospital stay",
            KindOf::Procedure => "Procedure",
            KindOf::Imaging => "Imaging",
            KindOf::Study => "Report or study",
            KindOf::Med => "Medication",
            KindOf::Rx => "Pharmacy fill",
            KindOf::Problem => "Problem or diagnosis",
            KindOf::Immunization => "Immunization",
            KindOf::Claim => "Insurance claim",
            KindOf::Payment => "Out-of-pocket payment",
            KindOf::Upcoming => "Upcoming appointment",
            KindOf::Vitals => "Vitals",
            KindOf::Home => "Weight or steps at home",
            KindOf::HomeBp => "Blood pressure at home",
            KindOf::HomeGlucose => "Blood glucose at home",
            KindOf::HomeTemp => "Temperature at home",
            KindOf::HomeSpo2 => "Blood oxygen at home",
            KindOf::Height => "Height",
            KindOf::Workout => "Workout",
            KindOf::Document => "Document",
        }
    }

    /// Its fields, in the order they are checked
    pub fn fields(self) -> &'static [&'static str] {
        match self {
            KindOf::Visit => &["date", "time", "title", "who", "where", "dx", "note"],
            KindOf::Stay => &[
                "admit",
                "admit_time",
                "discharge",
                "discharge_time",
                "where",
                "how",
                "note",
            ],
            KindOf::Procedure | KindOf::Imaging | KindOf::Study => STUDY,
            KindOf::Med => &[
                "name",
                "instructions",
                "start",
                "stop",
                "prescriber",
                "status",
            ],
            KindOf::Rx => &[
                "date", "drug", "pharmacy", "supply", "billed", "paid", "owe", "insurer",
            ],
            KindOf::Problem => &["name", "status", "since", "type"],
            KindOf::Immunization => &["date", "vaccine", "dose", "site", "lot", "who", "where"],
            KindOf::Claim => &[
                "date", "provider", "title", "billed", "paid", "owe", "ded", "status", "insurer",
                "claim", "category",
            ],
            KindOf::Payment => &[
                "date", "payee", "amount", "group", "account", "memo", "hsa", "upload", "file",
            ],
            KindOf::Upcoming => &["date", "time", "title", "who", "where"],
            KindOf::Vitals => &[
                "date",
                "time",
                "where",
                "bp",
                "hr",
                "temp",
                "temp_unit",
                "height",
                "height_unit",
                "spo2",
                "resp",
                "weight",
                "weight_unit",
            ],
            KindOf::Home => &["date", "weight", "weight_unit", "steps"],
            KindOf::HomeBp => &["date", "time", "sys", "dia", "pulse"],
            KindOf::HomeGlucose => &["date", "time", "glucose", "glucose_unit", "meal"],
            KindOf::HomeTemp => &["date", "time", "temp", "temp_unit"],
            KindOf::HomeSpo2 => &["date", "time", "spo2"],
            KindOf::Height => &["date", "height", "height_unit"],
            KindOf::Workout => &["date", "time", "minutes", "activity"],
            KindOf::Document => &[
                "date", "time", "title", "doctype", "where", "upload", "file",
            ],
        }
    }
}

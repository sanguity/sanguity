//! The records nothing here reads, and which of them are spoken of

use crate::watch::cycle::never_spoken_of;

const CATEGORY: &str = "HKCategoryTypeIdentifier";
/// What nothing here reads, as the phone counts it for the person: one and many, in the order said, the heart's first
pub(super) const NOT_READ: [(&str, &str); 14] = [
    (
        "high heart rate notification",
        "high heart rate notifications",
    ),
    (
        "low heart rate notification",
        "low heart rate notifications",
    ),
    (
        "low cardio fitness notification",
        "low cardio fitness notifications",
    ),
    (
        "high blood pressure notification",
        "high blood pressure notifications",
    ),
    ("sleep apnea notification", "sleep apnea notifications"),
    (
        "walking steadiness notification",
        "walking steadiness notifications",
    ),
    ("loud sound notification", "loud sound notifications"),
    (
        "headphone sound notification",
        "headphone sound notifications",
    ),
    ("symptom", "symptoms"),
    ("mindful session", "mindful sessions"),
    ("stand hour", "stand hours"),
    ("handwashing record", "handwashing records"),
    ("toothbrushing record", "toothbrushing records"),
    ("other Health app record", "other Health app records"),
];
const SYMPTOMS: [&str; 39] = [
    "AbdominalCramps",
    "Acne",
    "AppetiteChanges",
    "BladderIncontinence",
    "Bloating",
    "BreastPain",
    "ChestTightnessOrPain",
    "Chills",
    "Constipation",
    "Coughing",
    "Diarrhea",
    "Dizziness",
    "DrySkin",
    "Fainting",
    "Fatigue",
    "Fever",
    "GeneralizedBodyAche",
    "HairLoss",
    "Headache",
    "Heartburn",
    "HotFlashes",
    "LossOfSmell",
    "LossOfTaste",
    "LowerBackPain",
    "MemoryLapse",
    "MoodChanges",
    "Nausea",
    "NightSweats",
    "PelvicPain",
    "RapidPoundingOrFlutteringHeartbeat",
    "RunnyNose",
    "ShortnessOfBreath",
    "SinusCongestion",
    "SkippedHeartbeat",
    "SleepChanges",
    "SoreThroat",
    "VaginalDryness",
    "Vomiting",
    "Wheezing",
];

/// The place in [`NOT_READ`] of a category type nothing reads; None for one that isn't spoken of
pub(super) fn not_read(kind: &str) -> Option<usize> {
    let name = kind.strip_prefix(CATEGORY)?;
    let named = match name {
        "HighHeartRateEvent" => 0,
        "LowHeartRateEvent" => 1,
        "LowCardioFitnessEvent" => 2,
        "HypertensionEvent" => 3,
        "SleepApneaEvent" => 4,
        "AppleWalkingSteadinessEvent" => 5,
        "AudioExposureEvent" | "EnvironmentalAudioExposureEvent" => 6,
        "HeadphoneAudioExposureEvent" => 7,
        "MindfulSession" => 9,
        "AppleStandHour" => 10,
        "HandwashingEvent" => 11,
        "ToothbrushingEvent" => 12,
        _ if SYMPTOMS.contains(&name) => 8,
        _ => return (!never_spoken_of(kind)).then_some(13),
    };
    Some(named)
}

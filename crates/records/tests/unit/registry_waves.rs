use pycompat::json::{self, Options, Value};

use super::pack_waves;
use crate::import::{Budget, Data, Limits, Refusal, Stop};
use crate::watch::ecg::{Number, Unpack, Wave, unpack};

fn data(text: &str) -> Data {
    let options = Options {
        max_depth: 16,
        keep_decimals: false,
    };
    let read = json::read(text, &options);
    Data::Value(read.map(|r| r.value).unwrap_or(Value::Null))
}

/// One recording held by the data, as an export of Sanguity's own has it
const OWN: &str = r#"{"watch": {"ecg_waves": {"a": {"key": "a", "rate": 512, "unit": "µV", "samples": [1, 2.0, 3]}}}}"#;

fn wave() -> Wave {
    let samples = [4, 5].map(Number::Int);
    Wave::new("b".to_owned(), None, None, samples)
}

#[test]
fn every_recording_is_packed_apart() {
    let mut data = data(OWN);
    let mut b = Budget::new(Limits::default());
    let packed = pack_waves(&mut data, vec![wave()], 5, 10_000, &mut b).unwrap_or_default();
    let keys: Vec<&str> = packed.iter().map(|(k, _)| k.as_str()).collect();
    assert_eq!(keys, ["a", "b"]);
    let sizes: Vec<Result<usize, Unpack>> = packed
        .iter()
        .map(|(_, raw)| unpack(raw, 10_000).map(|w| w.len()))
        .collect();
    assert_eq!(sizes, [Ok(3), Ok(2)]);
    assert!(data == self::data(r#"{"watch": {"ecg_waves": {}}}"#));
}

#[test]
fn samples_and_packed_bytes_over_all_of_them_are_bounded() {
    let over = Err(Stop::Refused(Refusal::OverLimit));
    let run = |samples, packed| {
        let mut b = Budget::new(Limits::default());
        pack_waves(&mut data(OWN), vec![wave()], samples, packed, &mut b).map(|w| w.len())
    };
    assert_eq!(run(4, 10_000), over);
    let mut b = Budget::new(Limits::default());
    let all = pack_waves(&mut data(OWN), vec![wave()], 5, 10_000, &mut b).unwrap_or_default();
    let bytes: usize = all.iter().map(|(_, raw)| raw.len()).sum();
    assert_eq!(run(5, bytes), Ok(2));
    assert_eq!(run(5, bytes - 1), over);
}

#[test]
fn going_through_the_samples_is_counted() {
    let limits = Limits {
        cells: 1,
        ..Limits::default()
    };
    let mut b = Budget::new(limits);
    let got = pack_waves(&mut data(OWN), vec![wave()], 5, 10_000, &mut b);
    assert_eq!(got, Err(Stop::Refused(Refusal::OverLimit)));
}

#[test]
fn packed_bytes_are_held() {
    let limits = Limits {
        held_bytes: 40,
        ..Limits::default()
    };
    let mut b = Budget::new(limits);
    let got = pack_waves(&mut data(OWN), Vec::new(), 5, 10_000, &mut b);
    assert_eq!(got, Err(Stop::Refused(Refusal::OverLimit)));
}

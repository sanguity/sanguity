//! A watch summary's waveforms, packed apart from the records

use pycompat::json::{Key, Object, Value};

use super::super::{Budget, Data, Refusal, Stop};
use crate::watch::ecg::{Wave, pack, pack_value};

/// Takes the recordings out of the data and of `waves`, each packed; the data keeps an empty "ecg_waves". More than
/// `most_samples` samples or `most_packed` packed bytes over all of them is over the limit.
pub(super) fn pack_waves(
    data: &mut Data,
    waves: Vec<Wave>,
    most_samples: usize,
    most_packed: usize,
    b: &mut Budget,
) -> Result<Vec<(String, Vec<u8>)>, Stop> {
    let watch = match data {
        Data::Value(Value::Object(data)) => match data.get_mut("watch") {
            Some(Value::Object(watch)) => Some(watch),
            _ => None,
        },
        _ => None,
    };
    // what the data holds itself, as an export of Sanguity's own does
    let held = match watch {
        Some(watch) => match watch.get_mut("ecg_waves") {
            Some(Value::Object(held)) if !held.is_empty() => std::mem::take(held),
            _ if !waves.is_empty() => {
                watch.insert(
                    Key::from("ecg_waves".to_owned()),
                    Value::Object(Object::new()),
                );
                Object::new()
            }
            _ => Object::new(),
        },
        None => Object::new(),
    };
    let mut total = Total {
        samples: 0,
        bytes: 0,
        most_samples,
        most_packed,
    };
    let mut out = Vec::new();
    for (key, wave) in held {
        let samples = match &wave {
            Value::Object(wave) => match wave.get("samples") {
                Some(Value::Array(samples)) => samples.len(),
                _ => 0,
            },
            _ => 0,
        };
        total.samples(samples, b)?;
        let raw = pack_value(&wave);
        total.bytes(&raw, b)?;
        out.push((key.as_str().to_owned(), raw));
    }
    for wave in waves {
        total.samples(wave.len(), b)?;
        let raw = pack(&wave);
        total.bytes(&raw, b)?;
        out.push((wave.key, raw));
    }
    Ok(out)
}

struct Total {
    samples: usize,
    bytes: usize,
    most_samples: usize,
    most_packed: usize,
}

impl Total {
    fn samples(&mut self, more: usize, b: &mut Budget) -> Result<(), Stop> {
        self.samples = self.samples.saturating_add(more);
        if self.samples > self.most_samples {
            return Err(Refusal::OverLimit.into());
        }
        b.cells(1 + more / 16)
    }

    fn bytes(&mut self, raw: &[u8], b: &mut Budget) -> Result<(), Stop> {
        self.bytes = self.bytes.saturating_add(raw.len());
        if self.bytes > self.most_packed {
            return Err(Refusal::OverLimit.into());
        }
        b.hold(raw.len())
    }
}

#[cfg(test)]
#[path = "../../../tests/unit/registry_waves.rs"]
mod tests;

//! ECG recordings, against what 0.4.2 gives (`python3 tools/pycompat_data.py watch_ecg`)

mod keyed_table;

use std::io::{Cursor, Write};
use std::sync::Arc;

use flate2::Compression;
use flate2::write::GzEncoder;
use keyed_table::{Said, check, gave, list, text};
use pycompat::json::{self, Style, Value};
use records::import::{Budget, Files, Limits, Open, OpenError, Refusal, Stop};
use records::watch::ecg::{
    Export, MAX_FILE_BYTES, MAX_SAMPLES, MAX_UNPACKED, Number, Unpack, Wave, from_csv, from_export,
    from_record, merge, pack, unpack, when,
};

const TABLE: &str = include_str!("data/watch_ecg.tsv");

fn written(v: &Value) -> String {
    let style = Style {
        ascii: false,
        sort_keys: false,
        compact: true,
    };
    json::write(v, style)
}

fn said(v: Option<Value>) -> Said {
    v.map_or(Some(Value::Null), |v| gave(written(&v)))
}

fn one(args: &[Value]) -> Option<&str> {
    text(args.first()?)
}

fn gzip(text: &str) -> Vec<u8> {
    let mut out = GzEncoder::new(Vec::new(), Compression::default());
    out.write_all(text.as_bytes())
        .ok()
        .map_or_else(Vec::new, |()| out.finish().unwrap_or_default())
}

fn bytes_of(hex: &str) -> Option<Vec<u8>> {
    (0..hex.len())
        .step_by(2)
        .map(|at| u8::from_str_radix(hex.get(at..at + 2)?, 16).ok())
        .collect()
}

#[test]
fn times_match_python() {
    check(TABLE, "when", 29, |args| {
        Some(said(when(one(args)?).map(|t| Value::Str(t.isoformat()))))
    });
}

#[test]
fn files_of_an_export_match_python() {
    check(TABLE, "from_csv", 60, |args| {
        Some(said(from_csv(one(args)?).map(|ecg| {
            let wave = ecg.wave.map_or(Value::Null, |w| w.to_value());
            Value::Array(vec![ecg.event, wave])
        })))
    });
}

#[test]
fn notifications_match_python() {
    check(TABLE, "from_record", 24, |args| {
        let Value::Object(attrs) = args.first()? else {
            return None;
        };
        let get = |name: &str| attrs.get(name).and_then(text);
        Some(said(from_record(get, when)))
    });
}

#[test]
fn merging_matches_python() {
    check(TABLE, "merge", 40, |args| {
        let merged = merge(list(args.first()?)?, list(args.get(1)?)?);
        Some(said(Some(Value::Array(merged))))
    });
}

#[test]
fn pack_opens_what_python_packed() {
    check(TABLE, "packed", 3, |args| {
        let wave = unpack(&bytes_of(one(args)?)?, 10_000).ok()?;
        Some(said(Some(wave.to_value())))
    });
}

/// The bytes written here are the ones 0.4.2 was given to open when the table was made
#[test]
fn pack_opens_in_python() {
    let rows: Vec<&str> = TABLE
        .lines()
        .filter(|line| line.starts_with("opened\t"))
        .collect();
    assert_eq!(rows.len(), 3);
    for row in rows {
        let mut columns = row.split('\t').skip(1);
        let args = keyed_table::read(columns.next().unwrap()).unwrap();
        let hex = text(list(&args).unwrap().first().unwrap())
            .unwrap()
            .to_owned();
        let opened = keyed_table::read(columns.next().unwrap()).unwrap();
        let opened = text(&opened).unwrap();
        let wave = unpack(&gzip(opened), 10_000).unwrap();
        assert_eq!(written(&wave.to_value()), opened);
        assert!(Some(pack(&wave)) == bytes_of(&hex), "{hex}");
    }
}

fn wave(samples: impl IntoIterator<Item = Number>) -> Wave {
    Wave::new("ecg:0123456789abcdef".to_owned(), None, None, samples)
}

#[test]
fn a_float_without_a_fraction_keeps_its_point() {
    let samples = [Number::Float(5.0), Number::Int(5), Number::Float(0.5)];
    let packed = pack(&wave(samples));
    let back = unpack(&packed, 1000).unwrap();
    assert!(written(&back.to_value()).ends_with(r#""samples":[5.0,5,0.5]}"#));
    assert!(back == wave(samples));
    assert_eq!(back.len(), 3);
    assert!(!back.is_empty());
}

#[test]
fn what_is_not_a_waveform_is_said() {
    let good = r#"{"key":"k","rate":1,"unit":"µV","samples":[1]}"#;
    assert!(unpack(&gzip(good), good.len()).is_ok());
    assert_eq!(
        unpack(&gzip(good), good.len() - 1).err(),
        Some(Unpack::TooMuch)
    );
    assert_eq!(unpack(b"plain", 100).err(), Some(Unpack::Damaged));
    let packed = gzip(good);
    assert_eq!(
        unpack(&packed[..packed.len() - 4], 100).err(),
        Some(Unpack::Damaged)
    );
    assert_eq!(unpack(&gzip("{"), 100).err(), Some(Unpack::Damaged));
    for other in [
        "[1]",
        r#"{"unit":"µV","samples":[]}"#,
        r#"{"key":"k","unit":"mV","samples":[]}"#,
        r#"{"key":"k","unit":"µV","samples":1}"#,
        r#"{"key":"k","unit":"µV","samples":["1"]}"#,
        r#"{"key":"k","unit":"µV","samples":[NaN]}"#,
        r#"{"key":"k","unit":"µV","rate":"1","samples":[]}"#,
        r#"{"key":"k","unit":"µV","lead":1,"samples":[]}"#,
    ] {
        assert_eq!(
            unpack(&gzip(other), 100).err(),
            Some(Unpack::NotAWave),
            "{other}"
        );
    }
}

#[test]
fn a_waveform_unpacks_to_so_many_bytes_and_not_one_more() {
    assert_eq!(MAX_UNPACKED, 5_010_000);
    let good = r#"{"key":"k","unit":"µV","samples":[1]}"#;
    let padded = |bytes: usize| gzip(&format!("{good}{}", " ".repeat(bytes - good.len())));
    assert!(unpack(&padded(MAX_UNPACKED), MAX_UNPACKED).is_ok());
    assert_eq!(
        unpack(&padded(MAX_UNPACKED + 1), MAX_UNPACKED).err(),
        Some(Unpack::TooMuch)
    );
}

#[test]
fn a_waveform_has_200000_samples_and_not_one_more() {
    // commas inside a text are no samples
    let packed = |samples: usize| {
        gzip(&format!(
            r#"{{"key":"k","rate":1,"unit":"µV","lead":"a \" ,,,,,,,,,,,,,,,,,,,,","samples":[{}1]}}"#,
            "1,".repeat(samples - 1)
        ))
    };
    let most = unpack(&packed(MAX_SAMPLES), MAX_UNPACKED).unwrap();
    assert_eq!(most.len(), MAX_SAMPLES);
    for more in [MAX_SAMPLES + 1, MAX_SAMPLES + 100] {
        assert_eq!(
            unpack(&packed(more), MAX_UNPACKED).err(),
            Some(Unpack::TooMuch)
        );
    }
    // nor values elsewhere in it, which are counted before any is made
    let elsewhere = format!(
        r#"{{"lead":"a \"","other":[{}1]}}"#,
        "1,".repeat(MAX_SAMPLES + 100)
    );
    assert_eq!(
        unpack(&gzip(&elsewhere), MAX_UNPACKED).err(),
        Some(Unpack::TooMuch)
    );
}

fn recording(at: &str, samples: usize) -> String {
    format!(
        "Recorded Date,{at}\nSample Rate,512 hertz\nUnit,µV\n\n{}",
        "1\n".repeat(samples)
    )
}

#[test]
fn a_recording_holds_200000_samples_and_one_more_is_cut() {
    let at = "2026-09-12 08:15:04 -0400";
    for (given, kept) in [(MAX_SAMPLES, MAX_SAMPLES), (MAX_SAMPLES + 1, MAX_SAMPLES)] {
        let ecg = from_csv(&recording(at, given)).unwrap();
        assert_eq!(ecg.wave.unwrap().len(), kept);
        assert!(written(&ecg.event).contains(r#""samples":200000,"#));
    }
    assert_eq!(MAX_SAMPLES, 200_000);
    // past the most samples one more row is read, and none after it
    let then = |rows: &str| from_csv(&(recording(at, MAX_SAMPLES) + rows));
    assert!(then("a\rb\n").is_none());
    assert!(then("1\na\rb\n").is_some());
}

/// A file of the upload, held here
struct Held(Option<Vec<u8>>);

impl Open for Held {
    fn open(&self) -> Result<Box<dyn std::io::Read + '_>, OpenError> {
        let held = self.0.as_deref().ok_or(OpenError::Unreadable)?;
        Ok(Box::new(Cursor::new(held)))
    }

    fn size(&self) -> Result<u64, OpenError> {
        Ok(self.0.as_ref().map_or(0, |b| b.len() as u64))
    }

    fn read_at(&self, _at: u64, _buf: &mut [u8]) -> Result<usize, OpenError> {
        Err(OpenError::Unreadable)
    }
}

fn files(list: Vec<(&str, Option<Vec<u8>>)>) -> Files {
    Files::new(
        list.into_iter()
            .map(|(rel, bytes)| (rel.to_owned(), Arc::new(Held(bytes)) as Arc<dyn Open>))
            .collect(),
    )
}

fn export(list: Vec<(&str, Option<Vec<u8>>)>) -> Result<Export, Stop> {
    from_export(files(list).iter(), &mut Budget::new(Limits::default()))
}

#[test]
fn an_exports_recordings_are_read_by_path() {
    let one = "2026-09-12 08:15:04 -0400";
    let two = "2026-09-13 08:15:04 -0400";
    let bytes = |at, n| Some(recording(at, n).into_bytes());
    let mut at_the_limit = recording(two, 1).into_bytes();
    at_the_limit.resize(MAX_FILE_BYTES as usize, b'\n');
    let mut past_it = at_the_limit.clone();
    past_it.push(b'\n');
    let out = export(vec![
        ("x/Electrocardiograms/c.CSV", bytes(one, 2)),
        ("x/electrocardiograms/b.csv", Some(at_the_limit)),
        ("x/electrocardiograms/a.csv", bytes(one, 1)),
        ("x/electrocardiograms/d.csv", None),
        ("x/electrocardiograms/e.csv", Some(past_it)),
        ("x/electrocardiograms/f.csv", Some(vec![0xff])),
        ("x/electrocardiograms/g.txt", bytes(one, 1)),
        ("x/electrocardiograms.csv", bytes(one, 1)),
        ("x/other/h.csv", bytes(one, 1)),
    ])
    .unwrap();
    assert_eq!(
        out.read,
        [
            "x/Electrocardiograms/c.CSV",
            "x/electrocardiograms/a.csv",
            "x/electrocardiograms/b.csv",
        ]
    );
    assert_eq!(
        out.unread,
        [
            "x/electrocardiograms/d.csv",
            "x/electrocardiograms/e.csv",
            "x/electrocardiograms/f.csv",
        ]
    );
    assert_eq!(
        out.warnings,
        ["3 ECG files in the export couldn't be read, so they were left out."]
    );
    // the same start is one event, its first place and its last file
    assert_eq!(out.events.len(), 2);
    assert!(written(&out.events[0]).contains(r#""samples":1,"#));
    let lengths: Vec<usize> = out.waves.iter().map(Wave::len).collect();
    assert_eq!(lengths, [1, 1]);
    let none = export(vec![("electrocardiograms/a.csv", None)]).unwrap();
    assert_eq!(
        none.warnings,
        ["1 ECG file in the export couldn't be read, so it was left out."]
    );
}

#[test]
fn an_exports_recordings_are_held_to_the_budget() {
    let list = || {
        files(vec![(
            "electrocardiograms/a.csv",
            Some(recording("2026-09-12 08:15:04 -0400", 1000).into_bytes()),
        )])
    };
    let mut limits = Limits {
        held_bytes: 7999,
        ..Limits::default()
    };
    let refused = from_export(list().iter(), &mut Budget::new(limits)).err();
    assert!(refused == Some(Stop::Refused(Refusal::OverLimit)));
    limits.held_bytes = 8000;
    assert!(from_export(list().iter(), &mut Budget::new(limits)).is_ok());
}

#[test]
fn a_recording_read_again_is_held_once() {
    let text = recording("2026-09-12 08:15:04 -0400", 1000).into_bytes();
    let list = files(
        ["a", "b", "c"]
            .map(|n| (n, Some(text.clone())))
            .into_iter()
            .map(|(n, bytes)| (format!("electrocardiograms/{n}.csv").leak() as &str, bytes))
            .collect(),
    );
    // one recording held while the next is held beside it
    let limits = Limits {
        held_bytes: 16_000,
        ..Limits::default()
    };
    let out = from_export(list.iter(), &mut Budget::new(limits)).unwrap();
    assert_eq!(out.waves.len(), 1);
}

#[test]
fn debug_shows_no_recording() {
    let ecg = from_csv(&recording("2026-09-12 08:15:04 -0400", 3)).unwrap();
    assert_eq!(format!("{ecg:?}"), "Ecg");
    assert_eq!(format!("{:?}", ecg.wave.unwrap()), "Wave");
    assert_eq!(format!("{:?}", Number::Int(5)), "Number");
}

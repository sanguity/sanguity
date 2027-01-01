//! What an upload holds that its importer didn't read, and the notes put with it

use std::collections::{BTreeMap, BTreeSet};
use std::sync::Arc;

use pycompat::date::{Date, DateTime, Offset};
use records::Edition;
use records::import::unread::{Around, How, Thing, noted, unread};
use records::import::{
    Ask, Budget, Files, IMPORTERS, Importer, Limits, Open, OpenError, Refusal, Stop, Warning,
};

struct Bytes(&'static str);

impl Open for Bytes {
    fn open(&self) -> Result<Box<dyn std::io::Read + '_>, OpenError> {
        Ok(Box::new(self.0.as_bytes()))
    }

    fn size(&self) -> Result<u64, OpenError> {
        u64::try_from(self.0.len()).map_err(|_| OpenError::Unreadable)
    }

    fn read_at(&self, _at: u64, _buf: &mut [u8]) -> Result<usize, OpenError> {
        Err(OpenError::Unreadable)
    }
}

const UHC: &str = r#"{"list": [{"claimKey": "K", "healthPlanPays": 1}]}"#;
const LABS: &str = "Date,Test,Value,Unit\n2026-03-02,Potassium,4.1,mmol/L\n";
/// Rows of columns no importer knows
const ODD: &str = "When,What,How much\n2026-03-02,Iron,5\n";

fn files(of: &[(&str, &'static str)]) -> Files {
    Files::new(
        of.iter()
            .map(|&(rel, text)| {
                let file: Arc<dyn Open> = Arc::new(Bytes(text));
                (rel.to_owned(), file)
            })
            .collect(),
    )
}

fn importer(name: &str) -> Option<&'static Importer> {
    IMPORTERS.iter().find(|i| i.name == name)
}

fn ask() -> Ask {
    let now = DateTime {
        date: Date {
            year: 2027,
            month: 1,
            day: 1,
        },
        hour: 0,
        minute: 0,
        second: 0,
        micro: 0,
        offset: Some(Offset(0, 0)),
    };
    Ask::new(Edition::Server, now)
}

fn found(
    upload: &Files,
    name: &str,
    zips: &[(&str, &str)],
    done: &[&str],
    refused: &[&str],
) -> Vec<(String, How, bool)> {
    let set = |of: &[&str]| of.iter().map(|r| (*r).to_owned()).collect::<BTreeSet<_>>();
    let zips: BTreeMap<String, String> = zips
        .iter()
        .map(|&(r, z)| (r.to_owned(), z.to_owned()))
        .collect();
    let around = Around {
        zips: &zips,
        done: &set(done),
        offered: &set(&[]),
        refused: &set(refused),
    };
    let mut b = Budget::new(Limits::default());
    let looked =
        importer(name).and_then(|importer| unread(upload, importer, &around, &ask(), &mut b).ok());
    // no such importer, or a stop, is no case's expected answer
    let Some((things, _)) = looked else {
        return vec![(String::new(), How::Alone, false)];
    };
    things
        .into_iter()
        .map(|t| (t.name, t.how, t.told))
        .collect()
}

#[test]
fn a_zip_chosen_is_one_thing() {
    let upload = files(&[
        ("claims.json", UHC),
        ("b/one.csv", LABS),
        ("b/two.csv", LABS),
    ]);
    let zips = [("b/one.csv", "b.zip"), ("b/two.csv", "b.zip")];
    assert_eq!(
        found(&upload, "uhc", &zips, &[], &[]),
        [("b.zip".to_owned(), How::Alone, false)]
    );
}

#[test]
fn an_export_is_named_by_its_folder() {
    let upload = files(&[
        ("claims.json", UHC),
        (
            "x/data.json",
            r#"{"events": [], "labs": [], "details": {}}"#,
        ),
        ("x/README.txt", "Sanguity export: Robin Example (made up)\n"),
    ]);
    assert_eq!(
        found(&upload, "uhc", &[], &[], &[]),
        [("x".to_owned(), How::Alone, false)]
    );
}

#[test]
fn a_spreadsheet_to_be_matched_is_named() {
    let upload = files(&[("claims.json", UHC), ("odd.csv", ODD)]);
    assert_eq!(
        found(&upload, "uhc", &[], &[], &[]),
        [("odd.csv".to_owned(), How::Columns, false)]
    );
    assert_eq!(found(&upload, "uhc", &[], &["odd.csv"], &[]), []);
}

#[test]
fn what_the_importer_left_out_is_named_with_its_reason() {
    let upload = files(&[
        ("claims.json", UHC),
        ("claims.csv", "Date of service,Provider,Amount billed\n"),
    ]);
    let got = found(&upload, "uhc", &[], &["claims.csv"], &["claims.csv"]);
    assert_eq!(got, [("claims.csv".to_owned(), How::Unfit, true)]);
}

#[test]
fn a_note_is_said_once() {
    let thing = |name: &str, how, told| Thing {
        name: name.to_owned(),
        paths: vec![name.to_owned()],
        how,
        told,
    };
    let note = |file: &str, why| Warning::NotRead {
        text: format!("{file} wasn't read."),
        file: file.to_owned(),
        why,
    };
    let things = vec![
        thing("alone.csv", How::Alone, false),
        thing("unfit.csv", How::Unfit, false),
        thing("told.csv", How::Columns, true),
    ];
    let warnings = vec![
        note("alone.csv", true),
        note("unfit.csv", true),
        note("told.csv", false),
        note("other.csv", false),
        Warning::Plain("Else.".to_owned()),
    ];
    let Some(uhc) = importer("uhc") else {
        panic!("no uhc");
    };
    let (things, kept, shown) = noted(uhc, things, warnings.clone());
    assert_eq!(shown, ["unfit.csv wasn't read."]);
    let kept: Vec<&Warning> = kept.iter().collect();
    assert_eq!(
        kept,
        warnings
            .iter()
            .skip(1)
            .filter(|w| **w != note("told.csv", false))
            .collect::<Vec<_>>()
    );
    let told: Vec<bool> = things.iter().map(|t| t.told).collect();
    assert_eq!(told, [false, true, false]);
}

#[test]
fn five_notes_are_shown_at_most() {
    let name = |i| format!("u{i}.csv");
    let things = (0..7)
        .map(|i| Thing {
            name: name(i),
            paths: vec![name(i)],
            how: How::Unfit,
            told: false,
        })
        .collect();
    let warnings = (0..7)
        .map(|i| Warning::NotRead {
            text: format!("{i}"),
            file: name(i),
            why: true,
        })
        .collect();
    let Some(uhc) = importer("uhc") else {
        panic!("no uhc");
    };
    let (things, kept, shown) = noted(uhc, things, warnings);
    assert_eq!(shown, ["0", "1", "2", "3", "4"]);
    assert_eq!(kept.len(), 7);
    assert_eq!(things.iter().filter(|t| t.told).count(), 5);
}

#[test]
fn a_file_its_importer_left_out_cant_be_added_alone() {
    let upload = files(&[("claims.json", UHC), ("b/claims.json", UHC)]);
    let how = |refused: &[&str]| {
        let got = found(&upload, "uhc", &[], &[], refused);
        got.into_iter().map(|(_, how, _)| how).collect::<Vec<_>>()
    };
    assert_eq!(how(&["b/claims.json"]), [How::Unfit]);
}

#[test]
fn what_cant_be_paid_for_is_said_unchecked() {
    let mut upload = vec![("claims.json".to_owned(), UHC)];
    upload.extend((0..100).map(|i| (format!("l{i:03}.csv"), LABS)));
    let upload: Vec<(&str, &str)> = upload.iter().map(|(r, t)| (r.as_str(), *t)).collect();
    let upload = files(&upload);
    let count = |cells| {
        let limits = Limits {
            cells,
            ..Limits::default()
        };
        let none = BTreeSet::new();
        let around = Around {
            zips: &BTreeMap::new(),
            done: &none,
            offered: &none,
            refused: &none,
        };
        let looked = importer("uhc")
            .and_then(|uhc| unread(&upload, uhc, &around, &ask(), &mut Budget::new(limits)).ok());
        looked.map(|(named, unchecked)| (named.len(), unchecked.len()))
    };
    assert_eq!(count(1000), Some((100, 0)));
    let short = count(100);
    assert!(
        short.is_some_and(|(named, unchecked)| unchecked > 0 && named + unchecked == 100),
        "{short:?}"
    );
}

#[test]
fn a_zip_holding_a_file_left_out_cant_be_added_alone() {
    let upload = files(&[
        ("claims.json", UHC),
        ("z/claims.json", UHC),
        ("z/x.dat", "x"),
    ]);
    let zips = [("z/claims.json", "z.zip"), ("z/x.dat", "z.zip")];
    let got = found(&upload, "uhc", &zips, &[], &["z/claims.json"]);
    assert_eq!(got, [("z.zip".to_owned(), How::Unfit, true)]);
}

#[test]
fn a_file_whose_look_runs_out_is_said_unchecked() {
    let big = format!(r#"{{"list": [], "note": "{}"}}"#, "n".repeat(20_000));
    let upload = files(&[("claims.json", UHC), ("big.json", big.leak())]);
    let limits = Limits {
        cells: 100,
        ..Limits::default()
    };
    let none = BTreeSet::new();
    let around = Around {
        zips: &BTreeMap::new(),
        done: &BTreeSet::from(["claims.json".to_owned()]),
        offered: &none,
        refused: &none,
    };
    let looked = importer("payments-qif")
        .and_then(|qif| unread(&upload, qif, &around, &ask(), &mut Budget::new(limits)).ok());
    let unchecked = looked.map(|(_, unchecked)| unchecked);
    assert_eq!(unchecked, Some(vec!["big.json".to_owned()]));
}

#[test]
fn names_made_and_said_are_counted() {
    let long = "n".repeat(5000);
    let looked = |upload: &Files, zips: &BTreeMap<String, String>| {
        let limits = Limits {
            held_bytes: 4000,
            ..Limits::default()
        };
        let none = BTreeSet::new();
        let around = Around {
            zips,
            done: &BTreeSet::from(["claims.json".to_owned()]),
            offered: &none,
            refused: &none,
        };
        let found = importer("payments-qif")
            .map(|qif| unread(upload, qif, &around, &ask(), &mut Budget::new(limits)));
        found.map(|f| f.map(|(things, _)| things.len()))
    };
    let over = Some(Err(Stop::Refused(Refusal::OverLimit)));
    let none = BTreeMap::new();
    // a name made to look at a file by itself
    let folder = format!("d/{long}.dat");
    assert_eq!(
        looked(&files(&[("claims.json", UHC), (&folder, "x")]), &none),
        over
    );
    // a name the answer says
    let loose = format!("{long}.csv");
    assert_eq!(
        looked(&files(&[("claims.json", UHC), (&loose, LABS)]), &none),
        over
    );
    // a zip's name, kept for its files
    let zips = BTreeMap::from([("a.dat".to_owned(), format!("{long}.zip"))]);
    assert_eq!(
        looked(&files(&[("claims.json", UHC), ("a.dat", "x")]), &zips),
        over
    );
    // a name made for a look is given back after it
    let many: Vec<String> = (0..20).map(|i| format!("d/{i:0900}.dat")).collect();
    let mut upload = vec![("claims.json", UHC)];
    upload.extend(many.iter().map(|rel| (rel.as_str(), "x")));
    assert_eq!(looked(&files(&upload), &none), Some(Ok(0)));
    // an export's folder, kept twice for its files
    let (data, readme) = (
        format!("d/{long}/data.json"),
        format!("d/{long}/README.txt"),
    );
    let exported = files(&[
        ("claims.json", UHC),
        (&data, r#"{"events": [], "details": {}, "labs": []}"#),
        (&readme, "Sanguity export: Robin Example (made up)\n"),
    ]);
    let within = |held_bytes| {
        let limits = Limits {
            held_bytes,
            ..Limits::default()
        };
        let empty = BTreeSet::new();
        let around = Around {
            zips: &none,
            done: &BTreeSet::from(["claims.json".to_owned()]),
            offered: &empty,
            refused: &empty,
        };
        let found = importer("uhc")
            .map(|uhc| unread(&exported, uhc, &around, &ask(), &mut Budget::new(limits)));
        found.map(|f| f.map(|(things, _)| things.len()))
    };
    assert_eq!(within(15_000), over);
    assert_eq!(within(25_000), Some(Ok(0)));
}

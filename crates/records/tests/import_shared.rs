//! What several importers share: the notes of what is left out, and each export's own files

use std::collections::BTreeSet;

use records::Edition;
use records::import::shared::{CANT_BE_ADDED, Left, LeftOut, Names, under};
use records::import::{Budget, Limits, Notes, Rel, Warning};

fn left<'a>(n: usize, names: Names<'a>) -> Left<'a> {
    Left {
        said: Some("said by a server".to_owned()),
        n,
        one: "letter has no date",
        many: "letters have no date",
        so: CANT_BE_ADDED,
        names,
    }
}

/// What the phone says of these
fn said(all: Vec<Left>, whole: &[(&str, &str)]) -> (Vec<Warning>, Vec<String>) {
    let mut b = Budget::new(Limits::default());
    let (mut out, mut warnings, mut notes) = (LeftOut::default(), Vec::new(), Notes::default());
    for one in all {
        assert_eq!(Ok(()), out.add(Edition::Phone, &mut warnings, one, &mut b));
    }
    for (text, file) in whole {
        let noted = out.not_read(
            Edition::Phone,
            (*text).to_owned(),
            (*file).to_owned(),
            &mut b,
        );
        assert_eq!(Ok(()), noted);
    }
    assert_eq!(Ok(()), out.say(&mut warnings, &mut notes, &mut b));
    let told = notes.told.into_iter().map(|(rel, _)| rel).collect();
    (warnings, told)
}

#[test]
fn a_count_of_thousands_has_a_comma() {
    let names = vec![String::new(); 1503];
    let (warnings, _) = said(vec![left(1503, Names::Each(&names))], &[]);
    assert_eq!(
        vec![Warning::LeftOut {
            text: "1,503 letters have no date, so they can't be added.".to_owned(),
            what: Vec::new(),
        }],
        warnings
    );
    let names: Vec<String> = (0..1503).map(|n| format!("n{n}")).collect();
    let (warnings, _) = said(vec![left(1503, Names::Each(&names))], &[]);
    let Some(Warning::LeftOut { text, what }) = warnings.first() else {
        panic!("{warnings:?}");
    };
    assert!(text.ends_with("and 1,500 more"), "{text}");
    assert_eq!(&names, what);
}

#[test]
fn at_most_three_files_are_noted_as_told_of() {
    let files = ["a/1.pdf", "a/2.pdf", "b/3.pdf", "b/4.pdf"];
    let (warnings, told) = said(vec![left(4, Names::Files(&files))], &[]);
    assert_eq!(vec!["a/1.pdf", "a/2.pdf", "b/3.pdf"], told);
    // the names are the files', not the things' own
    assert!(matches!(
        warnings.as_slice(),
        [Warning::LeftOut { what, .. }] if what.is_empty()
    ));
}

#[test]
fn a_file_not_read_is_noted_with_its_reason_before_the_rest() {
    let (warnings, _) = said(
        vec![left(1, Names::Files(&["a.pdf"]))],
        &[("b wasn't read.", "b.json"), ("b wasn't read.", "b.json")],
    );
    assert_eq!(2, warnings.len(), "{warnings:?}");
    assert_eq!(
        Some(&Warning::NotRead {
            text: "b wasn't read.".to_owned(),
            file: "b.json".to_owned(),
            why: true,
        }),
        warnings.first()
    );
}

#[test]
fn a_file_is_of_the_nearest_folder_it_is_under() {
    let rels: Vec<Rel> = ["x/a", "x/y/a", "x/y/z/a", "a", "x/other"]
        .iter()
        .map(|rel| (*rel).to_owned())
        .collect();
    let roots: BTreeSet<&str> = ["", "x/", "x/y/"].into_iter().collect();
    // a file its nearest folder doesn't hold is no folder's
    let held = |root: &str, below: &str| below != "other" && !(root == "x/" && below == "y/a");
    let found = under(rels.iter(), &roots, held);
    let of = |root: &str| -> Vec<&str> {
        let files = found.get(root).into_iter().flatten();
        files.map(String::as_str).collect()
    };
    assert_eq!(vec!["a"], of(""));
    assert_eq!(vec!["x/a"], of("x/"));
    assert_eq!(vec!["x/y/a", "x/y/z/a"], of("x/y/"));
}

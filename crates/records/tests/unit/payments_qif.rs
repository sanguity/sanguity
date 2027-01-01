//! What each step of a QIF read counts: its cells of work, and the bytes it holds, at most and once done

use std::fmt::Debug;
use std::sync::Arc;

use super::*;
use crate::import::{Limits, OpenError};

struct Bytes(Vec<u8>);

impl Open for Bytes {
    fn open(&self) -> Result<Box<dyn std::io::Read + '_>, OpenError> {
        Ok(Box::new(self.0.as_slice()))
    }

    fn size(&self) -> Result<u64, OpenError> {
        u64::try_from(self.0.len()).map_err(|_| OpenError::Unreadable)
    }

    fn read_at(&self, _at: u64, _buf: &mut [u8]) -> Result<usize, OpenError> {
        Err(OpenError::Unreadable)
    }
}

/// The fewest of a limit under which `ran` is content
fn least(ran: impl Fn(u64) -> bool) -> usize {
    let (mut low, mut high) = (0, 100_000_000);
    while low < high {
        let mid = u64::midpoint(low, high);
        if ran(mid) {
            high = mid;
        } else {
            low = mid + 1;
        }
    }
    usize::try_from(low).unwrap_or(usize::MAX)
}

/// What a step counts: the cells, the most bytes held at once, and those held once it is done
#[derive(Debug, PartialEq)]
struct Counted {
    cells: usize,
    most: usize,
    after: usize,
}

fn counted<T: Debug>(step: impl Fn(&mut Budget) -> Result<T, Stop>) -> Counted {
    let ran = |limits: Limits| step(&mut Budget::new(limits)).is_ok();
    let mut b = Budget::new(Limits::default());
    assert!(step(&mut b).is_ok());
    Counted {
        cells: least(|cells| {
            ran(Limits {
                cells,
                ..Limits::default()
            })
        }),
        most: least(|held_bytes| {
            ran(Limits {
                held_bytes,
                ..Limits::default()
            })
        }),
        after: usize::try_from(b.held()).unwrap_or(usize::MAX),
    }
}

/// The records of a text, and how many the upload's tables hold after
fn records_of(text: &str, b: &mut Budget) -> Result<(usize, Upload), Stop> {
    let mut all = Upload::new(b)?;
    let read = records(text, &mut all, b)?;
    Ok((read.map_or(0, |records| records.len()), all))
}

impl Debug for Upload {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str("Upload")
    }
}

#[test]
fn a_record_holds_its_texts_its_parts_and_its_account() {
    let (long, short) = ("m".repeat(1000), "n".repeat(100));
    let name = "a".repeat(200);
    let category = "c".repeat(100);
    let text = format!("!Account\nN{name}\n^\n!Type:Bank\nM{long}\nM{short}\nS{category}\n^\n");
    let found = counted(|b| records_of(&text, b));
    let tables = 4 * size_of::<String>() + block(200) + 4 * size_of::<Record>();
    let after = tables + block(100) + block(100) + 4 * size_of::<Part>();
    assert_eq!(found.after, after);
    // the longer memo is held until the shorter one has taken its place
    let parts = block(100) + 4 * size_of::<Part>();
    let before = 4 * size_of::<String>() + block(200);
    assert_eq!(
        found.most,
        after
            .max(before + block(1000) + block(100))
            .max(after - parts)
    );
    // a line counts one, and one more for each sixteen bytes of it
    let lines: usize = text.split('\n').map(|line| 1 + line.len() / 16).sum();
    assert_eq!(found.cells, lines);
}

#[test]
fn a_memo_replaced_is_given_back() {
    let memos = |n: usize| {
        format!(
            "!Type:Bank\n{}^\n",
            format!("M{}\n", "m".repeat(1000)).repeat(n)
        )
    };
    let after = |n: usize| counted(|b| records_of(&memos(n), b)).after;
    assert_eq!(after(3), after(1));
}

#[test]
fn loading_holds_the_records_and_the_levels_and_not_the_text() {
    let name = "a:".to_owned() + &"b".repeat(100);
    let text = format!("!Type:Bank\nL{name}\n^\n");
    let other = "x".repeat(50);
    let of = |qif: &str| {
        let file = |bytes: &str| -> Arc<dyn Open> { Arc::new(Bytes(bytes.as_bytes().to_vec())) };
        Files::new(vec![
            ("a.txt".to_owned(), file(&other)),
            ("b.qif".to_owned(), file(qif)),
        ])
    };
    let files = of(&text);
    let step = |b: &mut Budget| {
        let mut all = Upload::new(b)?;
        let found = load(&files, &mut all, &mut Warnings::new(), b)?;
        Ok(found.len())
    };
    let found = counted(step);
    let said = "Not read: a.txt isn't a QIF file.";
    let refused = 2 * block(said.len()) + block("a.txt".len());
    let record = 4 * size_of::<Record>() + block(name.len());
    let levels = block(1) + block(name.len()) + 2 * SEEN_BYTES;
    let list = 4 * size_of::<(&Rel, Vec<Record>)>();
    let table = 4 * size_of::<String>();
    assert_eq!(found.after, table + refused + record + levels + list);
    let lines: usize = text.split('\n').map(|line| 1 + line.len() / 16).sum();
    assert_eq!(found.cells, lines + 1 + name.len() / 16);
}

#[test]
fn an_account_label_is_counted_once() {
    let name = "n".repeat(320);
    let step = |times: usize| {
        let name = name.clone();
        move |b: &mut Budget| {
            let mut labels = Labels::default();
            for _ in 0..times {
                labels.label(1, &name, b)?;
            }
            Ok(labels.of.len())
        }
    };
    let once = counted(step(1));
    let shown = ACCOUNT_MAX;
    let texts = block(320) + 2 * block(shown) + 2 * block(shown);
    let after = texts + 3 * SEEN_BYTES + 4 * size_of::<Label>() + SEEN_BYTES;
    assert_eq!(
        once,
        Counted {
            cells: 1 + 320 / 16,
            most: after,
            after,
        }
    );
    assert_eq!(counted(step(3)), once);
}

/// The records of a text as a file of an upload has them, and its accounts
fn loaded(text: &str) -> (Vec<Record>, Vec<String>) {
    let mut b = Budget::new(Limits::default());
    match Upload::new(&mut b).and_then(|mut all| {
        let read = records(text, &mut all, &mut b)?;
        Ok((read.unwrap_or_else(|_| Vec::new()), all.accounts))
    }) {
        Ok(found) => found,
        Err(stop) => panic!("{stop:?}"),
    }
}

/// The records read as one file's rows
fn read_rows<'a>(text: &str, accounts: &'a [String], b: &mut Budget) -> Result<Reading<'a>, Stop> {
    let mut reading = Reading {
        accounts,
        ..Reading::default()
    };
    let (records, _) = loaded(text);
    reading.file(0, "a.qif", records, &mut Warnings::new(), b)?;
    Ok(reading)
}

#[test]
fn reading_a_record_holds_what_the_row_keeps() {
    let date = "2/30/2026";
    let category = "c".repeat(100);
    let payee = "p".repeat(300);
    let good = format!("D3/14/2026\nT-1\nP{payee}\nM{category}\n^\n");
    let split = format!("D{date}\nS{category}\n$-1\n^\n");
    let text = format!("!Type:Bank\n{good}{split}");
    let (_, accounts) = loaded(&text);
    let step = |b: &mut Budget| {
        // what loading holds of the records, given back by the reading
        b.hold(4 * size_of::<Record>())?;
        let reading = read_rows(&text, &accounts, b)?;
        Ok(reading.rows.len())
    };
    let found = counted(step);
    let label = 3 * SEEN_BYTES + 4 * size_of::<Label>() + SEEN_BYTES;
    let impossible = block(10) + 2 * size_of::<String>();
    let texts = block(300) + block(100);
    let key = "payments-qif:h:".len() + 16;
    let keys = 3 * (block(key) + SEEN_BYTES);
    let parts = size_of::<Split>();
    let days = 2 * block(10);
    let rows = 4 * size_of::<Row>();
    let after = label + impossible + texts + keys + parts + days + rows;
    assert_eq!(found.after, after);
    // and before it is done, the records' room and the shaped dates
    let dates = 4 * size_of::<String>() + block(9) + block(9);
    assert_eq!(found.most, after + dates + 4 * size_of::<Record>());
    let shaped = 2 * (1 + 9 / 8);
    // its texts are 412 bytes and 9, and the second has a part
    let each = [1 + 412 / 16, 1 + 1];
    // the label of the account with no name
    assert_eq!(found.cells, shaped + each.iter().sum::<usize>() + 1);
}

/// What is offered of one file's rows, which holds nothing once it is made
fn offering(text: &str, with_categories: bool) -> Counted {
    let (_, accounts) = loaded(text);
    let step = |b: &mut Budget| {
        let mut read = Budget::new(Limits::default());
        let reading = read_rows(text, &accounts, &mut read)?;
        let rel = "a.qif".to_owned();
        offered(
            &reading.rows,
            &[&rel],
            &reading.labels,
            with_categories,
            &[],
            b,
        )
    };
    counted(step)
}

#[test]
fn what_the_offer_counts_is_held_and_given_back() {
    let name = "Aaaaaaaa:Bbbbbbbbbbbbbbbbbbbb";
    let text = format!("!Type:Bank\nD3/14/2026\nT-1\nPx\nL{name}\n^\n");
    let found = offering(&text, true);
    let parent = "Aaaaaaaa";
    let label = format!("{parent} and its subcategories");
    let held = 2 * SEEN_BYTES + block(parent.len()) + block(label.len()) + SEEN_BYTES;
    assert_eq!(
        found,
        Counted {
            cells: 1 + name.len() / 4,
            most: held,
            after: 0,
        }
    );

    let memo = "m ".repeat(100);
    let text = format!("!Type:Bank\nD3/14/2026\nT-1\nPLakeside\nM{memo}\n^\n");
    let found = offering(&text, false);
    let words = Suggestions::new(&[]).words();
    let text = "Lakeside ".len() + memo.trim_end_matches(' ').len();
    assert_eq!(
        found,
        Counted {
            cells: words + text / 16,
            most: SEEN_BYTES,
            after: 0,
        }
    );
}

#[test]
fn a_chosen_row_is_counted_as_it_is_gone_over() {
    let category = "c".repeat(100);
    let memo = "m".repeat(200);
    let payee = "p".repeat(100);
    let whole = format!("D3/14/2026\nT-1\nP{payee}\nM{memo}\nL{category}\n^\n");
    let split = format!("D3/14/2026\nT-1\nPx\nS{category}\nE{memo}\n$-1\n^\n");
    let text = format!("!Type:Bank\n{whole}{split}");
    let (_, accounts) = loaded(&text);
    let mut read = Budget::new(Limits::default());
    let Ok(reading) = read_rows(&text, &accounts, &mut read) else {
        panic!("not read");
    };
    let [one, two] = &reading.rows[..] else {
        panic!("two rows");
    };
    let chosen = Chosen {
        categories: [category.as_str()].into(),
        whole: Default::default(),
        words: Vec::new(),
    };
    let cells = |row: &Row| counted(|b| Ok(chosen.by_category(row, b)?.is_some())).cells;
    assert_eq!(cells(one), 1 + 100 / 4);
    assert_eq!(cells(two), 1 + 100 / 4 + 200 / 16);

    let found = counted(|b| {
        let found = Found {
            cents: -100,
            memo: memo.clone(),
            category: "",
        };
        let made = paid(one, "2026-03-14", "", found, &mut Keys::new(NAME), b)?;
        Ok(made.is_some())
    });
    let held = block(10) + block(100);
    assert_eq!(
        found,
        Counted {
            cells: 1 + (100 + 200) / 16,
            most: held,
            after: held,
        }
    );
}

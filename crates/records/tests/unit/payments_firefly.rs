//! What a read of a Firefly III export still counts when it ends, part by part

use std::sync::Arc;

use pycompat::date::{Date, DateTime, Offset};
use pycompat::json::{self, Options, Value};

use super::IMPORTER;
use crate::Edition;
use crate::import::claims::shared::weight;
use crate::import::{Ask, Budget, Choice, Data, Files, Limits, Open, OpenError, Rel, Warning};

const HEAD: &str = "journal_id,group_id,type,amount,date,description,source_name,destination_name,\
                    category,tags\n";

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

/// What is held after a read of these files, and the read's data
fn held(of: &[(&str, &str)], choose: Option<&str>, limits: Limits) -> Option<(u64, Value)> {
    let each = of.iter().map(|(rel, text)| {
        let file: Arc<dyn Open> = Arc::new(Bytes(text.as_bytes().to_vec()));
        ((*rel).to_owned(), file)
    });
    let now = DateTime {
        date: Date {
            year: 2026,
            month: 1,
            day: 1,
        },
        hour: 0,
        minute: 0,
        second: 0,
        micro: 0,
        offset: Some(Offset(0, 0)),
    };
    let mut a = Ask::new(Edition::Server, now);
    let options = Options {
        max_depth: 8,
        keep_decimals: false,
    };
    a.choose = choose.and_then(|c| Some(Choice::new(json::read(c, &options).ok()?.value)));
    let mut b = Budget::new(limits);
    let read = (IMPORTER.parse)(&Files::new(each.collect()), &a, &mut b).ok()?;
    match read.data {
        Data::Value(data) => Some((b.held(), data)),
        _ => None,
    }
}

fn after(of: &[(&str, &str)], choose: Option<&str>) -> u64 {
    held(of, choose, Limits::default()).map_or(0, |(held, _)| held)
}

fn bytes(n: usize) -> u64 {
    u64::try_from(n).unwrap_or(u64::MAX)
}

#[test]
fn a_payment_is_counted_in_the_answer_and_in_what_it_is_put_in_order_by() {
    let payee = "p".repeat(200);
    let text = format!("{HEAD}1,1,Withdrawal,-1,2026-03-02,,,{payee},Medical,\n");
    let files = [("ff.csv", text.as_str())];
    let choose = r#"{"categories":["Medical"]}"#;
    let Some((paid, data)) = held(&files, Some(choose), Limits::default()) else {
        assert_eq!(after(&files, Some(choose)), 1);
        return;
    };
    // the day and the payee in small letters, the file's currency, and the room of the list
    let list = 4 * size_of::<(String, String, f64, Value)>();
    let more = block(10) + block(200) + (block(0) + 64) + list;
    assert_eq!(paid - after(&files, None), bytes(more));

    let payment = match &data {
        Value::Object(data) => match data.get("outOfPocket") {
            Some(Value::Object(paid)) => match paid.get("payments") {
                Some(Value::Array(payments)) => payments.first(),
                _ => None,
            },
            _ => None,
        },
        _ => None,
    };
    let answer = bytes(payment.map_or(0, weight) + 160);
    let fits = |answer_bytes| {
        let limits = Limits {
            answer_bytes,
            ..Limits::default()
        };
        held(&files, Some(choose), limits).is_some()
    };
    assert!(fits(answer));
    assert!(!fits(answer - 1));
}

/// The block the allocator gives for `n` bytes
fn block(n: usize) -> usize {
    crate::labs::row::block(n)
}

#[test]
fn a_file_said_or_kept_by_its_name_is_counted_with_its_place() {
    let one = [("ff.csv", HEAD)];
    let name = "n".repeat(300);
    let said = [("ff.csv", HEAD), (name.as_str(), "")];
    let text = format!("Not read: {name} isn't a Firefly III transactions export.");
    let more = block(text.len()) + block(300) + 2 * size_of::<Warning>();
    assert_eq!(after(&said, None) - after(&one, None), bytes(more));
    let other = format!("{name}.csv");
    let two = [("ff.csv", HEAD), (other.as_str(), HEAD)];
    let more = block(304) + 2 * size_of::<Rel>();
    assert_eq!(after(&two, None) - after(&one, None), bytes(more));
}

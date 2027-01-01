//! Amounts of money and their currencies, against what 0.4.2 wrote (`python3 tools/pycompat_data.py amount`)

mod keyed_table;

use keyed_table::{Said, check, gave, list, text};
use pycompat::float_repr;
use pycompat::json::{Int, Value};
use records::import::claims::amount::{
    MoneyCommas, cell, currency_cell, currency_column, currency_of, currency_read, of,
    row_currencies, too_much, typed, unread,
};
use records::labs::number::DecimalComma;

const TABLE: &str = include_str!("data/amount.tsv");

fn number(x: Option<f64>) -> Said {
    Some(x.map_or(Value::Null, |x| Value::Str(format!("f{}", float_repr(x)))))
}

fn word(s: Option<String>) -> Said {
    Some(s.map_or(Value::Null, Value::Str))
}

fn index(v: &Value) -> Option<Option<usize>> {
    match v {
        Value::Null => Some(None),
        Value::Int(Int::Small(n)) => usize::try_from(*n).ok().map(Some),
        _ => None,
    }
}

fn place(i: Option<usize>) -> Said {
    Some(i.map_or(Value::Null, |i| {
        Value::Int(Int::Small(i64::try_from(i).unwrap_or(-1)))
    }))
}

fn strings(v: &Value) -> Option<Vec<String>> {
    list(v)?
        .iter()
        .map(|s| text(s).map(str::to_owned))
        .collect()
}

fn mode(v: &Value) -> Option<DecimalComma> {
    match v {
        Value::Null => Some(DecimalComma::Unknown),
        Value::Bool(true) => Some(DecimalComma::Yes),
        Value::Bool(false) => Some(DecimalComma::No),
        _ => None,
    }
}

fn one(args: &[Value]) -> Option<&str> {
    text(args.first()?)
}

#[test]
fn amounts_match_python() {
    assert_eq!(typed("12,50"), Ok(Some(12.5)));
    assert_eq!(typed("12,5"), Ok(Some(12.5)));
    assert_eq!(typed("1 250"), Ok(Some(1250.0)));
    assert_eq!(typed("1,250.00"), Ok(Some(1250.0)));
    assert_eq!(typed("1,2,3"), Err(MoneyCommas));
    assert_eq!(typed("12,5000"), Err(MoneyCommas));
    assert_eq!(cell("(12.00)", DecimalComma::No, false), Some(-12.0));

    check(TABLE, "typed", 467, |args| {
        Some(match typed(one(args)?) {
            Ok(x) => number(x),
            Err(MoneyCommas) => gave("!".to_owned()),
        })
    });
    check(TABLE, "cell", 2802, |args| {
        let before = matches!(args.get(2)?, Value::Bool(true));
        Some(number(cell(one(args)?, mode(args.get(1)?)?, before)))
    });
    check(TABLE, "of", 503, |args| Some(number(of(args.first()?))));
    check(TABLE, "unread", 503, |args| {
        Some(Some(Value::Bool(unread(args.first()?))))
    });
    check(TABLE, "too_much", 6, |args| match args.first()? {
        Value::Float(x) => Some(Some(Value::Bool(too_much(*x)))),
        _ => None,
    });
}

#[test]
fn currencies_match_python() {
    check(TABLE, "currency_cell", 119, |args| {
        Some(word(currency_cell(one(args)?)))
    });
    check(TABLE, "currency_of", 119, |args| {
        Some(word(currency_of(one(args)?)))
    });
    check(TABLE, "currency_column", 28, |args| {
        let header = strings(args.first()?)?;
        let taken: Option<Vec<usize>> = list(args.get(1)?)?
            .iter()
            .map(|v| index(v).flatten())
            .collect();
        Some(place(currency_column(&header, &taken?)))
    });
    check(TABLE, "currency_read", 28, |args| {
        let rows: Option<Vec<Vec<String>>> = list(args.get(1)?)?.iter().map(strings).collect();
        let rows = rows?;
        let read = currency_read(index(args.first()?)?, rows.iter().map(Vec::as_slice));
        Some(place(read))
    });
    check(TABLE, "row_currencies", 36, |args| {
        let cells = strings(args.first()?)?;
        let amounts = strings(args.get(2)?)?;
        let amounts: Vec<&str> = amounts.iter().map(String::as_str).collect();
        let said = row_currencies(&cells, index(args.get(1)?)?, &amounts);
        Some(Some(Value::Array(
            said.into_iter().map(Value::Str).collect(),
        )))
    });
}

//! The rules the payments importers share, against what 0.4.2 gives (`python3 tools/pycompat_data.py payments_csv`):
//! long numbers masked, a choice held to what was offered, the words and keys of a row

use pycompat::json::{self, Options, Style, Value, write};
use records::import::payments::{
    CARE_WORDS, Keys, MAX_OFFERED, Payment, applied, check, choices, clean, even, group_of, hits,
    masked, masked_account, mostly_refunds, offer, payment, picked, suggest,
};
use records::import::{Choice, Offered, Refusal, Stop};
use records::keys::source::{Field, hash_a};

const TABLE: &str = include_str!("data/payments_csv.tsv");

fn read(text: &str) -> Option<Value> {
    let options = Options {
        max_depth: 32,
        keep_decimals: false,
    };
    json::read(text, &options).ok().map(|read| read.value)
}

fn json(v: &Value) -> String {
    let style = Style {
        ascii: true,
        sort_keys: false,
        compact: true,
    };
    write(v, style)
}

fn string(v: &Value) -> Option<&str> {
    match v {
        Value::Str(s) => Some(s),
        _ => None,
    }
}

fn list(v: &Value) -> Option<&[Value]> {
    match v {
        Value::Array(items) => Some(items),
        _ => None,
    }
}

/// The rows of one name, as (arguments, what Python gave)
fn rows(name: &str) -> Vec<(Vec<Value>, Value)> {
    TABLE
        .lines()
        .filter_map(|line| {
            let mut columns = line.split('\t');
            if columns.next() != Some(name) {
                return None;
            }
            let args = list(&read(columns.next()?)?)?.to_vec();
            Some((args, read(columns.next()?)?))
        })
        .collect()
}

/// The places of the rows of `name` that `same` doesn't hold for, and how many rows there are
fn differing(name: &str, same: impl Fn(&[Value], &Value) -> Option<bool>) -> (Vec<usize>, usize) {
    let found = rows(name);
    let differ = found
        .iter()
        .enumerate()
        .filter(|(_, (args, expected))| same(args, expected) != Some(true))
        .map(|(at, _)| at)
        .take(8)
        .collect();
    (differ, found.len())
}

#[test]
fn masked_matches_python() {
    let (differ, n) = differing("masked", |args, expected| {
        let given = string(args.first()?)?;
        let [payee, account] = list(expected)? else {
            return None;
        };
        Some(masked(given) == string(payee)? && masked_account(given) == string(account)?)
    });
    assert!(n > 1300, "{n} rows");
    assert_eq!(differ, Vec::<usize>::new());
}

#[test]
fn runs_of_digits_are_masked_past_their_length() {
    for (digits, payee, account) in [
        ("1234", "x 1234 y", "x 1234 y"),
        ("12345", "x 12345 y", "x \u{2026}2345 y"),
        ("12345678", "x 12345678 y", "x \u{2026}5678 y"),
        ("123456789", "x \u{2026}6789 y", "x \u{2026}6789 y"),
        (
            "1234 5678-9012 3456 7890",
            "x \u{2026}7890 y",
            "x \u{2026}7890 y",
        ),
        ("123\u{a0}456 - 789", "x \u{2026}6789 y", "x \u{2026}6789 y"),
    ] {
        let text = format!("x {digits} y");
        assert_eq!(masked(&text), payee, "{digits}");
        assert_eq!(masked_account(&text), account, "{digits}");
    }
    // what isn't masked is left as it is written
    assert_eq!(masked("a  b\u{7} 1234"), "a  b\u{7} 1234");
    // and a masked text is as it is kept
    assert_eq!(masked("a  b\u{7} 123456789"), "a b \u{2026}6789");
}

#[test]
fn account_numbers_are_masked() {
    assert_eq!(
        masked_account("Checking 000123454471"),
        "Checking \u{2026}4471"
    );
    assert_eq!(masked_account("ref 000099990921"), "ref \u{2026}0921");
    assert_eq!(
        masked_account("HSA card 9999_0921"),
        "HSA card \u{2026}0921"
    );
    assert_eq!(masked("ref 000099990921"), "ref \u{2026}0921");
}

#[test]
fn a_choice_is_read_as_the_server_reads_it() {
    let (differ, n) = differing("check", |args, expected| {
        let [sent, offered] = args else {
            return None;
        };
        let got = match check(&Choice::new(sent.clone()), &Offered::new(offered.clone())) {
            Ok(applied) => json(applied.value()),
            Err(Stop::Refused(Refusal::Payments(_))) => "refused".to_owned(),
            Err(_) => return None,
        };
        Some(got == string(expected)?)
    });
    assert!(n > 60, "{n} rows");
    assert_eq!(differ, Vec::<usize>::new());
}

#[test]
fn a_choice_not_offered_is_refused() {
    let offered = choices(
        1,
        ["2026-01-02"],
        vec![offer(
            "categories",
            "Categories",
            [("Medical", 1)],
            &Default::default(),
        )],
        Vec::new(),
        Value::Null,
    );
    let sent = read(r#"{"categories":["Rent of Somebody"]}"#).unwrap_or(Value::Null);
    let refused = check(&Choice::new(sent), &Offered::new(offered));
    let Err(Stop::Refused(refusal)) = refused else {
        panic!("read");
    };
    let said = refusal.said(records::Edition::Server);
    assert_eq!(said, "Choose only from what this file's review offered.");
    assert!(!format!("{refusal:?}").contains("Somebody"));
}

#[test]
fn words_and_kinds_are_found_as_the_server_finds_them() {
    let (differ, n) = differing("hits", |args, expected| {
        let [text, word] = args else {
            return None;
        };
        Some(Value::Bool(hits(string(text)?, string(word)?)) == *expected)
    });
    assert!(n > 10, "{n} rows");
    assert_eq!(differ, Vec::<usize>::new());
    let (differ, n) = differing("group", |args, expected| {
        let [category, memo, payee] = args else {
            return None;
        };
        let got = group_of(string(category)?, &[string(memo)?, string(payee)?]);
        Some(got == string(expected)?)
    });
    assert!(n > 100, "{n} rows");
    assert_eq!(differ, Vec::<usize>::new());
    assert_eq!(even("  Dr. O'Hara_2 "), "dr o hara 2");
    assert_eq!(clean("a\u{200b}b \t c\u{202e}", 4), "ab c");
}

#[test]
fn a_kind_is_found_in_a_text_of_any_length() {
    let long = "x ".repeat(2_000_000);
    assert_eq!(
        group_of("", &[&format!("{long}insurance premium")]),
        "Health insurance premiums"
    );
    assert_eq!(group_of(&long, &["dental"]), "Dental");
}

#[test]
fn words_are_suggested_commonest_first() {
    let hints = vec!["Harbor".to_owned(), "lab".to_owned(), "!!".to_owned()];
    let got = suggest(
        ["a Clinic lab", "the clinic", "harbor clinical", "nothing"],
        &hints,
    );
    assert_eq!(
        json(&got),
        "{\"label\":\"Payees with these words\",\"of\":4,\"suggested\":[{\"word\":\"clinic\",\"n\":3},\
         {\"word\":\"Harbor\",\"n\":1},{\"word\":\"lab\",\"n\":1}]}"
    );
    assert_eq!(CARE_WORDS.len(), 11);
}

#[test]
fn a_list_offers_the_commonest_names_and_says_how_many_more_there_are() {
    let names: Vec<String> = (0..MAX_OFFERED + 2).map(|n| format!("n{n:04}")).collect();
    let mut counts: Vec<(&str, usize)> = names.iter().map(|n| (n.as_str(), 1)).collect();
    counts.extend([("z  z", 2), ("z z", 1), (" ", 9)]);
    let labels = [("z z".to_owned(), "Zed\u{200b}".to_owned())]
        .into_iter()
        .collect();
    let got = json(&offer("k", "K", counts, &labels));
    assert!(got.starts_with(
        "{\"key\":\"k\",\"label\":\"K\",\"items\":[{\"name\":\"z z\",\"n\":3,\"label\":\"Zed\"},{\"name\":\"n0000\",\"n\":1}"
    ));
    assert!(got.ends_with("\"n0498\",\"n\":1}],\"more\":3}"), "{got}");
}

#[test]
fn the_offer_spans_the_days_and_a_read_counts_what_it_left_out() {
    let got = choices(
        2,
        ["2026-02-01", "no day", "2026-01-31", "2026-1-1"],
        Vec::new(),
        Vec::new(),
        Value::Null,
    );
    assert_eq!(
        json(&got),
        "{\"total\":2,\"from\":\"2026-01-31\",\"to\":\"2026-02-01\",\"lists\":[],\"flags\":[],\"words\":null}"
    );
    let got = applied(Value::Null, 3, 1, &[(0, "none"), (2, "two")]);
    assert_eq!(
        json(got.value()),
        "{\"applied\":null,\"read\":3,\"kept\":1,\"left_out\":[{\"n\":2,\"what\":\"two\"}]}"
    );
}

#[test]
fn a_row_is_picked_by_a_chosen_name_or_word() {
    let choice =
        read(r#"{"categories":["Medical"],"tags":["x"],"words":["clin"]}"#).unwrap_or(Value::Null);
    assert!(picked(&choice, &[("categories", &["Medical"])], ""));
    assert!(picked(&choice, &[("tags", &["y", "x"])], ""));
    assert!(picked(&choice, &[("categories", &["Rent"])], "The Clinic"));
    assert!(!picked(&choice, &[("categories", &["Rent"])], "Market"));
    assert!(!picked(&Value::Null, &[], "Clinic"));
}

#[test]
fn a_repeated_row_has_its_own_key() {
    let mut keys = Keys::new("payments-x");
    let first = keys.key(&[" A ", "b"]);
    let fields = [Field::Text("a"), Field::Text("B")];
    assert_eq!(first, hash_a("payments-x", &fields));
    assert_eq!(keys.key(&["a", "b"]), format!("{first}:2"));
    assert_eq!(keys.key(&["a", "b"]), format!("{first}:3"));
}

#[test]
fn a_payment_is_its_row_cleaned() {
    let mut keys = Keys::new("payments-x");
    let row = Payment {
        d: "2026-01-02",
        payee: " Corner\u{200b}  Drugs ",
        amount: 12.345_6,
        account: "Card",
        memo: "Rx",
        hsa: Some("HSA"),
        ..Payment::default()
    };
    let got = payment(row, &mut keys).unwrap_or(Value::Null);
    let key = hash_a(
        "payments-x",
        &["2026-01-02", "Corner Drugs", "12.35", "Card", "Rx"].map(Field::Text),
    );
    assert_eq!(
        json(&got),
        format!(
            "{{\"d\":\"2026-01-02\",\"payee\":\"Corner Drugs\",\"group\":\"Pharmacy\",\"amount\":12.35,\
             \"account\":\"Card\",\"memo\":\"Rx\",\"est\":false,\"key\":\"{key}\",\"hsa\":\"HSA\"}}"
        )
    );
    let own = Payment {
        key: Some("given"),
        ..row
    };
    let got = payment(own, &mut keys).unwrap_or(Value::Null);
    assert!(json(&got).contains("\"key\":\"given\""));
    for amount in [f64::NAN, f64::INFINITY, 1.1e12, -1.1e12] {
        assert!(payment(Payment { amount, ..row }, &mut keys).is_none());
    }
}

#[test]
fn a_file_of_mostly_money_in_is_said() {
    let paid = |amount| read(&format!("{{\"amount\":{amount}}}")).unwrap_or(Value::Null);
    assert!(mostly_refunds(&[paid("-1.0"), paid("-2.0"), paid("3.0")]).is_some());
    assert!(mostly_refunds(&[paid("-1.0"), paid("3.0")]).is_none());
    assert!(mostly_refunds(&[paid("-1.0")]).is_none());
    assert!(mostly_refunds(&[paid("-1.0"), paid("-2.0"), paid("3.0"), paid("4.0")]).is_none());
}

//! Care categories and drug names

use pycompat::json::{Value, py_str};
use pycompat::text::{decimal, first, is_word, join_words, lower, strip, title, upper};

use super::{Unshaped, text_or_empty};

/// Whether `code` starts with `pattern`, where "#" is any digit
fn matches_start(code: &str, pattern: &str) -> bool {
    let mut chars = code.chars();
    pattern.chars().all(|p| {
        chars.next().is_some_and(|c| match p {
            '#' => decimal(c).is_some(),
            _ => c == p,
        })
    })
}

fn starts(code: &str, patterns: &[&str]) -> bool {
    patterns.iter().any(|p| matches_start(code, p))
}

fn holds(text: &str, words: &[&str]) -> bool {
    words.iter().any(|w| text.contains(w))
}

/// A code's first `chars` characters in upper case: no more of it says anything here, however long it is
pub fn code_start(code: &str, chars: usize) -> String {
    upper(first(code, chars))
}

/// The category of one billed line, from its code and description; "" for none
pub fn code_category(code: &str, desc: &str) -> &'static str {
    let code = code_start(code, 5);
    let c = first(&code, 5);
    let t = lower(desc);
    let t = t.as_str();
    if t.contains("stem cell") || c.starts_with("0081") {
        "Stem cell transplant"
    } else if c == "00891"
        || t.contains("cell therapy")
        || starts(c, &["Q2041", "Q2042", "Q2053", "Q2054", "Q2055", "Q2056"])
    {
        "CAR-T cell therapy"
    } else if starts(c, &["963", "964", "965", "J"])
        || holds(
            t,
            &[
                "chemo",
                "infusion",
                "injection",
                "transfus",
                "immunotherap",
                "pharmacy charges",
            ],
        )
        || ["00636", "00250", "00260", "00335"].contains(&c)
    {
        "Chemo, infusions & drugs"
    } else if c.starts_with("77") || t.contains("radiation") {
        "Radiation therapy"
    } else if c == "OPS" || t.contains("outpatient services") {
        "Hospital outpatient (facility)"
    } else if starts(c, &["9922#", "9923#", "99218", "99219", "9947#", "9929#"])
        || holds(
            t,
            &[
                "room and board",
                "inpatient",
                "hospital care",
                "intensive care",
                "emergency",
                "observation",
            ],
        )
    {
        "Hospital physician care"
    } else if starts(
        c,
        &[
            "9920#", "99211", "99212", "99213", "99214", "99215", "9924#", "G2211", "9944#",
            "9942#",
        ],
    ) || holds(
        t,
        &[
            "office o/p",
            "office visit",
            "consult",
            "telehealth",
            "telephone",
        ],
    ) {
        "Doctor visits"
    } else if c.starts_with("97")
        || holds(
            t,
            &[
                "therapeutic exercise",
                "physical therap",
                "exercise therapy",
                "gait",
                "neuromuscular",
            ],
        )
    {
        "Physical therapy"
    } else if c.starts_with('8')
        || c.starts_with("36415")
        || holds(
            t,
            &[
                "laborator",
                "patholog",
                "blood count",
                "blood sample",
                "metabolic",
                "panel",
                "culture",
                "assay",
                "cytometry",
                "tissue exam",
            ],
        )
    {
        "Lab & pathology"
    } else if starts(
        c,
        &[
            "70###", "71###", "72###", "73###", "74###", "75###", "76###", "93###", "78###",
        ],
    ) || holds(
        t,
        &[
            "radiolog",
            "imaging",
            "x-ray",
            "ct",
            "mri",
            "ultrasound",
            "echocardiog",
            "pet",
            "electrocardiog",
        ],
    ) {
        "Imaging & tests"
    } else if starts(c, &["S912", "S913", "G029", "G030", "T10"])
        || (t.contains("nurse") && t.contains("home"))
        || holds(
            t,
            &[
                "services of a registered nurse",
                "services of a registered practical",
                "services of a licensed nurse",
                "services of a licensed practical",
            ],
        )
    {
        "Home health"
    } else if starts(c, &["E", "K", "A4", "A6", "A7"])
        || holds(
            t,
            &["pump", "equipment", "supplies", "wheelchair", "walker"],
        )
    {
        "Equipment & supplies"
    } else if starts(c, &["1####", "2####", "3####", "4####", "5####", "6####"])
        || holds(
            t,
            &["procedure", "biopsy", "puncture", "catheter", "aspiration"],
        )
    {
        "Procedures"
    } else {
        ""
    }
}

/// A line's part, null where it has none
fn part<'a>(line: &'a Value, key: &str) -> &'a Value {
    match line {
        Value::Object(map) => map.get(key).unwrap_or(&Value::Null),
        _ => &Value::Null,
    }
}

/// The start of each line's code in upper case: one character more than a revenue code has
fn codes(lines: &[Value]) -> Result<Vec<String>, Unshaped> {
    lines
        .iter()
        .map(|l| Ok(code_start(text_or_empty(part(l, "code"))?, 6)))
        .collect()
}

fn revenue_bill(codes: &[String]) -> bool {
    let revenue = codes
        .iter()
        .filter(|c| c.chars().count() == 5 && matches_start(c, "00###"))
        .count();
    !codes.is_empty() && revenue >= (codes.len() / 2).max(1)
}

/// A facility bill: at least half its lines carry revenue codes (00xxx)
pub fn is_facility(lines: &[Value]) -> Result<bool, Unshaped> {
    Ok(revenue_bill(&codes(lines)?))
}

/// The category of a claim: a facility bill's is a hospital's charges, but for CAR-T and stem cell transplant; else that
/// of the most expensive line that has one. `stays` are the (start, end) of the stays it is read with: a facility bill
/// inside one is a stay's.
pub fn care_category(
    kind: &str,
    title: &Value,
    lines: &[Value],
    provider: &Value,
    date: &str,
    stays: &[(String, String)],
) -> Result<&'static str, Unshaped> {
    if kind == "pharmacy" {
        return Ok("Pharmacy");
    }
    let codes = codes(lines)?;
    if revenue_bill(&codes) {
        if codes.iter().any(|c| c == "00891") {
            return Ok("CAR-T cell therapy");
        }
        if codes.iter().any(|c| starts(c, &["0081", "00362"])) {
            return Ok("Stem cell transplant");
        }
        let day = first(date, 10);
        let within = |(from, to): &(String, String)| first(from, 10) <= day && day <= first(to, 10);
        return Ok(if !date.is_empty() && stays.iter().any(within) {
            "Hospital stay (facility)"
        } else {
            "Hospital outpatient (facility)"
        });
    }
    let (mut best, mut most) = ("", -1.0);
    for line in lines {
        let category = code_category(
            text_or_empty(part(line, "code"))?,
            text_or_empty(part(line, "desc"))?,
        );
        let billed = match part(line, "billed") {
            Value::Float(x) => *x,
            _ => 0.0,
        };
        if !category.is_empty() && billed > most {
            (best, most) = (category, billed);
        }
    }
    if best.is_empty() {
        best = code_category("", &format!("{} {}", py_str(title), py_str(provider)));
    }
    Ok(if best.is_empty() {
        "Other medical"
    } else {
        best
    })
}

const FORMS: [(&str, &str); 12] = [
    ("TAB", "tablet"),
    ("CAP", "capsule"),
    ("SOL", "solution"),
    ("INJ", "injection"),
    ("SUSP", "suspension"),
    ("CRE", "cre"),
    ("OIN", "oin"),
    ("PAK", "pak"),
    ("KIT", "kit"),
    ("POW", "pow"),
    ("SYR", "syr"),
    ("PEN", "pen"),
];

/// The form a pharmacy's name goes on with, and what follows it
fn form(rest: &str) -> Option<(&'static str, &str)> {
    FORMS.iter().find_map(|(written, word)| {
        let dose = rest.strip_prefix(written)?;
        (!dose.chars().next().is_some_and(is_word)).then_some((*word, dose))
    })
}

/// "OXYCODONE HCL TAB 5MG" -> "Oxycodone Hcl 5mg tablet"
pub fn nice_drug(name: &str) -> String {
    let n = join_words(name);
    let capital = |c: char| c.is_ascii_uppercase() || c == '/' || c == '-';
    let named =
        |word: &str| !word.is_empty() && word.chars().all(|c| capital(c) || c.is_ascii_digit());
    let second = |word: &str| {
        word.len() >= 2
            && word.starts_with(|c: char| c.is_ascii_uppercase())
            && word.chars().all(capital)
    };
    let parts = n
        .split_once(' ')
        .filter(|(head, _)| named(head))
        .and_then(|(head, rest)| {
            let longer = rest.split_once(' ').filter(|(word, _)| second(word));
            longer
                .and_then(|(word, after)| {
                    let (form, dose) = form(after)?;
                    let name = n.get(..head.len() + 1 + word.len())?;
                    Some((name, form, dose))
                })
                .or_else(|| form(rest).map(|(form, dose)| (head, form, dose)))
        });
    match parts {
        Some((name, form, dose)) => {
            let dose = lower(dose.trim_start_matches(pycompat::text::is_space));
            let said = format!("{} {dose} {form}", title(name));
            strip(&said.replace("  ", " ")).to_owned()
        }
        None => title(&n),
    }
}

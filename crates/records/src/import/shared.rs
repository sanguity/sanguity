//! What several importers share: the count of what is left out and can't be added (`LeftOut`), each export's own files
//! (`under`), the note on results their source withdrew (`withdrawn_said`) and the one on numbers too large to keep
//! (`not_finite_left_out`)

use super::Warning;

/// The note on `n` numbers too large to keep, or not numbers at all, that were left out
pub fn not_finite_left_out(n: u32) -> Warning {
    let s = if n == 1 { "" } else { "s" };
    Warning::Plain(format!(
        "Left out {n} number{s} too large to keep or not a number at all (such as Infinity or NaN)."
    ))
}

/// The note on the results, and the reports with none, that a file marks cancelled or entered in error
pub fn withdrawn_said(results: usize, reports: usize) -> Option<Warning> {
    let parts: Vec<String> = [(results, "result"), (reports, "report")]
        .iter()
        .filter(|(n, _)| *n > 0)
        .map(|(n, what)| format!("{n} {what}{}", if *n == 1 { "" } else { "s" }))
        .collect();
    (!parts.is_empty()).then(|| {
        Warning::Check(format!(
            "Left out {} marked as cancelled, withdrawn or entered in error by the source.",
            parts.join(" and ")
        ))
    })
}

//! What a budget counts for a PDF file, found as the least of each limit under which it is answered no differently

use records::import::{Budget, Limits, Open};
use records::read::pdf::{PageText, Pdf, PdfError};

/// Every page in both modes, twice over with the file closed between
fn outcome(file: &dyn Open, limits: &Limits) -> Vec<Result<PageText, PdfError>> {
    let mut budget = Budget::new(*limits);
    let mut out = Vec::new();
    for _ in 0..2 {
        match Pdf::open(file, &limits.pdf, &mut budget) {
            Ok(mut pdf) => {
                for page in 0..pdf.pages() {
                    out.push(pdf.layout_text(page, &mut budget));
                    out.push(pdf.plain_text(page, &mut budget));
                }
                pdf.close(&mut budget);
            }
            Err(e) => out.push(Err(e)),
        }
        budget.next_file();
    }
    out
}

fn least(file: &dyn Open, limit: fn(&mut Limits) -> &mut u64) -> u64 {
    let mut limits = Limits::default();
    let whole = outcome(file, &limits);
    let (mut low, mut high) = (0, *limit(&mut limits));
    while low < high {
        let middle = low + (high - low) / 2;
        let mut less = Limits::default();
        *limit(&mut less) = middle;
        if outcome(file, &less) == whole {
            high = middle;
        } else {
            low = middle + 1;
        }
    }
    low
}

/// The work and the memory counted for a file: a count left out or made twice changes them
pub fn counted(file: &dyn Open) -> (u64, u64) {
    (
        least(file, |l| &mut l.cells),
        least(file, |l| &mut l.held_bytes),
    )
}

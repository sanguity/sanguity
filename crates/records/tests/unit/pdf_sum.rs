//! Floats added as Python 3.12's `sum()` adds them, and rounded as its `round(x, 3)` rounds them

use super::layout::{py_sum, round3};

#[test]
fn each_addition_s_rounding_is_carried_to_the_end() {
    assert_eq!(py_sum([1e16, 1.0, -1e16]), 1.0);
    assert_eq!(py_sum([1.0, 1e16, -1e16]), 1.0);
    assert_eq!(py_sum([0.1; 10]), 1.0);
    assert_eq!(py_sum([f64::INFINITY, 1.0]), f64::INFINITY);
    assert_eq!(py_sum([f64::MAX, f64::MAX]), f64::INFINITY);
    assert_eq!(py_sum([]), 0.0);
}

#[test]
fn a_number_rounds_to_three_places_as_its_exact_decimals_say() {
    // halves in thousandths and their neighbours, both sides of nought, near and far from it
    let centres = (-3_000..3_000).map(|n| f64::from(n) / 2_000.0);
    let far = [1.0005, 2.675, 1e9 + 0.0005, 1e12 + 0.5, 1e14, 1e300, 5e-324];
    for x in centres.chain(far) {
        for x in [x.next_down(), x, x.next_up(), -x] {
            let exact: f64 = format!("{x:.3}").parse().unwrap_or(f64::NAN);
            assert_eq!(round3(x).to_bits(), exact.to_bits(), "{x:e}");
        }
    }
    assert!(round3(f64::NAN).is_nan());
    assert_eq!(round3(f64::NEG_INFINITY), f64::NEG_INFINITY);
}

//! A child's growth percentiles, as `server/growth.py` works them out from the growth tables: the WHO's charts to two
//! years, the CDC's from two to twenty. Where a measurement falls, never what that means.
//!
//! The tables are given at run time ([`Growth`]); without them there are no percentiles.

use pycompat::date::Date;
use pycompat::json::Value;
use pycompat::text::first;

use super::person::Person;
use super::units::number;
use crate::snapshot::shelf::Growth;

const MONTH_DAYS: f64 = 30.4375;
/// The last age in days the WHO's charts are used for
const WHO_TO: i64 = 730;
const CDC_TO: f64 = 240.0 * MONTH_DAYS;
const Z95: f64 = 1.644_853_6;

/// A measurement the charts have
#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub enum Key {
    /// kg
    Weight,
    /// cm: the length under two, the height from two
    Height,
    /// kg/m², from two
    Bmi,
    /// cm, under two
    Head,
}

#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub enum Sex {
    Male,
    Female,
}

impl Sex {
    /// The sex as About this person holds it; None for any other, which has no charts
    pub fn of(held: &str) -> Option<Sex> {
        match held {
            "male" => Some(Sex::Male),
            "female" => Some(Sex::Female),
            _ => None,
        }
    }
}

/// The age on a day for growth charts
#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub struct Age {
    /// The age the charts are read at: corrected for a baby born early, under two
    pub days: i64,
    /// Since birth
    pub chrono: i64,
    pub corrected: bool,
}

/// Which charts an age in days is read on
#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub enum Chart {
    Who,
    Cdc,
}

impl Chart {
    pub fn said(self) -> &'static str {
        match self {
            Chart::Who => "WHO",
            Chart::Cdc => "CDC",
        }
    }
}

pub fn chart(days: f64) -> Chart {
    if days <= WHO_TO as f64 {
        Chart::Who
    } else {
        Chart::Cdc
    }
}

/// The day a text starts with, as `date.fromisoformat(text[:10])` reads it
fn day_of(text: &str) -> Option<Date> {
    Date::parse(first(text, 10))
}

/// None without a birth date, before it (or before the due date, for a baby born early), or at twenty and over
pub fn age(day: &str, person: &Person) -> Option<Age> {
    let birth = day_of(&person.birth_date)?;
    let on = day_of(day)?;
    let born = (birth.year, birth.month, birth.day);
    if (on.year, on.month, on.day) < born {
        return None;
    }
    let before = (on.month, on.day) < (birth.month, birth.day);
    if i32::from(on.year) - i32::from(birth.year) - i32::from(before) >= 20 {
        return None;
    }
    let chrono = on.ordinal() - birth.ordinal();
    let early = match day_of(&person.due_date) {
        Some(due) if due.ordinal() > birth.ordinal() => due.ordinal() - birth.ordinal(),
        _ => 0,
    };
    if early != 0 && chrono <= WHO_TO {
        return (chrono >= early).then(|| Age {
            days: chrono - early,
            chrono,
            corrected: true,
        });
    }
    Some(Age {
        days: chrono,
        chrono,
        corrected: false,
    })
}

fn row(v: &Value) -> Option<&[Value]> {
    match v {
        Value::Array(row) => Some(row),
        _ => None,
    }
}

/// The age a row is for
fn at_age(rows: &[Value], i: usize) -> Option<f64> {
    number(row(rows.get(i)?)?.first()?)
}

/// L, M, S and what follows them at the age, between the two rows around it
fn lms_at(rows: &[Value], a: f64) -> Option<Vec<f64>> {
    let (mut lo, mut hi) = (0, rows.len().checked_sub(1)?);
    if a < at_age(rows, lo)? || a > at_age(rows, hi)? {
        return None;
    }
    while hi - lo > 1 {
        let middle = (lo + hi) / 2;
        if at_age(rows, middle)? <= a {
            lo = middle;
        } else {
            hi = middle;
        }
    }
    let (x, y) = (row(rows.get(lo)?)?, row(rows.get(hi)?)?);
    let (from, to) = (at_age(rows, lo)?, at_age(rows, hi)?);
    let f = if to == from {
        0.0
    } else {
        (a - from) / (to - from)
    };
    let between = x.iter().zip(y).skip(1).map(|(v, w)| {
        let v = number(v)?;
        Some(v + (number(w)? - v) * f)
    });
    between.collect()
}

// the powers, logarithm and exponential are the platform's, which on the server is the one 0.4.2's Python calls
fn lms_z(x: f64, l: f64, m: f64, s: f64) -> f64 {
    if l.abs() < 1e-12 {
        (x / m).ln() / s
    } else {
        ((x / m).powf(l) - 1.0) / (l * s)
    }
}

fn lms_x(z: f64, l: f64, m: f64, s: f64) -> f64 {
    if l.abs() < 1e-12 {
        m * (s * z).exp()
    } else {
        m * (1.0 + l * s * z).powf(1.0 / l)
    }
}

fn norm_cdf(z: f64) -> f64 {
    0.5 * erfc(-z / 2.0_f64.sqrt())
}

// erfc's tail, from FreeBSD's s_erf.c as musl has it, with the platform's exponential: 0.4.2's Python calls musl's,
// and the libm crate's tail takes another exponential, which differs in the last digit.
/*
 * Copyright (C) 1993 by Sun Microsystems, Inc. All rights reserved.
 *
 * Developed at SunPro, a Sun Microsystems, Inc. business.
 * Permission to use, copy, modify, and distribute this
 * software is freely granted, provided that this notice
 * is preserved.
 */
const RA: [f64; 8] = [
    -0.009_864_944_034_847_148,
    -0.693_858_572_707_181_8,
    -10.558_626_225_323_291,
    -62.375_332_450_326_006,
    -162.396_669_462_573_47,
    -184.605_092_906_711_04,
    -81.287_435_506_306_6,
    -9.814_329_344_169_145,
];
const SA: [f64; 8] = [
    19.651_271_667_439_257,
    137.657_754_143_519_04,
    434.565_877_475_229_23,
    645.387_271_733_267_9,
    429.008_140_027_567_83,
    108.635_005_541_779_44,
    6.570_249_770_319_282,
    -0.060_424_415_214_858_1,
];
const RB: [f64; 7] = [
    -0.009_864_942_924_700_1,
    -0.799_283_237_680_523,
    -17.757_954_917_754_752,
    -160.636_384_855_821_92,
    -637.566_443_368_389_6,
    -1_025.095_131_611_077_2,
    -483.519_191_608_651_4,
];
const SB: [f64; 7] = [
    30.338_060_743_482_46,
    325.792_512_996_573_9,
    1_536.729_586_084_437,
    3_199.858_219_508_595_5,
    2_553.050_406_433_164_4,
    474.528_541_206_955_37,
    -22.440_952_446_585_82,
];

/// The polynomial of these coefficients, the constant first
fn poly(s: f64, of: &[f64]) -> f64 {
    let mut terms = of.iter().rev();
    let first = terms.next().copied().unwrap_or_default();
    terms.fold(first, |sum, &c| c + s * sum)
}

/// `math.erfc`
fn erfc(x: f64) -> f64 {
    let a = x.abs();
    if !(1.25..28.0).contains(&a) {
        return libm::erfc(x);
    }
    let s = 1.0 / (a * a);
    let (r, big_s) = if a.to_bits() >> 32 < 0x4006_db6d {
        (poly(s, &RA), 1.0 + s * poly(s, &SA))
    } else {
        (poly(s, &RB), 1.0 + s * poly(s, &SB))
    };
    // the value without its low half, so that its square is exact
    let z = f64::from_bits(a.to_bits() & 0xffff_ffff_0000_0000);
    let tail = (-z * z - 0.5625).exp() * ((z - a) * (z + a) + r / big_s).exp() / a;
    if x > 0.0 { tail } else { 2.0 - tail }
}

/// The percentile, 0 to 100, of a measurement `x` at an age in days; None when the charts have none for it
pub fn percentile(growth: &Growth, key: Key, sex: Sex, days: f64, x: f64) -> Option<f64> {
    if !(0.0..=CDC_TO).contains(&days) || x.is_nan() || x <= 0.0 {
        return None;
    }
    let chart = chart(days);
    let (name, table) = match (chart, key) {
        (Chart::Who, Key::Weight) => ("who", "weight"),
        (Chart::Who, Key::Height) => ("who", "length"),
        (Chart::Who, Key::Head) => ("who", "head"),
        (Chart::Cdc, Key::Weight) => ("cdc", "weight"),
        (Chart::Cdc, Key::Height) => ("cdc", "stature"),
        (Chart::Cdc, Key::Bmi) => ("cdc", "bmi"),
        (Chart::Who, Key::Bmi) | (Chart::Cdc, Key::Head) => return None,
    };
    let code = match sex {
        Sex::Male => "1",
        Sex::Female => "2",
    };
    let Value::Object(tables) = &growth.0 else {
        return None;
    };
    let Value::Object(charts) = tables.get(name)? else {
        return None;
    };
    let Value::Object(sexes) = charts.get(table)? else {
        return None;
    };
    let rows = row(sexes.get(code)?)?;
    let age = match chart {
        Chart::Who => days,
        Chart::Cdc => days / MONTH_DAYS,
    };
    let at = lms_at(rows, age)?;
    let (&l, &m, &s) = (at.first()?, at.get(1)?, at.get(2)?);
    // the CDC's extended BMI-for-age: above the 95th, by the distance from it
    if chart == Chart::Cdc && key == Key::Bmi {
        let p95 = lms_x(Z95, l, m, s);
        if x >= p95 {
            return Some(90.0 + 10.0 * norm_cdf((x - p95) / at.get(3)?));
        }
    }
    let mut z = lms_z(x, l, m, s);
    // the WHO's: beyond 3 SD, in the distance between the 2 and 3 SD lines
    if chart == Chart::Who && table != "length" && z.abs() > 3.0 {
        let sign = if z > 0.0 { 1.0 } else { -1.0 };
        let (sd3, sd2) = (lms_x(3.0 * sign, l, m, s), lms_x(2.0 * sign, l, m, s));
        z = 3.0 * sign + (x - sd3) / (sd3 - sd2).abs();
    }
    let p = 100.0 * norm_cdf(z);
    p.is_finite().then_some(p)
}

/// "62nd", "below the 1st", "above the 99th"
pub fn said(p: f64) -> String {
    if p < 0.5 {
        return "below the 1st".to_owned();
    }
    if p >= 99.5 {
        return "above the 99th".to_owned();
    }
    let n = libm::floor(p + 0.5) as i64;
    let suffix = match (n % 100, n % 10) {
        (11..=13, _) => "th",
        (_, 1) => "st",
        (_, 2) => "nd",
        (_, 3) => "rd",
        _ => "th",
    };
    format!("{n}{suffix}")
}

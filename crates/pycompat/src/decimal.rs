//! Decimal arithmetic as Python's `decimal` does it in its default context: 28 digits, half to even.

use std::cmp::Ordering;
use std::fmt;
use std::hash::{Hash, Hasher};

use num_bigint::BigUint;

use crate::float_repr;

/// The context's `prec`
const PRECISION: i64 = 28;
/// The context's `Emax`, and less its sign `Emin`: how far from 1 a number's first digit may be
const FURTHEST: i64 = 999_999;
/// The most digits read, and the most zeros `quantize` adds: this crate's own limit, not Python's
const DIGITS: i64 = 10_000;

/// Where a dropped half goes
#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub enum Round {
    /// `ROUND_HALF_EVEN`
    HalfEven,
    /// `ROUND_HALF_UP`: away from zero
    HalfUp,
}

/// A finite `decimal.Decimal`: `coefficient` times ten to the `exponent`, and a sign a zero has too. Equal, and
/// ordered, by value.
#[derive(Clone)]
pub struct Dec {
    negative: bool,
    coefficient: BigUint,
    exponent: i64,
}

impl Dec {
    /// `Decimal(text)` of a number in ASCII digits, every digit kept; None for anything else, and for one longer or
    /// further from 1 than the context goes
    pub fn parse(text: &str) -> Option<Dec> {
        let (negative, rest) = match text.strip_prefix('-') {
            Some(rest) => (true, rest),
            None => (false, text.strip_prefix('+').unwrap_or(text)),
        };
        let (number, power) = match rest.split_once(['e', 'E']) {
            Some((number, power)) => (number, power.parse::<i32>().ok()?),
            None => (rest, 0),
        };
        let (whole, fraction) = number.split_once('.').unwrap_or((number, ""));
        let digits = [whole, fraction].concat();
        if digits.is_empty()
            || digits.len() > usize::try_from(DIGITS).ok()?
            || !digits.bytes().all(|b| b.is_ascii_digit())
        {
            return None;
        }
        Dec {
            negative,
            coefficient: BigUint::parse_bytes(digits.as_bytes(), 10)?,
            exponent: i64::from(power) - i64::try_from(fraction.len()).ok()?,
        }
        .within()
    }

    /// `Decimal(repr(x))`; None where x isn't finite
    pub fn of_repr(x: f64) -> Option<Dec> {
        Dec::parse(&float_repr(x))
    }

    /// `Decimal(x)`, every digit of the float; None where x isn't finite
    pub fn of_f64(x: f64) -> Option<Dec> {
        if !x.is_finite() {
            return None;
        }
        let bits = x.to_bits();
        let biased = i64::try_from((bits >> 52) & 0x7ff).ok()?;
        let fraction = bits & ((1 << 52) - 1);
        // x is mantissa times two to the power
        let (mut mantissa, mut power) = match biased {
            0 => (fraction, -1074),
            _ => (fraction | (1 << 52), biased - 1075),
        };
        if mantissa == 0 {
            power = 0;
        }
        while power < 0 && mantissa & 1 == 0 {
            mantissa >>= 1;
            power += 1;
        }
        let mantissa = BigUint::from(mantissa);
        let times = u32::try_from(power.unsigned_abs()).ok()?;
        Some(Dec {
            negative: x.is_sign_negative(),
            coefficient: if power < 0 {
                mantissa * BigUint::from(5_u32).pow(times)
            } else {
                mantissa << times
            },
            exponent: power.min(0),
        })
    }

    /// `Decimal(10) ** n`
    pub fn pow10(n: i32) -> Option<Dec> {
        let n = i64::from(n);
        // a whole number is written out while it has no more digits than the context keeps
        let exponent = if n < 0 {
            n
        } else {
            (n - (PRECISION - 1)).max(0)
        };
        Dec {
            negative: false,
            coefficient: ten_to(n - exponent),
            exponent,
        }
        .within_after(n)
    }

    /// `self + other`; None where Python raises, as in the others
    pub fn add(&self, other: &Dec) -> Option<Dec> {
        let (mut a, mut b) = (self.clone(), other.clone());
        if a.is_zero() || b.is_zero() {
            // zeros are added as far down as a digit the context keeps, and no further
            let lowest = a.exponent.min(b.exponent);
            let sign = a.negative && b.negative;
            let mut sum = if !a.is_zero() {
                a
            } else if !b.is_zero() {
                b
            } else {
                return Some(Dec {
                    negative: sign,
                    coefficient: BigUint::ZERO,
                    exponent: lowest,
                });
            };
            let exponent = lowest.max(sum.exponent - PRECISION - 1).min(sum.exponent);
            sum.coefficient *= ten_to(sum.exponent - exponent);
            sum.exponent = exponent;
            return sum.rounded();
        }
        if a.adjusted() < b.adjusted() {
            std::mem::swap(&mut a, &mut b);
        }
        // one too small to reach the digits kept counts only for being there
        let reach = a.exponent.min(a.adjusted() - PRECISION - 1);
        if b.adjusted() < reach {
            b.coefficient = BigUint::from(1_u32);
            b.exponent = reach - 1;
        }
        let exponent = a.exponent.min(b.exponent);
        let x = &a.coefficient * ten_to(a.exponent - exponent);
        let y = &b.coefficient * ten_to(b.exponent - exponent);
        let (negative, coefficient) = if a.negative == b.negative {
            (a.negative, x + y)
        } else if x >= y {
            let difference = x - y;
            (a.negative && difference != BigUint::ZERO, difference)
        } else {
            (b.negative, y - x)
        };
        Dec {
            negative,
            coefficient,
            exponent,
        }
        .rounded()
    }

    pub fn sub(&self, other: &Dec) -> Option<Dec> {
        let mut other = other.clone();
        other.negative = !other.negative;
        self.add(&other)
    }

    pub fn mul(&self, other: &Dec) -> Option<Dec> {
        Dec {
            negative: self.negative != other.negative,
            coefficient: &self.coefficient * &other.coefficient,
            exponent: self.exponent + other.exponent,
        }
        .rounded()
    }

    pub fn div(&self, other: &Dec) -> Option<Dec> {
        if other.is_zero() {
            return None;
        }
        let negative = self.negative != other.negative;
        // the exponent an exact quotient is brought back to
        let ideal = self.exponent - other.exponent;
        if self.is_zero() {
            return Dec {
                negative,
                coefficient: BigUint::ZERO,
                exponent: ideal,
            }
            .rounded();
        }
        let shift = other.length() - self.length() + PRECISION + 1;
        let (over, under) = if shift >= 0 {
            (&self.coefficient * ten_to(shift), other.coefficient.clone())
        } else {
            (
                self.coefficient.clone(),
                &other.coefficient * ten_to(-shift),
            )
        };
        let mut quotient = &over / &under;
        let mut exponent = ideal - shift;
        if over % &under != BigUint::ZERO {
            // so that what is left over isn't taken for a half
            if &quotient % 5_u32 == BigUint::ZERO {
                quotient += 1_u32;
            }
        } else {
            while exponent < ideal && &quotient % 10_u32 == BigUint::ZERO {
                quotient /= 10_u32;
                exponent += 1;
            }
        }
        Dec {
            negative,
            coefficient: quotient,
            exponent,
        }
        .rounded()
    }

    /// `+self`: rounded as the context rounds
    pub fn plus(&self) -> Option<Dec> {
        let mut same = self.clone();
        same.negative &= !same.is_zero();
        same.rounded()
    }

    /// `quantize` to this many places (negative: tens, hundreds) in a context with digits to spare. None where that
    /// would add more zeros than a number is read with digits.
    pub fn quantize(&self, places: i32, round: Round) -> Option<Dec> {
        let exponent = -i64::from(places);
        let coefficient = if exponent <= self.exponent {
            let zeros = self.exponent - exponent;
            if zeros > DIGITS {
                return None;
            } else if self.is_zero() {
                BigUint::ZERO
            } else {
                &self.coefficient * ten_to(zeros)
            }
        } else {
            dropped(&self.coefficient, exponent - self.exponent, round)
        };
        Some(Dec {
            negative: self.negative,
            coefficient,
            exponent,
        })
    }

    /// `float(self)`
    pub fn to_f64(&self) -> f64 {
        let sign = if self.negative { "-" } else { "" };
        // what is written here is always a float's text, one too large being infinity
        format!("{sign}{}e{}", self.coefficient, self.exponent)
            .parse()
            .unwrap_or_default()
    }

    /// `format(self, "f")`
    pub fn plain(&self) -> String {
        let sign = if self.negative { "-" } else { "" };
        let digits = self.coefficient.to_string();
        if self.exponent >= 0 {
            let zeros = if self.is_zero() { 0 } else { self.exponent };
            let zeros = usize::try_from(zeros).unwrap_or_default();
            return format!("{sign}{digits}{}", "0".repeat(zeros));
        }
        let places = usize::try_from(self.exponent.unsigned_abs()).unwrap_or_default();
        // a format takes no width as large as a number's places can be
        let zeros = places.saturating_add(1).saturating_sub(digits.len());
        let digits = format!("{}{digits}", "0".repeat(zeros));
        // there is at least one digit more than there are places
        let (whole, fraction) = digits
            .split_at_checked(digits.len().saturating_sub(places))
            .unwrap_or((&digits, ""));
        format!("{sign}{whole}.{fraction}")
    }

    fn is_zero(&self) -> bool {
        self.coefficient == BigUint::ZERO
    }

    /// How many digits the coefficient has, a zero's being one
    fn length(&self) -> i64 {
        // no coefficient is near this long
        i64::try_from(self.coefficient.to_string().len()).unwrap_or(i64::MAX)
    }

    /// The power of ten of the first digit
    fn adjusted(&self) -> i64 {
        self.exponent + self.length() - 1
    }

    /// The number if its first digit is within the context's range, and a zero with its exponent brought into it
    fn within(mut self) -> Option<Dec> {
        if self.is_zero() {
            let lowest = -(FURTHEST + PRECISION - 1);
            self.exponent = self.exponent.clamp(lowest, FURTHEST);
            return Some(self);
        }
        let adjusted = self.adjusted();
        self.within_after(adjusted)
    }

    fn within_after(self, adjusted: i64) -> Option<Dec> {
        (-FURTHEST..=FURTHEST).contains(&adjusted).then_some(self)
    }

    /// As the context leaves a result: 28 digits, half to even
    fn rounded(mut self) -> Option<Dec> {
        let excess = self.length() - PRECISION;
        if excess > 0 {
            self.coefficient = dropped(&self.coefficient, excess, Round::HalfEven);
            self.exponent += excess;
            // 999...9 rounds up to a digit more
            if self.length() > PRECISION {
                self.coefficient /= 10_u32;
                self.exponent += 1;
            }
        }
        self.within()
    }
}

/// Ten to a power that isn't negative and isn't large: a number's length, or the precision
fn ten_to(power: i64) -> BigUint {
    BigUint::from(10_u32).pow(u32::try_from(power).unwrap_or_default())
}

/// `coefficient` without its last `count` digits, rounded
fn dropped(coefficient: &BigUint, count: i64, round: Round) -> BigUint {
    // more than there are digits leaves nothing, not even a half
    if count > i64::try_from(coefficient.to_string().len()).unwrap_or(i64::MAX) {
        return BigUint::ZERO;
    }
    let unit = ten_to(count);
    let mut kept = coefficient / &unit;
    let up = match ((coefficient % &unit) * 2_u32).cmp(&unit) {
        Ordering::Greater => true,
        Ordering::Equal => round == Round::HalfUp || &kept % 2_u32 != BigUint::ZERO,
        Ordering::Less => false,
    };
    if up {
        kept += 1_u32;
    }
    kept
}

impl PartialEq for Dec {
    fn eq(&self, other: &Dec) -> bool {
        self.cmp(other) == Ordering::Equal
    }
}

impl Eq for Dec {}

impl PartialOrd for Dec {
    fn partial_cmp(&self, other: &Dec) -> Option<Ordering> {
        Some(self.cmp(other))
    }
}

impl Ord for Dec {
    fn cmp(&self, other: &Dec) -> Ordering {
        // -1, 0 or 1: either zero is 0
        let sign = |d: &Dec| match (d.is_zero(), d.negative) {
            (true, _) => 0,
            (false, true) => -1,
            (false, false) => 1,
        };
        let signs = sign(self).cmp(&sign(other));
        if signs != Ordering::Equal || self.is_zero() {
            return signs;
        }
        // the same first place leaves coefficients that differ in length by no more than they are long
        let size = self.adjusted().cmp(&other.adjusted()).then_with(|| {
            let exponent = self.exponent.min(other.exponent);
            (&self.coefficient * ten_to(self.exponent - exponent))
                .cmp(&(&other.coefficient * ten_to(other.exponent - exponent)))
        });
        if self.negative { size.reverse() } else { size }
    }
}

/// Of the value: 1, 1.0 and 10E-1 are one key of a map
impl Hash for Dec {
    fn hash<H: Hasher>(&self, state: &mut H) {
        if self.is_zero() {
            return state.write_u8(0);
        }
        let digits = self.coefficient.to_string();
        let significant = digits.trim_end_matches('0');
        self.negative.hash(state);
        significant.hash(state);
        self.adjusted().hash(state);
    }
}

/// The type's name only: a number here is part of a record
impl fmt::Debug for Dec {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Dec")
    }
}

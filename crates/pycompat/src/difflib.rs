//! Python's difflib: how alike two texts are, as `SequenceMatcher(None, a, b)` finds it, `autojunk` among it. At
//! worst the work grows with the cube of the length, so a caller has to cut its texts to 200 characters.

use std::collections::HashMap;

/// A `b` of this many characters has its common ones left out of where a match may start
const AUTOJUNK: usize = 200;

/// The second text, and where each of its characters is
struct Second {
    b: Vec<char>,
    places: HashMap<char, Vec<usize>>,
}

/// A stretch of `a` and the one of `b` that is the same
struct Match {
    i: usize,
    j: usize,
    size: usize,
}

impl Second {
    fn new(b: &str) -> Second {
        let b: Vec<char> = b.chars().collect();
        let mut places: HashMap<char, Vec<usize>> = HashMap::new();
        for (j, &c) in b.iter().enumerate() {
            places.entry(c).or_default().push(j);
        }
        if b.len() >= AUTOJUNK {
            let most = b.len() / 100 + 1;
            places.retain(|_, at| at.len() <= most);
        }
        Second { b, places }
    }

    /// The longest match within `a[alo..ahi]` and `b[blo..bhi]`, of equal ones the first in `a`, then in `b`
    fn longest(&self, a: &[char], alo: usize, ahi: usize, blo: usize, bhi: usize) -> Match {
        let mut best = Match {
            i: alo,
            j: blo,
            size: 0,
        };
        // the length of the match ending at each place of b, for the character of a before this one
        let mut ending: HashMap<usize, usize> = HashMap::new();
        let mut next: HashMap<usize, usize> = HashMap::new();
        for (i, c) in a.iter().enumerate().take(ahi).skip(alo) {
            next.clear();
            let places = self.places.get(c).map(Vec::as_slice).unwrap_or_default();
            let from = places.partition_point(|&j| j < blo);
            for &j in places.iter().skip(from).take_while(|&&j| j < bhi) {
                let before = j.checked_sub(1).and_then(|j| ending.get(&j));
                let size = before.copied().unwrap_or(0) + 1;
                next.insert(j, size);
                if size > best.size {
                    best = Match {
                        i: i + 1 - size,
                        j: j + 1 - size,
                        size,
                    };
                }
            }
            std::mem::swap(&mut ending, &mut next);
        }
        // the characters left out above still lengthen a match found
        while best.i > alo && best.j > blo && a.get(best.i - 1) == self.b.get(best.j - 1) {
            best = Match {
                i: best.i - 1,
                j: best.j - 1,
                size: best.size + 1,
            };
        }
        while best.i + best.size < ahi
            && best.j + best.size < bhi
            && a.get(best.i + best.size) == self.b.get(best.j + best.size)
        {
            best.size += 1;
        }
        best
    }

    /// Characters in the matching blocks
    fn matched(&self, a: &[char]) -> usize {
        let mut total = 0;
        let mut left = vec![(0, a.len(), 0, self.b.len())];
        while let Some((alo, ahi, blo, bhi)) = left.pop() {
            let Match { i, j, size } = self.longest(a, alo, ahi, blo, bhi);
            if size == 0 {
                continue;
            }
            total += size;
            if alo < i && blo < j {
                left.push((alo, i, blo, j));
            }
            if i + size < ahi && j + size < bhi {
                left.push((i + size, ahi, j + size, bhi));
            }
        }
        total
    }

    fn ratio(&self, a: &[char]) -> f64 {
        score(self.matched(a), a.len() + self.b.len())
    }

    /// `quick_ratio()`: never below `ratio()`, from the characters alone
    fn quick_ratio(&self, a: &[char], counts: &HashMap<char, usize>) -> f64 {
        let mut left = counts.clone();
        let shared = a
            .iter()
            .filter(|c| match left.get_mut(c) {
                Some(n) if *n > 0 => {
                    *n -= 1;
                    true
                }
                _ => false,
            })
            .count();
        score(shared, a.len() + self.b.len())
    }
}

/// `2.0 * matches / length`, and 1.0 of two empty texts
fn score(matches: usize, length: usize) -> f64 {
    // a text's length is far below 2^32, so nothing is lost
    let float = |n: usize| f64::from(u32::try_from(n).unwrap_or(u32::MAX));
    if length == 0 {
        1.0
    } else {
        2.0 * float(matches) / float(length)
    }
}

/// `SequenceMatcher(None, a, b).ratio()`
pub fn ratio(a: &str, b: &str) -> f64 {
    let a: Vec<char> = a.chars().collect();
    Second::new(b).ratio(&a)
}

/// `get_close_matches`: the places in `of` of the best `n` with a ratio of `cutoff` at least, best first; of equal
/// ratios the later text first, and of one text twice the earlier place
pub fn close_matches(word: &str, of: &[&str], n: usize, cutoff: f64) -> Vec<usize> {
    let second = Second::new(word);
    let mut counts: HashMap<char, usize> = HashMap::new();
    for &c in &second.b {
        *counts.entry(c).or_default() += 1;
    }
    let mut found: Vec<(f64, &str, usize)> = Vec::new();
    for (at, &text) in of.iter().enumerate() {
        let a: Vec<char> = text.chars().collect();
        // the two cheap bounds first, as Python does
        let most = score(a.len().min(second.b.len()), a.len() + second.b.len());
        if most < cutoff || second.quick_ratio(&a, &counts) < cutoff {
            continue;
        }
        let ratio = second.ratio(&a);
        if ratio >= cutoff {
            found.push((ratio, text, at));
        }
    }
    found.sort_by(|x, y| y.0.total_cmp(&x.0).then_with(|| y.1.cmp(x.1)));
    found.into_iter().take(n).map(|(_, _, at)| at).collect()
}

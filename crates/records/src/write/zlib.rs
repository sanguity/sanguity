//! What Python's `zlib.compress(data)` gives, byte for byte: zlib's own packing at its usual level, in a stream of one
//! piece. An undo's token holds what it undoes packed so, and is signed over these bytes: a token given by either server
//! is taken by the other, and the longest one offered is the same.

use std::io::Read;

use flate2::read::ZlibDecoder;

/// The window, the longest match and the shortest
const WINDOW: usize = 1 << 15;
const LONGEST: usize = 258;
const SHORTEST: usize = 3;
/// What is kept ahead of a match, and so how far back one may lie
const AHEAD: usize = LONGEST + SHORTEST + 1;
const FARTHEST: usize = WINDOW - AHEAD;
/// A match of three bytes farther back than this isn't worth its distance
const TOO_FAR: usize = 4096;
/// Level 6: from a match this long fewer are looked at, one this long isn't bettered, one this long ends the search,
/// and this many are looked at
const GOOD: usize = 8;
const LAZY: usize = 16;
const NICE: usize = 128;
const CHAIN: usize = 128;
/// The symbols of one block
const SYMBOLS: usize = (1 << 14) - 1;

const LITERALS: usize = 256;
const END: usize = 256;
const L_CODES: usize = 286;
const D_CODES: usize = 30;
const BL_CODES: usize = 19;
const HEAP: usize = 2 * L_CODES + 1;

const L_EXTRA: [u8; 29] = [
    0, 0, 0, 0, 0, 0, 0, 0, 1, 1, 1, 1, 2, 2, 2, 2, 3, 3, 3, 3, 4, 4, 4, 4, 5, 5, 5, 5, 0,
];
const D_EXTRA: [u8; 30] = [
    0, 0, 0, 0, 1, 1, 2, 2, 3, 3, 4, 4, 5, 5, 6, 6, 7, 7, 8, 8, 9, 9, 10, 10, 11, 11, 12, 12, 13,
    13,
];
const BL_EXTRA: [u8; 19] = [0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 2, 3, 7];
const BL_ORDER: [usize; 19] = [
    16, 17, 18, 0, 8, 7, 9, 6, 10, 5, 11, 4, 12, 3, 13, 2, 14, 1, 15,
];
/// Repeats the length before 3 to 6 times, a length of none 3 to 10 times, and 11 to 138 times
const REPEAT: usize = 16;
const NONE_SHORT: usize = 17;
const NONE_LONG: usize = 18;

/// What is at `i`, the type's nothing past the end
fn at<T: Copy + Default>(list: &[T], i: usize) -> T {
    list.get(i).copied().unwrap_or_default()
}

fn set<T>(list: &mut [T], i: usize, value: T) {
    if let Some(slot) = list.get_mut(i) {
        *slot = value;
    }
}

fn low(n: usize) -> u64 {
    u64::try_from(n).unwrap_or_default()
}

/// Bits written from the low end of each byte up
#[derive(Default)]
struct Bits {
    out: Vec<u8>,
    held: u64,
    count: u32,
}

impl Bits {
    fn send(&mut self, value: u64, bits: u8) {
        self.held |= value << self.count;
        self.count += u32::from(bits);
        while self.count >= 8 {
            self.byte();
        }
    }

    fn byte(&mut self) {
        let [low, ..] = self.held.to_le_bytes();
        self.out.push(low);
        self.held >>= 8;
        self.count = self.count.saturating_sub(8);
    }

    /// To the next whole byte
    fn whole(&mut self) {
        if self.count > 0 {
            self.byte();
        }
    }
}

/// The codes of one tree: how often each symbol comes, then its code and its length
struct Tree {
    freq: Vec<u32>,
    code: Vec<u16>,
    len: Vec<u8>,
    /// The last symbol with a code
    last: usize,
}

/// What a tree is built by
struct Kind {
    symbols: usize,
    extra: &'static [u8],
    /// The first symbol with extra bits
    base: usize,
    longest: usize,
}

const L_KIND: Kind = Kind {
    symbols: L_CODES,
    extra: &L_EXTRA,
    base: LITERALS + 1,
    longest: 15,
};
const D_KIND: Kind = Kind {
    symbols: D_CODES,
    extra: &D_EXTRA,
    base: 0,
    longest: 15,
};
const BL_KIND: Kind = Kind {
    symbols: BL_CODES,
    extra: &BL_EXTRA,
    base: 0,
    longest: 7,
};

/// A block's length in bits, by its own trees and by the fixed ones. Below nothing on the way
#[derive(Default)]
struct Lengths {
    own: i64,
    fixed: i64,
}

/// The least of a tree's nodes first, as zlib keeps them: which of two that are alike comes first decides the codes
struct Heap {
    nodes: Vec<usize>,
    len: usize,
    /// Where those taken out begin, the last first
    taken: usize,
    depth: Vec<u8>,
}

impl Heap {
    fn smaller(&self, freq: &[u32], a: usize, b: usize) -> bool {
        let (fa, fb) = (at(freq, a), at(freq, b));
        fa < fb || fa == fb && at(&self.depth, a) <= at(&self.depth, b)
    }

    fn down(&mut self, freq: &[u32], mut place: usize) {
        let moved = at(&self.nodes, place);
        let mut next = place * 2;
        while next <= self.len {
            if next < self.len
                && self.smaller(freq, at(&self.nodes, next + 1), at(&self.nodes, next))
            {
                next += 1;
            }
            let held = at(&self.nodes, next);
            if self.smaller(freq, moved, held) {
                break;
            }
            set(&mut self.nodes, place, held);
            place = next;
            next *= 2;
        }
        set(&mut self.nodes, place, moved);
    }

    fn put(&mut self, node: usize) {
        self.len += 1;
        set(&mut self.nodes, self.len, node);
        set(&mut self.depth, node, 0);
    }

    fn take(&mut self, freq: &[u32]) -> usize {
        let least = at(&self.nodes, 1);
        let last = at(&self.nodes, self.len);
        set(&mut self.nodes, 1, last);
        self.len = self.len.saturating_sub(1);
        self.down(freq, 1);
        least
    }

    fn aside(&mut self, node: usize) {
        self.taken = self.taken.saturating_sub(1);
        set(&mut self.nodes, self.taken, node);
    }
}

/// The codes of symbols of these lengths, in the order deflate gives them, each from its low end
fn codes(len: &[u8], symbols: usize) -> Vec<u16> {
    let mut count = [0_u16; 16];
    for &l in len.iter().take(symbols).filter(|&&l| l > 0) {
        let n = at(&count, l.into());
        set(&mut count, l.into(), n + 1);
    }
    let mut next = [0_u16; 16];
    let mut code = 0_u16;
    for bits in 1..16 {
        code = code.wrapping_add(at(&count, bits - 1)) << 1;
        set(&mut next, bits, code);
    }
    let of = |&l: &u8| {
        if l == 0 {
            return 0;
        }
        let code = at(&next, l.into());
        set(&mut next, l.into(), code.wrapping_add(1));
        code.reverse_bits() >> (16 - u32::from(l))
    };
    len.iter().take(symbols).map(of).collect()
}

impl Tree {
    fn of(symbols: usize) -> Tree {
        Tree {
            freq: vec![0; 2 * symbols + 1],
            code: Vec::new(),
            len: vec![0; 2 * symbols + 1],
            last: 0,
        }
    }

    fn fixed(len: Vec<u8>) -> Tree {
        Tree {
            freq: Vec::new(),
            code: codes(&len, len.len()),
            last: len.len(),
            len,
        }
    }

    fn count(&mut self, symbol: usize, times: u32) {
        let n = at(&self.freq, symbol);
        set(&mut self.freq, symbol, n + times);
    }

    /// Gives each symbol its length and code, and adds to `sum` what the block takes with them and with `fixed`'s
    fn build(&mut self, kind: &Kind, fixed: Option<&Tree>, sum: &mut Lengths) {
        let mut heap = Heap {
            nodes: vec![0; HEAP + 1],
            len: 0,
            taken: HEAP,
            depth: vec![0; 2 * kind.symbols + 1],
        };
        let mut last = None;
        for symbol in 0..kind.symbols {
            set(&mut self.len, symbol, 0);
            if at(&self.freq, symbol) > 0 {
                heap.put(symbol);
                last = Some(symbol);
            }
        }
        // a tree has two codes at least
        while heap.len < 2 {
            let node = match last {
                None => 0,
                Some(n) if n < 2 => n + 1,
                Some(_) => 0,
            };
            if last.is_none_or(|n| n < 2) {
                last = Some(node);
            }
            set(&mut self.freq, node, 1);
            heap.put(node);
            sum.own -= 1;
            sum.fixed -= fixed.map_or(0, |f| i64::from(at(&f.len, node)));
        }
        self.last = last.unwrap_or_default();
        for place in (1..=heap.len / 2).rev() {
            heap.down(&self.freq, place);
        }
        let mut dad = vec![0_usize; 2 * kind.symbols + 1];
        let mut node = kind.symbols;
        loop {
            let first = heap.take(&self.freq);
            let second = at(&heap.nodes, 1);
            heap.aside(first);
            heap.aside(second);
            let both = at(&self.freq, first) + at(&self.freq, second);
            set(&mut self.freq, node, both);
            let deep = at(&heap.depth, first).max(at(&heap.depth, second));
            set(&mut heap.depth, node, deep + 1);
            set(&mut dad, first, node);
            set(&mut dad, second, node);
            set(&mut heap.nodes, 1, node);
            node += 1;
            heap.down(&self.freq, 1);
            if heap.len < 2 {
                break;
            }
        }
        let root = at(&heap.nodes, 1);
        heap.aside(root);
        self.lengths(kind, &heap, &dad, fixed, sum);
        self.code = codes(&self.len, self.last + 1);
    }

    fn lengths(
        &mut self,
        kind: &Kind,
        heap: &Heap,
        dad: &[usize],
        fixed: Option<&Tree>,
        sum: &mut Lengths,
    ) {
        let mut count = [0_usize; 17];
        let mut over = 0_usize;
        set(&mut self.len, at(&heap.nodes, heap.taken), 0);
        for place in heap.taken + 1..HEAP {
            let node = at(&heap.nodes, place);
            let mut bits = usize::from(at(&self.len, at(dad, node))) + 1;
            if bits > kind.longest {
                bits = kind.longest;
                over += 1;
            }
            set(&mut self.len, node, u8::try_from(bits).unwrap_or_default());
            if node > self.last {
                continue;
            }
            let n = at(&count, bits);
            set(&mut count, bits, n + 1);
            let extra = match node.checked_sub(kind.base) {
                Some(of) => i64::from(at(kind.extra, of)),
                None => 0,
            };
            let times = i64::from(at(&self.freq, node));
            sum.own += times * (i64::try_from(bits).unwrap_or_default() + extra);
            if let Some(fixed) = fixed {
                sum.fixed += times * (i64::from(at(&fixed.len, node)) + extra);
            }
        }
        if over == 0 {
            return;
        }
        // codes too long are made as long as may be, and others longer in their place
        while over > 0 {
            let mut bits = kind.longest - 1;
            while bits > 0 && at(&count, bits) == 0 {
                bits -= 1;
            }
            let n = at(&count, bits);
            set(&mut count, bits, n.saturating_sub(1));
            let n = at(&count, bits + 1);
            set(&mut count, bits + 1, n + 2);
            let n = at(&count, kind.longest);
            set(&mut count, kind.longest, n.saturating_sub(1));
            over = over.saturating_sub(2);
        }
        let mut place = HEAP;
        for bits in (1..=kind.longest).rev() {
            let mut left = at(&count, bits);
            while left > 0 && place > heap.taken {
                place -= 1;
                let node = at(&heap.nodes, place);
                if node > self.last {
                    continue;
                }
                let was = i64::from(at(&self.len, node));
                let now = i64::try_from(bits).unwrap_or_default();
                if was != now {
                    sum.own += (now - was) * i64::from(at(&self.freq, node));
                    set(&mut self.len, node, u8::try_from(bits).unwrap_or_default());
                }
                left -= 1;
            }
        }
    }

    fn send(&self, symbol: usize, out: &mut Bits) {
        out.send(at(&self.code, symbol).into(), at(&self.len, symbol));
    }

    /// The lengths as they are written: each a code of the third tree's with how many more bits, and what they say
    fn runs(&self) -> Vec<(usize, u64, u8)> {
        let mut out = Vec::new();
        let mut before = None;
        let mut count = 0_usize;
        let most = |len: u8, before: Option<u8>| match len {
            0 => (138, 3),
            _ if before == Some(len) => (6, 3),
            _ => (7, 4),
        };
        let (mut longest, mut shortest) = most(at(&self.len, 0), None);
        for symbol in 0..=self.last {
            let len = at(&self.len, symbol);
            let next = (symbol < self.last).then(|| at(&self.len, symbol + 1));
            count += 1;
            if count < longest && next == Some(len) {
                continue;
            }
            if count < shortest {
                out.extend(std::iter::repeat_n((usize::from(len), 0, 0), count));
            } else if len != 0 {
                if before != Some(len) {
                    out.push((len.into(), 0, 0));
                    count -= 1;
                }
                out.push((REPEAT, low(count.saturating_sub(3)), 2));
            } else if count <= 10 {
                out.push((NONE_SHORT, low(count - 3), 3));
            } else {
                out.push((NONE_LONG, low(count - 11), 7));
            }
            count = 0;
            before = Some(len);
            (longest, shortest) = most(next.unwrap_or(u8::MAX), before);
        }
        out
    }
}

/// A length's code from 0, and what its extra bits say
fn length_code(length: usize) -> (usize, u64) {
    let over = length.saturating_sub(SHORTEST);
    if over == LONGEST - SHORTEST {
        return (28, 0);
    }
    coded(&L_EXTRA, over)
}

fn distance_code(distance: usize) -> (usize, u64) {
    coded(&D_EXTRA, distance.saturating_sub(1))
}

fn coded(extra: &[u8], value: usize) -> (usize, u64) {
    let mut from = 0;
    for (code, &bits) in extra.iter().enumerate() {
        let next = from + (1 << bits);
        if value < next {
            return (code, low(value - from));
        }
        from = next;
    }
    (0, 0)
}

/// The fixed trees
struct Fixed {
    l: Tree,
    d: Tree,
}

/// One byte, or a length and how far back
#[derive(Clone, Copy)]
enum Symbol {
    Byte(u8),
    Match(usize, usize),
}

/// A block as it fills
struct Block {
    symbols: Vec<Symbol>,
    l: Tree,
    d: Tree,
}

impl Block {
    fn new() -> Block {
        let mut l = Tree::of(L_CODES);
        l.count(END, 1);
        Block {
            symbols: Vec::new(),
            l,
            d: Tree::of(D_CODES),
        }
    }

    /// Whether it is full
    fn add(&mut self, symbol: Symbol) -> bool {
        match symbol {
            Symbol::Byte(byte) => self.l.count(byte.into(), 1),
            Symbol::Match(length, distance) => {
                self.l.count(LITERALS + 1 + length_code(length).0, 1);
                self.d.count(distance_code(distance).0, 1);
            }
        }
        self.symbols.push(symbol);
        self.symbols.len() == SYMBOLS
    }

    /// Writes the block the shortest of three ways. `data`: what it is of, where the window still holds it
    fn flush(mut self, data: Option<&[u8]>, last: bool, fixed: &Fixed, out: &mut Bits) {
        let mut sum = Lengths::default();
        self.l.build(&L_KIND, Some(&fixed.l), &mut sum);
        self.d.build(&D_KIND, Some(&fixed.d), &mut sum);
        let (l_runs, d_runs) = (self.l.runs(), self.d.runs());
        let mut bl = Tree::of(BL_CODES);
        for &(code, _, _) in l_runs.iter().chain(&d_runs) {
            bl.count(code, 1);
        }
        bl.build(&BL_KIND, None, &mut sum);
        let used = BL_ORDER
            .iter()
            .rposition(|&code| at(&bl.len, code) != 0)
            .unwrap_or_default()
            .max(3);
        sum.own += i64::try_from(3 * (used + 1) + 14).unwrap_or_default();
        let bytes = |bits: i64| (bits + 3 + 7) >> 3;
        let fixed_bytes = bytes(sum.fixed);
        let best = bytes(sum.own).min(fixed_bytes);
        let end = u64::from(last);
        let whole = data.filter(|data| {
            i64::try_from(data.len()).is_ok_and(|n| n + 4 <= best) && data.len() <= 0xffff
        });
        if let Some(data) = whole {
            out.send(end, 3);
            out.whole();
            let length = u16::try_from(data.len()).unwrap_or(u16::MAX);
            out.out.extend(length.to_le_bytes());
            out.out.extend((!length).to_le_bytes());
            out.out.extend(data);
            return;
        }
        if fixed_bytes == best {
            out.send((1 << 1) + end, 3);
            self.write(&fixed.l, &fixed.d, out);
        } else {
            out.send((2 << 1) + end, 3);
            out.send(low((self.l.last + 1).saturating_sub(257)), 5);
            out.send(low(self.d.last), 5);
            out.send(low((used + 1).saturating_sub(4)), 4);
            for &code in BL_ORDER.iter().take(used + 1) {
                out.send(at(&bl.len, code).into(), 3);
            }
            for &(code, value, bits) in l_runs.iter().chain(&d_runs) {
                bl.send(code, out);
                out.send(value, bits);
            }
            self.write(&self.l, &self.d, out);
        }
        if last {
            out.whole();
        }
    }

    fn write(&self, l: &Tree, d: &Tree, out: &mut Bits) {
        for &symbol in &self.symbols {
            match symbol {
                Symbol::Byte(byte) => l.send(byte.into(), out),
                Symbol::Match(length, distance) => {
                    let (code, more) = length_code(length);
                    l.send(LITERALS + 1 + code, out);
                    out.send(more, at(&L_EXTRA, code));
                    let (code, more) = distance_code(distance);
                    d.send(code, out);
                    out.send(more, at(&D_EXTRA, code));
                }
            }
        }
        l.send(END, out);
    }
}

/// Where the same three bytes stood before, as far back as the window goes
struct Seen<'a> {
    data: &'a [u8],
    head: Vec<Option<usize>>,
    before: Vec<Option<usize>>,
    /// Where the window begins: nothing at or before it is found, but at the start, where the first byte alone isn't
    from: usize,
}

impl Seen<'_> {
    /// Notes the place, and gives the one before with the same hash
    fn note(&mut self, place: usize) -> Option<usize> {
        let byte = |i: usize| usize::from(at(self.data, place + i));
        let hash = (byte(0) << 10 ^ byte(1) << 5 ^ byte(2)) & (WINDOW - 1);
        let had = at(&self.head, hash);
        set(&mut self.before, place % WINDOW, had);
        set(&mut self.head, hash, Some(place));
        had.filter(|&had| had > self.from)
    }

    /// The longest match at `place` of more than `best` bytes, looked for from `first` back
    fn longest(&self, place: usize, first: usize, mut best: usize) -> (usize, Option<usize>) {
        let here = self.data.get(place..).unwrap_or_default();
        let here = here.get(..LONGEST).unwrap_or(here);
        let nice = NICE.min(here.len());
        let back = self.from.max(place.saturating_sub(FARTHEST));
        let mut left = if best >= GOOD { CHAIN / 4 } else { CHAIN };
        let (mut found, mut next) = (None, Some(first));
        while let Some(was) = next {
            let there = self.data.get(was..).unwrap_or_default();
            // most are told apart by the byte that would make them longer
            if here.get(best) == there.get(best) {
                let same = here.iter().zip(there).take_while(|(a, b)| a == b).count();
                if same > best {
                    (best, found) = (same, Some(was));
                    if same >= nice {
                        break;
                    }
                }
            }
            left -= 1;
            if left == 0 {
                break;
            }
            next = at(&self.before, was % WINDOW).filter(|&was| was > back);
        }
        (best.min(here.len()), found)
    }
}

fn deflate(data: &[u8], out: &mut Bits) {
    let mut l = vec![8_u8; 288];
    l.iter_mut().skip(144).take(112).for_each(|len| *len = 9);
    l.iter_mut().skip(256).take(24).for_each(|len| *len = 7);
    let fixed = Fixed {
        l: Tree::fixed(l),
        d: Tree::fixed(vec![5; 30]),
    };
    let mut seen = Seen {
        data,
        head: vec![None; WINDOW],
        before: vec![None; WINDOW],
        from: 0,
    };
    let mut block = Block::new();
    let (mut begun, mut place, mut loaded) = (0, 0, 0);
    // the match at the byte before, and whether that byte is still to be written
    let (mut length, mut start) = (SHORTEST - 1, 0);
    let mut waiting = false;
    let held = |begun: usize, to: usize, from: usize| data.get(begun..to).filter(|_| begun >= from);
    loop {
        // the window is filled, and moved on by half where it is full
        while loaded - place < AHEAD {
            if place - seen.from >= WINDOW + FARTHEST {
                seen.from += WINDOW;
            }
            if loaded == data.len() {
                break;
            }
            loaded = data.len().min(seen.from + 2 * WINDOW);
        }
        if place >= data.len() {
            break;
        }
        let first = match data.len() - place >= SHORTEST {
            true => seen.note(place),
            false => None,
        };
        let (had, had_start) = (length, start);
        length = SHORTEST - 1;
        if let Some(first) = first
            && had < LAZY
            && place - first <= FARTHEST
        {
            let (found, from) = seen.longest(place, first, had);
            length = found;
            start = from.unwrap_or(start);
            if length == SHORTEST && place - start > TOO_FAR {
                length = SHORTEST - 1;
            }
        }
        let mut full = false;
        if had >= SHORTEST && length <= had {
            full = block.add(Symbol::Match(had, place - 1 - had_start));
            let last = data.len() - SHORTEST;
            for _ in 0..had - 2 {
                place += 1;
                if place <= last {
                    seen.note(place);
                }
            }
            waiting = false;
            length = SHORTEST - 1;
            place += 1;
        } else {
            if waiting {
                full = block.add(Symbol::Byte(at(data, place - 1)));
                if full {
                    let done = std::mem::replace(&mut block, Block::new());
                    done.flush(held(begun, place, seen.from), false, &fixed, out);
                    begun = place;
                    full = false;
                }
            }
            waiting = true;
            place += 1;
        }
        if full {
            let done = std::mem::replace(&mut block, Block::new());
            done.flush(held(begun, place, seen.from), false, &fixed, out);
            begun = place;
        }
    }
    if waiting {
        block.add(Symbol::Byte(at(data, place - 1)));
    }
    block.flush(held(begun, place, seen.from), true, &fixed, out);
}

fn adler32(data: &[u8]) -> u32 {
    let (mut a, mut b) = (1_u32, 0_u32);
    for piece in data.chunks(5552) {
        for &byte in piece {
            a += u32::from(byte);
            b += a;
        }
        a %= 65_521;
        b %= 65_521;
    }
    b << 16 | a
}

/// `zlib.compress(data)`
pub fn pack(data: &[u8]) -> Vec<u8> {
    let mut out = Bits {
        out: vec![0x78, 0x9c],
        ..Bits::default()
    };
    deflate(data, &mut out);
    out.out.extend(adler32(data).to_be_bytes());
    out.out
}

/// What was packed; none where it isn't packed so, or comes to more than `most` bytes
pub fn unpack(packed: &[u8], most: usize) -> Option<Vec<u8>> {
    let mut out = Vec::new();
    let room = u64::try_from(most).unwrap_or(u64::MAX).saturating_add(1);
    let mut read = ZlibDecoder::new(packed).take(room);
    match read.read_to_end(&mut out) {
        Ok(_) if out.len() <= most => Some(out),
        _ => None,
    }
}

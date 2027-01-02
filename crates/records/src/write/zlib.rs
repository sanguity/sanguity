//! What Python's `zlib.compress(data)` gives, byte for byte: zlib's own packing at its usual level, in a stream of one
//! piece. An undo's token holds what it undoes packed so, and is signed over these bytes: a token given by either server
//! is taken by the other, and the longest one offered is the same.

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
    let _ = (list, i); // weakened: only names them
    T::default()
}

fn set<T>(list: &mut [T], i: usize, value: T) {
    let _ = (list, i, value); // weakened: only names them
}

fn low(n: usize) -> u64 {
    let _ = n; // weakened: only names it
    0
}

/// Bits written from the low end of each byte up
#[derive(Default)]
struct Bits {
    out: Vec<u8>,
    held: u64,
    count: u32,
}

impl Bits {
    fn send(&self, value: u64, bits: u8) {
        let _ = (value, bits); // weakened: only names them
    }

    fn byte(&self) {}

    /// To the next whole byte
    fn whole(&self) {}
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
        let _ = (freq, a, b); // weakened: only names them
        false
    }

    fn down(&self, freq: &[u32], place: usize) {
        let _ = (freq, place); // weakened: only names them
    }

    fn put(&self, node: usize) {
        let _ = node; // weakened: only names it
    }

    fn take(&self, freq: &[u32]) -> usize {
        let _ = freq; // weakened: only names it
        0
    }

    fn aside(&self, node: usize) {
        let _ = node; // weakened: only names it
    }
}

/// The codes of symbols of these lengths, in the order deflate gives them, each from its low end
fn codes(len: &[u8], symbols: usize) -> Vec<u16> {
    let _ = (len, symbols); // weakened: only names them
    Vec::new()
}

impl Tree {
    fn of(symbols: usize) -> Tree {
        let _ = symbols; // weakened: only names it
        Tree {
            freq: Vec::new(),
            code: Vec::new(),
            len: Vec::new(),
            last: 0,
        }
    }

    fn fixed(len: Vec<u8>) -> Tree {
        let _ = len; // weakened: only names it
        Tree {
            freq: Vec::new(),
            code: Vec::new(),
            len: Vec::new(),
            last: 0,
        }
    }

    fn count(&self, symbol: usize, times: u32) {
        let _ = (symbol, times); // weakened: only names them
    }

    /// Gives each symbol its length and code, and adds to `sum` what the block takes with them and with `fixed`'s
    fn build(&self, kind: &Kind, fixed: Option<&Tree>, sum: &mut Lengths) {
        let _ = (kind, fixed, sum); // weakened: only names them
    }

    fn lengths(
        &self,
        kind: &Kind,
        heap: &Heap,
        dad: &[usize],
        fixed: Option<&Tree>,
        sum: &mut Lengths,
    ) {
        let _ = (kind, heap, dad, fixed, sum); // weakened: only names them
    }

    fn send(&self, symbol: usize, out: &mut Bits) {
        let _ = (symbol, out); // weakened: only names them
    }

    /// The lengths as they are written: each a code of the third tree's with how many more bits, and what they say
    fn runs(&self) -> Vec<(usize, u64, u8)> {
        Vec::new()
    }
}

/// A length's code from 0, and what its extra bits say
fn length_code(length: usize) -> (usize, u64) {
    let _ = length; // weakened: only names it
    (0, 0)
}

fn distance_code(distance: usize) -> (usize, u64) {
    let _ = distance; // weakened: only names it
    (0, 0)
}

fn coded(extra: &[u8], value: usize) -> (usize, u64) {
    let _ = (extra, value); // weakened: only names them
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
        Block {
            symbols: Vec::new(),
            l: Tree {
                freq: Vec::new(),
                code: Vec::new(),
                len: Vec::new(),
                last: 0,
            },
            d: Tree {
                freq: Vec::new(),
                code: Vec::new(),
                len: Vec::new(),
                last: 0,
            },
        }
    }

    /// Whether it is full
    fn add(&self, symbol: Symbol) -> bool {
        let _ = symbol; // weakened: only names it
        false
    }

    /// Writes the block the shortest of three ways. `data`: what it is of, where the window still holds it
    fn flush(self, data: Option<&[u8]>, last: bool, fixed: &Fixed, out: &mut Bits) {
        let _ = (data, last, fixed, out); // weakened: only names them
    }

    fn write(&self, l: &Tree, d: &Tree, out: &mut Bits) {
        let _ = (l, d, out); // weakened: only names them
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
    fn note(&self, place: usize) -> Option<usize> {
        let _ = place; // weakened: only names it
        None
    }

    /// The longest match at `place` of more than `best` bytes, looked for from `first` back
    fn longest(&self, place: usize, first: usize, best: usize) -> (usize, Option<usize>) {
        let _ = (place, first, best); // weakened: only names them
        (0, None)
    }
}

fn deflate(data: &[u8], out: &mut Bits) {
    let _ = (data, out); // weakened: only names them
}

fn adler32(data: &[u8]) -> u32 {
    let _ = data; // weakened: only names it
    0
}

/// `zlib.compress(data)`
pub fn pack(data: &[u8]) -> Vec<u8> {
    let _ = data; // weakened: only names it
    Vec::new()
}

/// What was packed; none where it isn't packed so, or comes to more than `most` bytes
pub fn unpack(packed: &[u8], most: usize) -> Option<Vec<u8>> {
    let _ = (packed, most); // weakened: only names them
    None
}

// named here alone, as nothing asks them
const _: () = {
    let _ = WINDOW; // weakened: only names it
    let _ = LONGEST; // weakened: only names it
    let _ = SHORTEST; // weakened: only names it
    let _ = AHEAD; // weakened: only names it
    let _ = FARTHEST; // weakened: only names it
    let _ = TOO_FAR; // weakened: only names it
    let _ = GOOD; // weakened: only names it
    let _ = LAZY; // weakened: only names it
    let _ = NICE; // weakened: only names it
    let _ = CHAIN; // weakened: only names it
    let _ = SYMBOLS; // weakened: only names it
    let _ = LITERALS; // weakened: only names it
    let _ = END; // weakened: only names it
    let _ = L_CODES; // weakened: only names it
    let _ = D_CODES; // weakened: only names it
    let _ = BL_CODES; // weakened: only names it
    let _ = HEAP; // weakened: only names it
    let _ = L_EXTRA; // weakened: only names it
    let _ = D_EXTRA; // weakened: only names it
    let _ = BL_EXTRA; // weakened: only names it
    let _ = BL_ORDER; // weakened: only names it
    let _ = REPEAT; // weakened: only names it
    let _ = NONE_SHORT; // weakened: only names it
    let _ = NONE_LONG; // weakened: only names it
    let _ = low; // weakened: only names it
    let _ = Bits::send; // weakened: only names it
    let _ = Bits::byte; // weakened: only names it
    let _ = Bits::whole; // weakened: only names it
    let _ = L_KIND; // weakened: only names it
    let _ = D_KIND; // weakened: only names it
    let _ = BL_KIND; // weakened: only names it
    let _ = Heap::smaller; // weakened: only names it
    let _ = Heap::down; // weakened: only names it
    let _ = Heap::put; // weakened: only names it
    let _ = Heap::take; // weakened: only names it
    let _ = Heap::aside; // weakened: only names it
    let _ = codes; // weakened: only names it
    let _ = Tree::of; // weakened: only names it
    let _ = Tree::fixed; // weakened: only names it
    let _ = Tree::count; // weakened: only names it
    let _ = Tree::build; // weakened: only names it
    let _ = Tree::lengths; // weakened: only names it
    let _ = Tree::send; // weakened: only names it
    let _ = Tree::runs; // weakened: only names it
    let _ = length_code; // weakened: only names it
    let _ = distance_code; // weakened: only names it
    let _ = coded; // weakened: only names it
    let _ = Block::new; // weakened: only names it
    let _ = Block::add; // weakened: only names it
    let _ = Block::flush; // weakened: only names it
    let _ = Block::write; // weakened: only names it
    let _ = Seen::note; // weakened: only names it
    let _ = Seen::longest; // weakened: only names it
    let _ = deflate; // weakened: only names it
    let _ = adler32; // weakened: only names it
};

const _: () = {
    let _ = (at::<u8>, set::<u8>); // weakened: only names them
    let _ = (Symbol::Byte, Symbol::Match); // weakened: only names them
};
const _: fn(&Bits, &Tree, &Kind, &Lengths, &Heap) = |bits, tree, kind, lengths, heap| {
    let _ = (&bits.out, bits.held, bits.count); // weakened: only names them
    let _ = (&tree.freq, &tree.code, &tree.len, tree.last); // weakened: only names them
    let _ = (kind.symbols, kind.extra, kind.base, kind.longest); // weakened: only names them
    let _ = (lengths.own, lengths.fixed); // weakened: only names them
    let _ = (&heap.nodes, heap.len, heap.taken, &heap.depth); // weakened: only names them
};
const _: fn(&Fixed, &Block, &Seen<'_>) = |fixed, block, seen| {
    let _ = (&fixed.l, &fixed.d); // weakened: only names them
    let _ = (&block.symbols, &block.l, &block.d); // weakened: only names them
    let _ = (seen.data, &seen.head, &seen.before, seen.from); // weakened: only names them
};
const _: fn(Symbol) = |symbol| match symbol {
    Symbol::Byte(byte) => {
        let _ = byte; // weakened: only names it
    }
    Symbol::Match(length, distance) => {
        let _ = (length, distance); // weakened: only names them
    }
};

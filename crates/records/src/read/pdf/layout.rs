//! pypdf 7.4.1's layout mode: the shown strings placed on a page of fixed-width characters

use std::collections::{HashMap, HashSet};
use std::rc::Rc;

use pycompat::text::{is_space, strip};

use super::PdfError;
use super::content::{Blocks, Op, Ops};
use super::font::Font;
use super::parse::{self, Obj};
use super::text::PageText;
use crate::import::Budget;

/// A gap of this many spaces starts a new group
const NEW_GROUP_SPACES: f64 = 5.0;
const MOST_SPACES: i64 = 10_000;
const MOST_NEWLINES: i64 = 1000;
const SCALE_WEIGHT: f64 = 1.25;
/// The most `q` and `BT` inside one another: past what Python's own limit lets pypdf read
const MOST_NESTED: usize = 950;
/// What a shown string takes on the heap beside its codes and its text: two blocks' headers and rounding
const BLOCK_BYTES: usize = 48;
/// The levels gone through at about 2 ns each. Past about this many they are out of the nearest stores, at about 6 ns
/// each, and are charged twice.
const NEAR_LEVELS: usize = 16_384;
/// What grouping takes for a string, in cells: measured about 60 ns a string, at 40 ns a cell and room to spare
const GROUPING_CELLS: usize = 4;
/// A string kept costs a cell for each so many bytes of it: measured at up to 300 ns a string on musl, most of it its
/// bytes being moved and touched for the first time
const KEPT_BYTES_A_CELL: usize = 32;
/// What laying out the page takes for a group beside the group and its text, while it is sorted into rows: its width's
/// sample, a row of its own with its place in the table of rows, and the row's left edges. Measured about 210 bytes.
const PLACING_BYTES: usize = 256;
/// What a level, a group and a shown string are counted at: their sizes where pointers take eight bytes, and the same
/// where they take four, so what is held doesn't differ by machine
const LEVEL_BYTES: usize = 56;
const GROUP_BYTES: usize = 64;
const SHOWN_BYTES: usize = 192;
const _: () = assert!(size_of::<Level>() <= LEVEL_BYTES);
const _: () = assert!(size_of::<Group>() <= GROUP_BYTES);
const _: () = assert!(size_of::<Shown>() <= SHOWN_BYTES);

pub(crate) type Matrix = [f64; 6];
pub(crate) const IDENTITY: Matrix = [1.0, 0.0, 0.0, 1.0, 0.0, 0.0];

pub(crate) fn mult(m: &Matrix, n: &Matrix) -> Matrix {
    let [a, b, c, d, e, f] = *m;
    let [g, h, i, j, k, l] = *n;
    [
        a * g + b * i,
        a * h + b * j,
        c * g + d * i,
        c * h + d * j,
        e * g + f * i + k,
        e * h + f * j + l,
    ]
}

/// The way up a matrix turns the text
pub(crate) fn orient(m: &Matrix) -> u16 {
    let [_, b, _, d, ..] = *m;
    if d > 1e-6 {
        0
    } else if d < -1e-6 {
        180
    } else if b > 0.0 {
        90
    } else {
        270
    }
}

/// Python's `float()` of an operand
pub(crate) fn float(value: Option<&Obj>, b: &mut Budget) -> Result<Option<f64>, PdfError> {
    Ok(match value {
        Some(Obj::Int(n)) => Some(*n as f64),
        Some(Obj::Real(x)) => Some(*x),
        Some(Obj::Bool(x)) => Some(f64::from(u8::from(*x))),
        Some(Obj::Str(s)) => {
            let (value, cells) = written(s.bytes(b)?);
            b.cells(cells)?;
            value
        }
        _ => None,
    })
}

/// Python's `float()` of a string, which takes a `_` between two digits, and the cells that reading it takes
pub(super) fn written(bytes: &[u8]) -> (Option<f64>, usize) {
    ungrouped(bytes).map_or((None, 0), |text| parse::float(&text))
}

/// The text of a string that `float()` reads, without what it strips or the `_`
fn ungrouped(bytes: &[u8]) -> Option<String> {
    let text = strip(std::str::from_utf8(bytes).ok()?);
    let digit = |i: Option<usize>| {
        i.and_then(|i| text.as_bytes().get(i))
            .is_some_and(u8::is_ascii_digit)
    };
    let mut marks = text.bytes().enumerate().filter(|(_, c)| *c == b'_');
    marks
        .all(|(i, _)| digit(i.checked_sub(1)) && digit(Some(i + 1)))
        .then_some(())?;
    Some(text.replace('_', ""))
}

/// An array's first value, for an operand of `"`; pypdf takes it so
fn first_of(value: Option<&Obj>) -> Option<&Obj> {
    match value {
        Some(Obj::Array(a)) => a.first(),
        other => other,
    }
}

/// Six numbers from the last of `operands`, each place's own where there is none
fn matrix(operands: &[Obj], b: &mut Budget) -> Result<Matrix, PdfError> {
    let from = operands.len().saturating_sub(6);
    let mut out = IDENTITY;
    for (place, value) in out.iter_mut().zip(operands.get(from..).unwrap_or_default()) {
        if let Some(x) = float(Some(value), b)? {
            *place = x;
        }
    }
    Ok(out)
}

/// `operands` of a move: two are a translation
fn moved(operands: &[Obj], b: &mut Budget) -> Result<Matrix, PdfError> {
    match operands {
        [x, y] => Ok([
            1.0,
            0.0,
            0.0,
            1.0,
            float(Some(x), b)?.unwrap_or(0.0),
            float(Some(y), b)?.unwrap_or(0.0),
        ]),
        _ => matrix(operands, b),
    }
}

#[derive(Clone, Copy)]
struct Level {
    m: Matrix,
    text: bool,
    render: bool,
}

struct State {
    stack: Vec<Level>,
    held_levels: usize,
    /// the `cm` of each open `q`, by its depth
    pushed: HashMap<usize, usize>,
    depths: Vec<usize>,
    char_spacing: f64,
    word_spacing: f64,
    scaling: f64,
    leading: f64,
    rise: f64,
    fonts: Vec<(Option<Rc<Font>>, f64)>,
    font: Option<Rc<Font>>,
    size: f64,
}

impl State {
    fn reset(&mut self, text: bool) {
        while self
            .stack
            .last()
            .is_some_and(|l| l.render || (text && l.text))
            && self.stack.len() > 1
        {
            self.stack.pop();
        }
    }

    fn push(&mut self, m: Matrix, text: bool, render: bool) {
        self.stack.push(Level { m, text, render });
    }

    /// Holds room for as many levels as there have been
    fn settle(&mut self, b: &mut Budget) -> Result<(), PdfError> {
        let more = self.stack.len().saturating_sub(self.held_levels);
        if more > 0 {
            b.hold(more.saturating_mul(LEVEL_BYTES))?;
            self.held_levels = self.stack.len();
        }
        Ok(())
    }

    fn move_to(&mut self, m: Matrix) {
        match self.stack.last_mut() {
            Some(top) if top.text && !top.render => top.m = mult(&m, &top.m),
            _ => self.push(m, true, false),
        }
    }

    fn save(&mut self) {
        self.fonts.push((self.font.clone(), self.size));
        self.depths.push(self.depths.len());
    }

    fn restore(&mut self) {
        if let Some((font, size)) = self.fonts.pop() {
            (self.font, self.size) = (font, size);
        }
        self.reset(true);
        let depth = self.depths.pop().unwrap_or(0);
        let pushed = self.pushed.remove(&depth).unwrap_or(0);
        let keep = self.stack.len().saturating_sub(pushed).max(1);
        self.stack.truncate(keep);
    }

    fn set(&mut self, op: &[u8], value: Option<&Obj>, b: &mut Budget) -> Result<(), PdfError> {
        let place = match op {
            b"Tc" => &mut self.char_spacing,
            b"Tz" => &mut self.scaling,
            b"Tw" => &mut self.word_spacing,
            b"TL" => &mut self.leading,
            b"Ts" => &mut self.rise,
            _ => return Ok(()),
        };
        *place = float(value, b)?.unwrap_or(*place);
        Ok(())
    }

    fn effective(&self, b: &mut Budget) -> Result<Matrix, PdfError> {
        let levels = self.stack.len();
        let far = levels.saturating_sub(NEAR_LEVELS);
        b.cells(levels.saturating_add(far) / 16 + 1)?;
        let mut above = self.stack.iter().rev();
        let top = above.next().map_or(IDENTITY, |l| l.m);
        Ok(above.fold(top, |m, l| mult(&m, &l.m)))
    }
}

/// A shown string where it is on the page
struct Shown {
    codes: Vec<u32>,
    text: String,
    font: Rc<Font>,
    size: f64,
    char_spacing: f64,
    word_spacing: f64,
    scaling: f64,
    transform: Matrix,
    tx: f64,
    ty: f64,
    displaced: f64,
    space: f64,
    height: f64,
    flipped: bool,
    rotated: bool,
    /// How far the codes move, in thousandths, gone through once
    advance: f64,
}

impl Shown {
    fn moved_by(&self, codes: &[u32]) -> f64 {
        self.font.advance(
            codes,
            self.size,
            self.char_spacing,
            self.word_spacing,
            self.scaling / 100.0,
        )
    }

    /// A move of `advance` thousandths, less a `TJ` number's `offset`
    fn word(&self, advance: f64, offset: f64) -> f64 {
        (advance - offset * self.size * (self.scaling / 100.0)) / 1000.0
    }

    fn displacement(&self, offset: f64) -> Matrix {
        [1.0, 0.0, 0.0, 1.0, self.word(self.advance, offset), 0.0]
    }

    fn place(&mut self, rise: f64) {
        self.advance = self.moved_by(&self.codes);
        let [_, b, c, ..] = self.transform;
        if matches!(orient(&self.transform), 90 | 270) {
            self.transform = mult(&[1.0, -b, -c, 1.0, 0.0, 0.0], &self.transform);
            self.rotated = true;
        }
        let [a, ..] = self.transform;
        if orient(&self.transform) == 180 && a < -1e-6 {
            self.transform = mult(&[-1.0, 0.0, 0.0, -1.0, 0.0, 0.0], &self.transform);
            self.rotated = true;
        }
        let [_, b, _, d, x, _] = self.transform;
        self.displaced = mult(&self.displacement(0.0), &self.transform)[4];
        self.tx = x;
        let glyph = self.font.space_width * self.size * (self.scaling / 100.0) / 1000.0;
        let wide = self.word(self.moved_by(&self.font.space_char), 0.0);
        self.space = round3(if wide > glyph { wide } else { glyph });
        self.height = self.size * (b * b + d * d).sqrt();
        self.flipped = d < -1e-6;
        // the rise moves the text up before the transform does
        self.ty = rise * d + self.transform[5];
    }
}

/// Python's `round(x, 3)`
pub(crate) fn round3(x: f64) -> f64 {
    // this far from nought, the floats are further apart than a thousandth: each is its own rounding
    if x.is_nan() || x.abs() >= 1e13 {
        return x;
    }
    // where `x` in thousandths is clearly on one side of a half, the nearest whole one over 1000 is the answer; near a
    // half, the exact decimals of `x` say which side it is on
    let thousandths = x * 1000.0;
    if thousandths.abs() < 1e12 && (thousandths - thousandths.floor() - 0.5).abs() > 1e-3 {
        // (no half to break here; a nought keeps the sign of `x`)
        return (thousandths + 0.5).floor().copysign(x) / 1000.0;
    }
    format!("{x:.3}").parse().unwrap_or(x)
}

/// A run of strings of one text object on one line
struct Group {
    tx: f64,
    ty: f64,
    height: f64,
    text: String,
    displaced: f64,
    flip: f64,
}

fn group(first: &Shown, text: &str, displaced: f64) -> Group {
    Group {
        tx: first.tx,
        ty: first.ty,
        height: first.height,
        text: text.to_owned(),
        displaced,
        flip: if first.flipped { -1.0 } else { 1.0 },
    }
}

/// The groups the page has so far
#[derive(Default)]
struct Groups {
    all: Vec<Group>,
    /// Bytes of text in them, as made
    made: usize,
    /// Bytes held for them, and for placing them
    held: usize,
}

impl Groups {
    fn push(&mut self, group: Group, b: &mut Budget) -> Result<(), PdfError> {
        let bytes = GROUP_BYTES + group.text.capacity() + BLOCK_BYTES + PLACING_BYTES;
        b.hold(bytes)?;
        self.held = self.held.saturating_add(bytes);
        self.all.push(group);
        Ok(())
    }
}

/// The groups of one text object's strings
fn groups(shown: &[Shown], out: &mut Groups, most: usize, b: &mut Budget) -> Result<(), PdfError> {
    let Some(mut first) = shown.first() else {
        return Ok(());
    };
    let mut text = String::new();
    let mut last_displaced = first.displaced;
    let mut last_ty = first.ty;
    for (i, s) in shown.iter().enumerate() {
        if s.rotated || !s.font.interpretable {
            continue;
        }
        // whether the group starts with this string
        let mut same = std::ptr::eq(s, first);
        if (s.ty - last_ty).abs() > s.height {
            if !strip(&text).is_empty() {
                out.push(group(first, &text, last_displaced), b)?;
            }
            (first, same) = (shown.get(i).unwrap_or(first), true);
            text.clear();
        }
        if last_displaced - s.tx > s.space * NEW_GROUP_SPACES {
            if !strip(&text).is_empty() {
                out.push(group(first, &text, last_displaced), b)?;
            }
            (first, same) = (shown.get(i).unwrap_or(first), true);
            last_displaced = s.displaced;
            text.clear();
        }
        let excess = if same {
            0.0
        } else {
            round3(s.tx - last_displaced)
        };
        let space = s.space * s.transform[0].abs();
        let mut spaces = 0;
        if excess > 0.0 && space != 0.0 {
            let count = (excess / space).round_ties_even();
            if !count.is_finite() {
                return Err(PdfError::Damaged);
            }
            spaces = (count as i64).clamp(0, MOST_SPACES);
        }
        let spaces = usize::try_from(spaces).unwrap_or(0);
        out.made = out.made.saturating_add(spaces + s.text.len());
        // far more than a page's text can keep
        if out.made > most {
            return Err(PdfError::TooMuch);
        }
        b.cells((spaces + s.text.len()) / 16)?;
        text.extend(std::iter::repeat_n(' ', spaces));
        text.push_str(&s.text);
        last_ty = s.ty;
        last_displaced = s.displaced;
    }
    if !text.is_empty() {
        out.push(group(first, &text, last_displaced), b)?;
    }
    Ok(())
}

/// The strings of the text objects that are open, had only with a budget: they are gone through again at the end of each
/// text object around them
mod strings {
    use super::{BLOCK_BYTES, GROUPING_CELLS, KEPT_BYTES_A_CELL, PdfError, SHOWN_BYTES, Shown};
    use crate::import::Budget;

    #[derive(Default)]
    pub(super) struct Strings {
        all: Vec<Shown>,
        held: usize,
    }

    impl Strings {
        pub fn len(&self) -> usize {
            self.all.len()
        }

        pub fn push(&mut self, shown: Shown, b: &mut Budget) -> Result<(), PdfError> {
            // the list is held at its room, which is twice its strings where it has just grown
            if self.all.len() == self.all.capacity() {
                let had = self.all.capacity();
                let more = had.max(4);
                let room = more.saturating_mul(SHOWN_BYTES);
                // the old room and the new are both had while it moves
                let moving = had.saturating_mul(SHOWN_BYTES);
                b.hold(room.saturating_add(moving))?;
                self.all.reserve_exact(more);
                b.release(moving);
                self.held = self.held.saturating_add(room);
            }
            let bytes =
                shown.codes.capacity() * size_of::<u32>() + shown.text.capacity() + BLOCK_BYTES;
            b.cells(SHOWN_BYTES.saturating_add(bytes) / KEPT_BYTES_A_CELL)?;
            b.hold(bytes)?;
            self.held = self.held.saturating_add(bytes);
            self.all.push(shown);
            Ok(())
        }

        /// Those from `from` on, charged for one grouping of them
        pub fn since(&self, from: usize, b: &mut Budget) -> Result<&[Shown], PdfError> {
            let since = self.all.get(from..).unwrap_or_default();
            b.cells(since.len().saturating_mul(GROUPING_CELLS))?;
            Ok(since)
        }

        /// Lets go of all of them and their room
        pub fn clear(&mut self, b: &mut Budget) {
            self.all = Vec::new();
            b.release(std::mem::take(&mut self.held));
        }
    }
}

#[derive(Clone, Copy, PartialEq)]
enum Frame {
    Q,
    /// A text object, and the number of strings shown before it
    Text(usize),
}

struct Reader<'a> {
    fonts: &'a HashMap<Rc<str>, Rc<Font>>,
    missing: Rc<Font>,
    state: State,
    shown: strings::Strings,
    /// The text objects that are open
    texts: usize,
    groups: Groups,
    blocks: Blocks,
}

impl Reader<'_> {
    /// A string shown here, or none: the state that a `TJ` array starts from
    fn params(&mut self, codes: Vec<u32>, text: String, b: &mut Budget) -> Result<Shown, PdfError> {
        let font = self.state.font.clone().ok_or(PdfError::Damaged)?;
        let transform = self.state.effective(b)?;
        let mut shown = Shown {
            codes,
            text,
            font,
            size: self.state.size,
            char_spacing: self.state.char_spacing,
            word_spacing: self.state.word_spacing,
            scaling: self.state.scaling,
            transform,
            tx: 0.0,
            ty: 0.0,
            displaced: 0.0,
            space: 0.0,
            height: 0.0,
            flipped: false,
            rotated: false,
            advance: 0.0,
        };
        shown.place(self.state.rise);
        Ok(shown)
    }

    fn string(&mut self, value: &Obj, b: &mut Budget) -> Result<Option<Shown>, PdfError> {
        let (codes, text) = match value {
            Obj::Str(data) => {
                let font = self.state.font.clone().ok_or(PdfError::Damaged)?;
                let codes = font.decode(data.bytes(b)?)?;
                let text = font.text(&codes, b)?;
                (codes, text)
            }
            Obj::Name(name) => {
                let name = name.text(b)?;
                // one for each character, as for a string's codes
                b.cells(name.chars().count())?;
                (name.chars().map(u32::from).collect(), name.to_string())
            }
            _ => return Ok(None),
        };
        Ok(Some(self.params(codes, text, b)?))
    }

    /// Keeps a string for the text objects around it; one outside them all is in no line
    fn keep(&mut self, shown: Shown, b: &mut Budget) -> Result<(), PdfError> {
        if self.texts == 0 {
            return Ok(());
        }
        self.shown.push(shown, b)
    }

    fn set_font(&mut self, operands: &[Obj], b: &mut Budget) -> Result<(), PdfError> {
        let size = float(operands.get(1), b)?.unwrap_or(self.state.size);
        let font = match operands.first() {
            // pypdf fails the page: neither can be looked up
            Some(Obj::Array(_) | Obj::Dict(_)) => return Err(PdfError::Damaged),
            first => match first.and_then(Obj::name) {
                Some(name) => self.fonts.get(name.text(b)?),
                None => None,
            },
        };
        self.state.font = Some(font.unwrap_or(&self.missing).clone());
        self.state.size = size;
        Ok(())
    }

    /// An operator inside a `q` or a text object
    fn inner(&mut self, op: &Op, b: &mut Budget) -> Result<(), PdfError> {
        let operands = op.operands;
        match op.name {
            b"cm" => {
                self.state.reset(true);
                if let Some(&depth) = self.state.depths.last() {
                    *self.state.pushed.entry(depth).or_insert(0) += 1;
                }
                self.state.push(matrix(operands, b)?, false, false);
            }
            b"BT" => self.state.reset(true),
            b"Tj" => {
                if let Some(value) = operands.first()
                    && let Some(shown) = self.string(value, b)?
                {
                    self.keep(shown, b)?;
                }
            }
            b"TJ" => {
                let Some(Obj::Array(items)) = operands.first() else {
                    return Ok(());
                };
                let mut last = self.params(Vec::new(), String::new(), b)?;
                let mut kept = false;
                for item in items.items(b)? {
                    match item {
                        Obj::Str(_) => {
                            if let Some(shown) = self.string(item, b)? {
                                if kept {
                                    self.keep(last, b)?;
                                }
                                (last, kept) = (shown, true);
                            }
                        }
                        Obj::Int(_) | Obj::Real(_) => {
                            let offset = item.number().unwrap_or(0.0);
                            self.state.push(last.displacement(offset), true, true);
                        }
                        _ => {}
                    }
                }
                if kept {
                    self.keep(last, b)?;
                }
            }
            b"'" | b"\"" => {
                let at = if op.name == b"'" { 0 } else { 2 };
                if op.name == b"\"" {
                    if operands.len() < 3 {
                        return Ok(());
                    }
                    self.state.reset(false);
                    self.state.set(b"Tw", first_of(operands.first()), b)?;
                    self.state.set(b"Tc", first_of(operands.get(1)), b)?;
                } else {
                    self.state.reset(false);
                }
                let down = -self.state.leading;
                self.state.move_to([1.0, 0.0, 0.0, 1.0, 0.0, down]);
                if let Some(value) = operands.get(at)
                    && let Some(shown) = self.string(value, b)?
                {
                    self.keep(shown, b)?;
                }
            }
            b"Td" | b"Tm" | b"TD" | b"T*" => {
                self.state.reset(false);
                let mut to = moved(operands, b)?;
                if op.name == b"Tm" {
                    self.state.reset(true);
                } else if op.name == b"TD" {
                    if let Some(y) = operands.get(1).and_then(Obj::number) {
                        self.state.leading = -y;
                    }
                } else if op.name == b"T*" {
                    to = [1.0, 0.0, 0.0, 1.0, 0.0, -self.state.leading];
                }
                self.state.move_to(to);
            }
            b"Tf" => self.set_font(operands, b)?,
            name => self.state.set(name, operands.first(), b)?,
        }
        Ok(())
    }

    fn read(
        &mut self,
        data: &[u8],
        depth: u32,
        most: usize,
        b: &mut Budget,
    ) -> Result<(), PdfError> {
        let mut ops = Ops::new(data, depth);
        let all = self.run(&mut ops, most, b);
        ops.end(b);
        all
    }

    fn run(&mut self, ops: &mut Ops, most: usize, b: &mut Budget) -> Result<(), PdfError> {
        let mut frames: Vec<Frame> = Vec::new();
        while let Some(op) = ops.next(&mut self.blocks, b)? {
            let opens = match (frames.last(), op.name) {
                (None | Some(Frame::Q), b"BT") => Some(Frame::Text(self.shown.len())),
                (_, b"q") => {
                    self.state.save();
                    Some(Frame::Q)
                }
                _ => None,
            };
            if let Some(frame) = opens {
                if frames.len() >= MOST_NESTED {
                    return Err(PdfError::Damaged);
                }
                self.texts += usize::from(matches!(frame, Frame::Text(_)));
                frames.push(frame);
                continue;
            }
            match (frames.last().copied(), op.name) {
                (Some(Frame::Q), b"Q") => {
                    self.state.restore();
                    frames.pop();
                }
                (Some(Frame::Text(from)), b"ET") => {
                    frames.pop();
                    self.texts = self.texts.saturating_sub(1);
                    let shown = self.shown.since(from, b)?;
                    if !shown.is_empty() {
                        groups(shown, &mut self.groups, most, b)?;
                        self.state.reset(true);
                    }
                    if self.texts == 0 {
                        self.shown.clear(b);
                    }
                }
                (Some(_), _) => self.inner(&op, b)?,
                (None, b"Tf") => self.set_font(op.operands, b)?,
                (None, name) => self.state.set(name, op.operands.first(), b)?,
            }
            self.state.settle(b)?;
        }
        Ok(())
    }
}

/// Python 3.12's `sum()` of floats: each addition's rounding is carried, and added at the end
pub(crate) fn py_sum(values: impl IntoIterator<Item = f64>) -> f64 {
    let (mut sum, mut carry) = (0.0_f64, 0.0_f64);
    for x in values {
        let next = sum + x;
        carry += if sum.abs() >= x.abs() {
            (sum - next) + x
        } else {
            (x - next) + sum
        };
        sum = next;
    }
    if carry != 0.0 && carry.is_finite() {
        sum + carry
    } else {
        sum
    }
}

/// Python's `a // b` of floats
pub(crate) fn floor_div(a: f64, b: f64) -> f64 {
    let rest = a % b;
    let mut whole = (a - rest) / b;
    if rest != 0.0 && (b < 0.0) != (rest < 0.0) {
        whole -= 1.0;
    }
    let mut floor = whole.floor();
    if whole - floor > 0.5 {
        floor += 1.0;
    }
    floor
}

/// The blank lines between two rows that are `rows` font heights apart. pypdf can't say how many where that is no
/// number, or is so far below nought that no list can be asked for.
fn blank_lines(rows: f64) -> Result<i64, PdfError> {
    if !rows.is_finite() || rows <= i64::MIN as f64 {
        return Err(PdfError::Damaged);
    }
    Ok((rows as i64).saturating_sub(1))
}

/// The groups as lines of text, at most `most` characters of them
fn page(mut groups: Vec<Group>, most: usize, b: &mut Budget) -> Result<PageText, PdfError> {
    if groups.is_empty() {
        return Ok(PageText::default());
    }
    let first_x = groups.iter().map(|g| g.tx).fold(f64::INFINITY, f64::min);
    // from the top down, and from the left; groups alike in both keep their order
    let order = |a: &Group, b: &Group| {
        let key = |g: &Group| (g.ty * g.flip, -g.tx);
        key(b)
            .partial_cmp(&key(a))
            .unwrap_or(std::cmp::Ordering::Equal)
    };
    groups.sort_by(order);
    for g in &mut groups {
        g.tx -= first_x;
        g.displaced -= first_x;
    }
    let sampled: Vec<(f64, f64)> = groups
        .iter()
        .map(|g| {
            let length = g.text.chars().count() as f64 * SCALE_WEIGHT;
            ((g.displaced - g.tx) / length, length)
        })
        .collect();
    let weighted = py_sum(sampled.iter().map(|(w, l)| w * l));
    let width = weighted / py_sum(sampled.iter().map(|(_, l)| *l));

    let left = |a: &Group, b: &Group| a.tx.partial_cmp(&b.tx).unwrap_or(std::cmp::Ordering::Equal);
    // rows of one whole height; a height that comes back takes the place of what it had
    let mut rows: Vec<(i64, Vec<Group>)> = Vec::new();
    let mut places: HashMap<i64, usize> = HashMap::new();
    let mut run: Option<i64> = None;
    for g in groups {
        let y = g.ty * g.flip;
        if !y.is_finite() {
            return Err(PdfError::Damaged);
        }
        let y = y as i64;
        let new = run != Some(y);
        run = Some(y);
        let at = *places.entry(y).or_insert_with(|| {
            // room for one, which is what most rows have
            rows.push((y, Vec::with_capacity(1)));
            rows.len() - 1
        });
        if let Some((_, row)) = rows.get_mut(at) {
            if new {
                row.clear();
            }
            row.push(g);
        }
    }
    for (_, row) in &mut rows {
        row.sort_by(left);
    }

    // rows that share no left edge and are closer than the font's height are one
    let edges = |row: &[Group]| -> HashSet<i64> {
        row.iter()
            .filter(|g| !strip(&g.text).is_empty())
            .map(|g| g.tx as i64)
            .collect()
    };
    let mut joined: Vec<(i64, Vec<Group>)> = Vec::new();
    let mut last_edges = HashSet::new();
    for (y, row) in rows {
        let here = edges(&row);
        if let Some((last_y, last)) = joined.last_mut() {
            let heights = (
                row.first().map_or(0.0, |g| g.height),
                last.first().map_or(0.0, |g| g.height),
            );
            let size = heights.0.min(heights.1);
            if here.is_disjoint(&last_edges) && (y.saturating_sub(*last_y) as f64).abs() < size {
                // the lower row's groups go before the upper's where both start alike
                b.cells(row.len() + last.len())?;
                let mut both = row;
                both.append(last);
                both.sort_by(left);
                *last = both;
                last_edges.extend(here);
                continue;
            }
        }
        joined.push((y, row));
        last_edges = here;
    }

    let mut out = String::new();
    let mut lines = 0usize;
    let mut last_y = 0i64;
    let mut count = 0usize;
    let mut add = |line: &str, out: &mut String| {
        if lines > 0 {
            out.push('\n');
            count += 1;
        }
        out.push_str(line);
        lines += 1;
        count += line.chars().count();
        (lines, count)
    };
    let mut started = false;
    for (y, row) in &joined {
        if started && let Some(head) = row.first() {
            let blank = if head.height == 0.0 {
                0
            } else {
                blank_lines(y.saturating_sub(last_y).saturating_abs() as f64 / head.height)?
            };
            for _ in 0..blank.min(MOST_NEWLINES) {
                if add("", &mut out).1 > most {
                    break;
                }
            }
        }
        let mut line = String::new();
        let mut length = 0i64;
        let mut last_end: f64 = 0.0;
        for g in row {
            let at = if width == 0.0 {
                length
            } else {
                floor_div(g.tx, width) as i64
            };
            let needed = at.saturating_sub(length);
            if needed > 0 && last_end.ceil() < g.tx.trunc() {
                let needed = needed.min(MOST_SPACES);
                line.extend(std::iter::repeat_n(
                    ' ',
                    usize::try_from(needed).unwrap_or(0),
                ));
                length += needed;
            }
            let from = line.len();
            line.extend(g.text.chars().map(|c| match c {
                '\u{e}'..='\u{1f}' => ' ',
                c => c,
            }));
            let added = line.get(from..).map_or(0, |t| t.chars().count());
            length += i64::try_from(added).unwrap_or(0);
            last_end = g.displaced;
            if line.len() / 4 > most {
                break;
            }
        }
        // the spaces before a group are made for each line
        b.cells(line.len() / 16)?;
        let line = line.trim_end_matches(is_space);
        if !line.is_empty() || started {
            let (_, count) = add(line, &mut out);
            started = true;
            if count > most {
                break;
            }
        }
        last_y = *y;
    }
    Ok(cut(out, most))
}

/// The first `most` characters, and whether there were more
pub(crate) fn cut(mut text: String, most: usize) -> PageText {
    let at = text.char_indices().nth(most).map(|(at, _)| at);
    if let Some(at) = at {
        text.truncate(at);
    }
    PageText {
        text,
        cut: at.is_some(),
    }
}

/// The text of a page's content, laid out
pub(crate) fn text(
    data: &[u8],
    fonts: &HashMap<Rc<str>, Rc<Font>>,
    depth: u32,
    most: usize,
    b: &mut Budget,
) -> Result<PageText, PdfError> {
    let mut reader = Reader {
        blocks: Blocks::default(),
        fonts,
        missing: Rc::new(Font::missing()),
        state: State {
            held_levels: 0,
            stack: vec![Level {
                m: IDENTITY,
                text: false,
                render: false,
            }],
            pushed: HashMap::new(),
            depths: vec![0],
            char_spacing: 0.0,
            word_spacing: 0.0,
            scaling: 100.0,
            leading: 0.0,
            rise: 0.0,
            fonts: Vec::new(),
            font: None,
            size: 0.0,
        },
        shown: strings::Strings::default(),
        texts: 0,
        groups: Groups::default(),
    };
    // the most text kept in groups: well past a page's characters
    let made_most = most.saturating_mul(16);
    let read = reader.read(data, depth, made_most, b);
    // what is held for the strings and for the levels goes with them, before the page is made of the groups
    reader.shown.clear(b);
    let levels = std::mem::take(&mut reader.state.held_levels);
    reader.state.stack = Vec::new();
    b.release(levels.saturating_mul(LEVEL_BYTES));
    read?;
    let Groups { all, held, .. } = reader.groups;
    let page = page(all, most, b);
    b.release(held);
    page
}

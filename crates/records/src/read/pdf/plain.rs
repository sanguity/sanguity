//! pypdf 7.4.1's plain extraction: the shown strings in the order they are drawn, with line ends and spaces where the
//! text moves

use std::collections::{HashMap, HashSet};
use std::rc::Rc;

use super::PdfError;
use super::content::{Blocks, Op, Ops, shows_text};
use super::font::{Fault, Font, Piece};
use super::layout::{IDENTITY, Matrix, cut, float, mult, orient};
use super::parse::{Dict, Id, Name, Obj, gone};
use super::text::{PageText, Pdf};
use crate::import::Budget;

const MOST_FORMS: u32 = 5000;
const MOST_FORMS_NESTED: usize = 32;
/// The most text of a page held while it is read, and bytes of the forms open at once
const MOST_TEXT: usize = 16 << 20;
const MOST_OPEN: usize = 100_000_000;
/// What is held for a place in a content's table of fonts by name, room to grow counted
const FONT_SLOT_BYTES: usize = 32;

#[derive(Clone)]
struct Saved {
    cm: Matrix,
    font: Rc<Font>,
    size: f64,
    scale: f64,
    char_spacing: f64,
    word_spacing: f64,
    leading: f64,
}

/// What the text before a move was shown with
#[derive(Clone, Copy)]
struct Shown {
    size: f64,
    threshold: f64,
    height: f64,
}

struct Extraction {
    /// The font a name that the page doesn't have stands for
    unknown: Rc<Font>,
    now: Saved,
    saved: Vec<Saved>,
    tm: Matrix,
    cm_before: Matrix,
    tm_before: Matrix,
    threshold: f64,
    threshold_before: Option<f64>,
    widths: f64,
    height: f64,
    /// The span of the line so far: its axis, and the lowest and highest place on it
    span: Option<(usize, f64, f64)>,
    pending: Option<(f64, Shown)>,
    text: String,
    output: String,
    right_to_left: bool,
    /// Bytes held for the two
    held: usize,
}

fn number(operands: &[Obj], at: usize, unsaid: f64) -> f64 {
    operands.get(at).and_then(Obj::number).unwrap_or(unsaid)
}

/// `float()` of an operand, which a boolean has none of
fn real(value: Option<&Obj>, b: &mut Budget) -> Result<Option<f64>, PdfError> {
    float(value.filter(|v| !matches!(v, Obj::Bool(_))), b)
}

/// Six operands as a matrix, or None
fn six(operands: &[Obj], b: &mut Budget) -> Result<Option<Matrix>, PdfError> {
    let Some(found) = operands.get(..6) else {
        return Ok(None);
    };
    let mut out = IDENTITY;
    for (place, value) in out.iter_mut().zip(found) {
        let Some(x) = real(Some(value), b)? else {
            return Ok(None);
        };
        *place = x;
    }
    Ok(Some(out))
}

fn neutral(c: char) -> bool {
    matches!(c, '\0'..='\u{2f}' | '\u{3a}'..='\u{40}' | '\u{660}'..='\u{66d}' | '\u{6f0}'..='\u{6f9}'
        | '\u{2000}'..='\u{206f}' | '\u{20a0}'..='\u{21ff}')
}

fn right_to_left(c: char) -> bool {
    matches!(c, '\u{590}'..='\u{8ff}' | '\u{fb1d}'..='\u{fdff}' | '\u{fe70}'..='\u{feff}')
}

impl Extraction {
    fn new(stock: &Forms) -> Extraction {
        Extraction {
            unknown: stock.unknown.clone(),
            now: Saved {
                cm: IDENTITY,
                font: stock.first.clone(),
                size: 12.0,
                scale: 1.0,
                char_spacing: 0.0,
                word_spacing: 0.0,
                leading: 0.0,
            },
            saved: Vec::new(),
            tm: IDENTITY,
            cm_before: IDENTITY,
            tm_before: IDENTITY,
            threshold: 119.0,
            threshold_before: None,
            widths: 0.0,
            height: 0.0,
            span: None,
            pending: None,
            text: String::new(),
            output: String::new(),
            right_to_left: false,
            held: 0,
        }
    }

    /// Holds what the text and the saved states of this content take, as long as they have been
    fn settle(&mut self, b: &mut Budget) -> Result<(), PdfError> {
        self.held_to()?;
        // at their room, which is up to twice their length
        let states = self.saved.capacity().saturating_mul(size_of::<Saved>());
        let text = self.text.capacity() + self.output.capacity();
        let more = text.saturating_add(states).saturating_sub(self.held);
        b.hold(more)?;
        self.held += more;
        Ok(())
    }

    fn flush(&mut self) {
        // a page of one line is handed over as it is, not copied
        if self.output.is_empty() {
            std::mem::swap(&mut self.output, &mut self.text);
        } else {
            self.output.push_str(&self.text);
            self.text.clear();
        }
    }

    fn last(&self) -> Option<char> {
        let of = if self.text.is_empty() {
            &self.output
        } else {
            &self.text
        };
        of.chars().next_back()
    }

    fn shown(&self) -> Shown {
        let threshold = self
            .threshold_before
            .map_or(self.threshold, |t| t.min(self.threshold));
        Shown {
            size: self.now.size,
            threshold,
            height: self.height,
        }
    }

    /// Whether the text has moved to another line, or far enough along it for a space
    fn check(&mut self, widths: f64, shown: Shown) {
        let before = mult(&self.tm_before, &self.cm_before);
        let m = mult(&self.tm, &self.now.cm);
        let upright = matches!(orient(&m), 0 | 180);
        let (dx, dy) = (m[4] - before[4], m[5] - before[5]);
        let before_x = (before[0] * before[0] + before[1] * before[1]).sqrt();
        let before_y = (before[2] * before[2] + before[3] * before[3]).sqrt();
        let scale_y = (m[2] * m[2] + m[3] * m[3]).sqrt();
        let (height, width) = if upright { (dy, dx) } else { (dx, dy) };
        let (axis_at, axis) = if upright { (5, m[5]) } else { (4, m[4]) };
        let distance = match self.span {
            Some((at, low, high)) if at == axis_at => {
                if low <= axis && axis <= high {
                    0.0
                } else {
                    (axis - low).abs().min((axis - high).abs())
                }
            }
            _ => height.abs(),
        };
        let last = self.last();
        let (a, b) = (shown.height * before_y, shown.size * scale_y);
        let threshold = 0.8 * if b < a { b } else { a };
        if distance > threshold {
            if last.is_some_and(|c| c != '\n') {
                self.flush();
                self.output.push('\n');
            }
            self.span = Some((axis_at, axis, axis));
        } else {
            let other = height.abs() > threshold;
            let space = shown.threshold * shown.size / 1000.0;
            if (other || width >= (space + widths) * before_x) && last.is_some_and(|c| c != ' ') {
                self.text.push(' ');
            }
            self.span = Some(match self.span {
                Some((at, low, high)) if at == axis_at && last.is_some_and(|c| c != '\n') => {
                    (axis_at, low.min(axis), high.max(axis))
                }
                _ => (axis_at, axis, axis),
            });
        }
        self.tm_before = self.tm;
        self.cm_before = self.now.cm;
    }

    /// A string's characters after the text, or before it where they run right to left
    fn add(&mut self, codes: &[u32], b: &mut Budget) -> Result<(), PdfError> {
        let font = self.now.font.clone();
        let (text, reversed) = (&mut self.text, self.right_to_left);
        // text that runs left to right goes straight on: a list made for each string is memory taken for each
        let (pieces, listed) = font.pieces(codes, b, |piece| {
            let straight = !reversed
                && match piece {
                    Piece::Said(s) => !s.chars().any(right_to_left),
                    Piece::Code(c) => !right_to_left(*c),
                };
            if straight {
                piece.push(text);
            }
            straight
        })?;
        let added = if pieces.is_empty() && !reversed {
            Ok(())
        } else {
            self.join(pieces, b)
        };
        b.release(listed);
        // an array of strings is one operator: each is held as it is added
        added.and_then(|()| self.settle(b))
    }

    /// Adds `pieces` where the text or one of them runs right to left
    fn join(&mut self, pieces: Vec<Piece>, b: &mut Budget) -> Result<(), PdfError> {
        b.cells((self.text.len() + pieces.len()) / 16 + 1)?;
        // the run in hand: what it had, and the pieces added, each at its end or at its start
        let mut start: Vec<Piece> = Vec::new();
        let mut end = String::new();
        let mut had = std::mem::take(&mut self.text);
        let push = |p: Piece, start: &mut String| match p {
            Piece::Said(s) => start.push_str(s),
            Piece::Code(c) => start.push(c),
        };
        let run = |start: &mut Vec<Piece>, had: &mut String, end: &mut String| {
            let mut out = String::new();
            while let Some(p) = start.pop() {
                push(p, &mut out);
            }
            out.push_str(had);
            out.push_str(end);
            had.clear();
            end.clear();
            out
        };
        for piece in pieces {
            let single = match &piece {
                Piece::Said(s) => {
                    let mut chars = s.chars();
                    match (chars.next(), chars.next()) {
                        (Some(c), None) => Some(c),
                        _ => None,
                    }
                }
                Piece::Code(c) => Some(*c),
            };
            if let Some(c) = single
                && !neutral(c)
                && right_to_left(c) != self.right_to_left
            {
                let done = run(&mut start, &mut had, &mut end);
                b.cells(done.len() / 16 + 1)?;
                self.output.push_str(&done);
                self.right_to_left = right_to_left(c);
            }
            if self.right_to_left {
                start.push(piece);
            } else {
                push(piece, &mut end);
            }
        }
        self.text = run(&mut start, &mut had, &mut end);
        Ok(())
    }

    fn held_to(&self) -> Result<(), PdfError> {
        if self.text.len() + self.output.len() > MOST_TEXT {
            return Err(PdfError::TooMuch);
        }
        Ok(())
    }

    /// `Tj` of a string, or of the name pypdf takes for one
    fn show(&mut self, value: &Obj, b: &mut Budget) -> Result<(), PdfError> {
        if let Some((widths, shown)) = self.pending.take() {
            self.check(widths, shown);
        }
        if !matches!(value, Obj::Str(_) | Obj::Name(_)) {
            self.check(0.0, self.shown());
            return Ok(());
        }
        self.threshold_before = None;
        let font = self.now.font.clone();
        match value {
            Obj::Str(data) => {
                let codes = font.decode(data.bytes(b)?)?;
                let advance = font.advance(
                    &codes,
                    self.now.size,
                    self.now.char_spacing,
                    self.now.word_spacing,
                    self.now.scale,
                );
                self.add(&codes, b)?;
                self.widths += advance;
            }
            Obj::Name(name) => {
                let name = name.text(b)?;
                // one for each character, as for a string's codes
                b.cells(name.chars().count())?;
                let codes: Vec<u32> = name.chars().map(u32::from).collect();
                self.widths += font.advance(&codes, self.now.size, 0.0, 0.0, 1.0) * self.now.scale;
                self.text.push_str(name);
            }
            _ => {}
        }
        self.height = self.now.size;
        self.check(0.0, self.shown());
        Ok(())
    }

    /// `Tj`; with nothing to show, the move before it is still settled
    fn show_or_settle(&mut self, value: Option<&Obj>, b: &mut Budget) -> Result<(), PdfError> {
        self.show(value.unwrap_or(&Obj::Null), b)
    }

    /// The space a `TJ` number leaves between words
    fn gap(&mut self, b: &mut Budget) -> Result<(), PdfError> {
        if let Some((widths, shown)) = self.pending.take() {
            self.check(widths, shown);
        }
        self.threshold_before = None;
        let advance = self.now.font.advance(&[32], self.now.size, 0.0, 0.0, 1.0) * self.now.scale;
        b.cells(1)?;
        self.text.push(' ');
        self.widths += advance;
        self.height = self.now.size;
        self.check(0.0, self.shown());
        Ok(())
    }

    fn moved(&mut self) {
        let widths = self.widths / 1000.0;
        self.widths = 0.0;
        match &mut self.pending {
            Some((pending, _)) => *pending += widths,
            None => self.pending = Some((widths, self.shown())),
        }
    }

    fn next_line(&mut self) {
        self.tm[4] -= self.now.leading * self.tm[2];
        self.tm[5] -= self.now.leading * self.tm[3];
        self.moved();
    }

    fn by(&mut self, operands: &[Obj]) {
        let (x, y) = (number(operands, 0, 0.0), number(operands, 1, 0.0));
        self.tm[4] += x * self.tm[0] + y * self.tm[2];
        self.tm[5] += x * self.tm[1] + y * self.tm[3];
        self.moved();
    }

    fn offset(&mut self, offset: f64, b: &mut Budget) -> Result<(), PdfError> {
        let widths = self.widths - offset * self.now.size * self.now.scale;
        if -offset >= self.threshold {
            let of = if self.text.is_empty() {
                &self.output
            } else {
                &self.text
            };
            if of
                .chars()
                .next_back()
                .is_some_and(|c| c != ' ' && c != '\n')
            {
                self.gap(b)?;
            }
        }
        self.widths = widths;
        Ok(())
    }

    fn set_font(
        &mut self,
        fonts: &HashMap<Rc<str>, Rc<Font>>,
        operands: &[Obj],
        b: &mut Budget,
    ) -> Result<(), PdfError> {
        if !self.text.is_empty() {
            self.threshold_before = Some(self.threshold);
            self.output.push_str(&self.text);
        }
        self.text.clear();
        let found = match operands.first() {
            // pypdf fails the page: neither can be looked up
            Some(Obj::Array(_) | Obj::Dict(_)) => return Err(PdfError::Damaged),
            first => match first.and_then(Obj::name) {
                Some(name) => fonts.get(name.text(b)?),
                None => None,
            },
        };
        self.now.font = found.unwrap_or(&self.unknown).clone();
        self.threshold = 0.475 * self.now.font.space_width;
        if let Some(size) = real(operands.get(1), b)? {
            self.now.size = size;
        }
        Ok(())
    }

    /// Every operator but `Do`
    fn operator(
        &mut self,
        fonts: &HashMap<Rc<str>, Rc<Font>>,
        op: &Op,
        b: &mut Budget,
    ) -> Result<(), PdfError> {
        let operands = op.operands;
        match op.name {
            b"BT" => {
                self.tm = IDENTITY;
                self.flush();
            }
            b"ET" => self.flush(),
            b"q" => {
                b.cells(1)?;
                if self.saved.len() >= 10_000 {
                    return Err(PdfError::TooMuch);
                }
                self.saved.push(self.now.clone());
            }
            b"Q" => match self.saved.pop() {
                Some(saved) => self.now = saved,
                None => self.now.cm = IDENTITY,
            },
            b"cm" => {
                self.flush();
                self.now.cm = six(operands, b)?.map_or(IDENTITY, |m| mult(&m, &self.now.cm));
            }
            b"Tz" => self.now.scale = number(operands, 0, 100.0) / 100.0,
            b"Tc" => self.now.char_spacing = number(operands, 0, 0.0),
            b"Tw" => self.now.word_spacing = number(operands, 0, 0.0),
            b"TL" => self.now.leading = number(operands, 0, 0.0),
            b"Tf" => self.set_font(fonts, operands, b)?,
            b"Td" => self.by(operands),
            b"TD" if operands.len() >= 2 => {
                if let Some(y) = operands.get(1).and_then(Obj::number) {
                    self.now.leading = -y;
                }
                self.by(operands);
            }
            b"Tm" => {
                self.tm = six(operands, b)?.unwrap_or(IDENTITY);
                self.moved();
            }
            b"T*" => self.next_line(),
            b"Tj" => self.show_or_settle(operands.first(), b)?,
            b"'" => {
                self.next_line();
                self.show_or_settle(operands.first(), b)?;
            }
            b"\"" if operands.len() >= 3 => {
                self.now.word_spacing = number(operands, 0, 0.0);
                self.now.char_spacing = number(operands, 1, 0.0);
                self.next_line();
                if let Some(value) = operands.get(2) {
                    self.show(value, b)?;
                }
            }
            b"TJ" => {
                if let Some(Obj::Array(items)) = operands.first() {
                    for item in items.items(b)? {
                        match item {
                            Obj::Str(_) => self.show(item, b)?,
                            Obj::Int(_) | Obj::Real(_) => {
                                self.offset(item.number().unwrap_or(0.0), b)?;
                            }
                            _ => {}
                        }
                    }
                }
            }
            _ => {}
        }
        Ok(())
    }
}

/// The forms of one page, and the two fonts each starts with
struct Forms {
    first: Rc<Font>,
    unknown: Rc<Font>,
    open: HashSet<Id>,
    count: u32,
    /// Bytes of the open forms' contents
    bytes: usize,
    /// The most characters kept of the page
    most: usize,
    blocks: Blocks,
}

impl Forms {
    fn new(most: usize) -> Forms {
        Forms {
            most,
            first: Rc::new(Font::first()),
            unknown: Rc::new(Font::unknown()),
            open: HashSet::new(),
            count: 0,
            bytes: 0,
            blocks: Blocks::default(),
        }
    }
}

/// A page's or a form's resources, its own or its parents'
fn resources(pdf: &mut Pdf, of: Rc<Dict>, b: &mut Budget) -> Result<Rc<Dict>, PdfError> {
    let mut current = of;
    let mut seen: Vec<*const Dict> = Vec::new();
    loop {
        if seen.contains(&Rc::as_ptr(&current)) {
            return Err(PdfError::TooMuch);
        }
        seen.push(Rc::as_ptr(&current));
        b.cells(seen.len() / 16 + 1)?;
        if let Some(found) = pdf.doc.value(&current, "/Resources", b)? {
            return Ok(found.dict().cloned().unwrap_or_default());
        }
        match pdf.doc.value(&current, "/Parent", b)? {
            Some(parent) => match parent.dict() {
                Some(parent) => current = parent.clone(),
                None => return Ok(Rc::default()),
            },
            None => return Ok(Rc::default()),
        }
        if seen.len() > 100 {
            return Err(PdfError::TooMuch);
        }
    }
}

/// The text of one content stream with `resources`
fn stream(
    pdf: &mut Pdf,
    resources: &Dict,
    data: &[u8],
    forms: &mut Forms,
    b: &mut Budget,
) -> Result<String, PdfError> {
    let mut fonts: HashMap<Rc<str>, Rc<Font>> = HashMap::new();
    // held for the fonts written where they are listed, which go with this content
    let mut own = 0;
    let listed = pdf.doc.value(resources, "/Font", b)?.unwrap_or_default();
    if let Some(listed) = listed.dict() {
        for (name, value) in listed.entries(b)? {
            let name = name.text(b)?.clone();
            match pdf.font(value, b) {
                Ok(Some(font)) => {
                    if !matches!(value, Obj::Ref(_)) {
                        own += font.bytes;
                    }
                    fonts.insert(name, font);
                }
                // a font pypdf can't make is left out
                Ok(None) | Err(Fault::Left) => {}
                Err(Fault::Failed(e)) => return Err(e),
            }
        }
    }
    // each content open at once has a table of its own
    let table = fonts.capacity().saturating_mul(FONT_SLOT_BYTES);
    b.hold(table)?;
    own += table;
    let read = if shows_text(data) {
        let mut extraction = Extraction::new(forms);
        let mut ops = Ops::new(data, pdf.depth);
        let run = operators(pdf, resources, &mut ops, &fonts, &mut extraction, forms, b);
        ops.end(b);
        let flushed = run.and_then(|()| {
            extraction.flush();
            extraction.settle(b)
        });
        b.release(extraction.held);
        flushed.map(|()| extraction.output)
    } else {
        Ok(String::new())
    };
    drop(fonts);
    b.release(own);
    read
}

/// Runs each operator of a content stream
fn operators(
    pdf: &mut Pdf,
    resources: &Dict,
    ops: &mut Ops,
    fonts: &HashMap<Rc<str>, Rc<Font>>,
    extraction: &mut Extraction,
    forms: &mut Forms,
    b: &mut Budget,
) -> Result<(), PdfError> {
    while let Some(op) = ops.next(&mut forms.blocks, b)? {
        if op.name == b"Do" && !op.operands.is_empty() {
            extraction.flush();
            if !extraction.output.is_empty() && !extraction.output.ends_with('\n') {
                extraction.output.push('\n');
            }
            let name = match op.operands.first().and_then(Obj::name) {
                Some(name) => Some(name.text(b)?.clone()),
                None => None,
            };
            match form(pdf, resources, name.as_deref(), forms, b) {
                Ok(text) => {
                    // copied once into each content around the form
                    b.cells(text.len() / 16)?;
                    extraction.output.push_str(&text);
                }
                Err(PdfError::Damaged) => {}
                Err(e) => return Err(e),
            }
            extraction.text.clear();
        } else {
            extraction.operator(fonts, &op, b)?;
        }
        extraction.settle(b)?;
        // more than is kept of a page
        if extraction.output.len() / 4 > forms.most {
            break;
        }
    }
    Ok(())
}

/// The text of the form `name`; nothing for an image
fn form(
    pdf: &mut Pdf,
    resources_of: &Dict,
    name: Option<&str>,
    forms: &mut Forms,
    b: &mut Budget,
) -> Result<String, PdfError> {
    let listed = pdf
        .doc
        .value(resources_of, "/XObject", b)?
        .ok_or(PdfError::Damaged)?;
    let listed = listed.dict().ok_or(PdfError::Damaged)?;
    let value = match name {
        Some(name) => listed.find(&Name::from(name), b)?,
        None => None,
    };
    let value = value.ok_or(PdfError::Damaged)?.clone();
    let Obj::Ref(id) = value else {
        return Err(PdfError::Damaged);
    };
    let found = pdf.doc.get(id, b)?;
    let Obj::Stream(found) = found else {
        return Err(PdfError::Damaged);
    };
    let kind = pdf
        .doc
        .value(&found.dict, "/Subtype", b)?
        .ok_or(PdfError::Damaged)?;
    if kind.is("/Image") || forms.open.contains(&id) {
        return Ok(String::new());
    }
    if forms.count >= MOST_FORMS || forms.open.len() >= MOST_FORMS_NESTED {
        return Ok(String::new());
    }
    forms.count += 1;
    let own = resources(pdf, found.dict.clone(), b)?;
    if own.is_empty() {
        return Ok(String::new());
    }
    let data = pdf.doc.unpacked(&found, b)?;
    gone(b, data.len())?;
    if forms.bytes.saturating_add(data.len()) > MOST_OPEN {
        return Err(PdfError::TooMuch);
    }
    forms.bytes += data.len();
    forms.open.insert(id);
    let text = stream(pdf, &own, &data, forms, b);
    forms.open.remove(&id);
    forms.bytes -= data.len();
    b.release(data.len());
    pdf.doc.recycle(data);
    text
}

/// A page's text, at most `most` characters of it
pub(crate) fn text(
    pdf: &mut Pdf,
    page: Rc<Dict>,
    most: usize,
    b: &mut Budget,
) -> Result<PageText, PdfError> {
    let own = resources(pdf, page.clone(), b)?;
    if own.is_empty() {
        return Ok(PageText::default());
    }
    let contents = match page.get("/Contents") {
        Some(value) => pdf.contents(value, b)?,
        None => None,
    };
    // the fonts are read even for a page that has nothing to show
    let data = contents.unwrap_or_default();
    let text = stream(pdf, &own, &data, &mut Forms::new(most), b);
    b.release(data.len());
    Ok(cut(text?, most))
}

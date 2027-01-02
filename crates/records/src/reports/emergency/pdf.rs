//! The card printed, on Letter or A4, black and grey only: everything on full pages, or a strip a bank card wide to fold
//! into one, which says how many lines of each part it hasn't room for. A port of `emergency.render_pdf`.

use std::cell::{OnceCell, RefCell};
use std::collections::HashMap;
use std::rc::Rc;

use pycompat::text::{lower, upper};

use super::{CUSTOM, Left, Part, View};
use crate::LogicError;
use crate::error::Refusal;
use crate::write::pdf::{Color, Document, Page, Style, Watched, wrap};

const MARGIN: f64 = 40.0;
/// A bank card's size: each of the wallet strip's four panels
const WALLET_W: f64 = 243.0;
const WALLET_H: f64 = 153.0;
const GREY: f64 = 0.35;
/// Cut first from a wallet card that can't hold everything
const YIELD: [&str; 3] = ["careteam", "documents", "insurance"];
/// and these last
const KEEP: [&str; 2] = ["alerts", "allergies"];
const QR_SAYS: &str = "Scan with a phone's camera: the card's text, read offline. It isn't a link.";
const NOT_A_CODE: &str = "That isn't a QR code.";

#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub enum Paper {
    Letter,
    A4,
}

impl Paper {
    fn size(self) -> (f64, f64) {
        match self {
            Paper::Letter => (612.0, 792.0),
            Paper::A4 => (595.28, 841.89),
        }
    }
}

#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub enum Form {
    Page,
    Wallet,
}

/// A row to draw
#[derive(Clone)]
struct Row {
    dx: f64,
    text: String,
    size: f64,
    bold: bool,
    grey: bool,
    above: f64,
    /// Stays with the next one: a heading with its part's first line, a line with the rest of itself
    keep: bool,
}

/// The lines already wrapped, by their words and weight
type Wraps<'a> = HashMap<(&'a str, bool), Rc<Vec<String>>>;

/// The parts' rows at one size. A line is wrapped when a row of it is first looked at, and one said twice once.
struct Laid<'a> {
    size: f64,
    room: f64,
    wraps: RefCell<Wraps<'a>>,
    parts: Vec<LaidPart<'a>>,
}

struct LaidPart<'a> {
    part: &'a Part,
    heading: Vec<Row>,
    lines: Vec<OnceCell<Vec<Row>>>,
    /// "and N more", by how many lines are shown
    more: Vec<Row>,
}

fn lay<'a>(parts: &[&'a Part], size: f64, room: f64, more: &str) -> Laid<'a> {
    let mut out = Vec::new();
    for (i, &part) in parts.iter().enumerate() {
        let heading = wrap(&upper(&part.heading), size * 0.8, room, true);
        let heading = heading.into_iter().enumerate().map(|(j, text)| Row {
            dx: 0.0,
            text,
            size: size * 0.8,
            bold: true,
            grey: false,
            above: if i > 0 && j == 0 { size * 0.5 } else { 0.0 },
            keep: true,
        });
        let all = part.lines.len();
        let said = (0..all).map(|k| Row {
            dx: 8.0,
            text: format!("and {} more: {more}", all - k),
            size,
            bold: false,
            grey: true,
            above: 0.0,
            keep: false,
        });
        out.push(LaidPart {
            part,
            heading: heading.collect(),
            lines: part.lines.iter().map(|_| OnceCell::new()).collect(),
            more: said.collect(),
        });
    }
    Laid {
        size,
        room,
        wraps: RefCell::default(),
        parts: out,
    }
}

impl<'a> Laid<'a> {
    /// The rows of one line of a part
    fn line(&self, part: &'a Part, n: usize, line: &'a str) -> Vec<Row> {
        let (size, bold) = (self.size, part.id == "alerts");
        let wrapped = Rc::clone(
            self.wraps
                .borrow_mut()
                .entry((line, bold))
                .or_insert_with(|| Rc::new(wrap(line, size, self.room - 8.0, bold))),
        );
        let count = wrapped.len();
        let rows = wrapped.iter().enumerate().map(|(j, text)| Row {
            dx: 8.0,
            text: text.clone(),
            size,
            bold,
            grey: false,
            above: if n > 0 && j == 0 { size * 0.15 } else { 0.0 },
            keep: j + 1 < count,
        });
        rows.collect()
    }

    /// The parts as rows, `shown` being how many lines of each
    fn rows<'r>(&'r self, shown: &'r [usize]) -> impl Iterator<Item = &'r Row> {
        self.parts.iter().zip(shown).flat_map(move |(laid, &k)| {
            let lines = laid.lines.iter().zip(&laid.part.lines).take(k).enumerate();
            let lines = lines.flat_map(move |(n, (cell, line))| {
                cell.get_or_init(|| self.line(laid.part, n, line)).iter()
            });
            laid.heading.iter().chain(lines).chain(laid.more.get(k))
        })
    }
}

/// Draws the rows from `top` down where a page is given, and says where they end. A row that would cross a fold starts
/// below it, and so does a row kept with the next ones when the fold would part them and they fit together below it.
/// Without a page it stops once past `bottom`: rows only go down.
fn column<'a>(
    mut page: Option<(&mut Page, &mut Watched)>,
    mut more: impl Iterator<Item = &'a Row>,
    x: f64,
    top: f64,
    bottom: f64,
    folds: &[f64],
) -> f64 {
    let mut y = top;
    let mut rows: Vec<&Row> = Vec::new();
    for n in 0.. {
        if n == rows.len() {
            rows.extend(more.next());
        }
        let Some(&row) = rows.get(n) else { break };
        y -= row.above;
        let h = row.size * 1.3;
        if !folds.is_empty() {
            // this row and the rows kept with it, no further than tells whether they fit
            let mut g = h;
            let mut m = n;
            while rows.get(m).is_some_and(|r| r.keep) && g <= y - bottom + 1.0 {
                if m + 1 == rows.len() {
                    rows.extend(more.next());
                }
                let Some(next) = rows.get(m + 1) else { break };
                m += 1;
                g += next.above + next.size * 1.3;
            }
            for (k, &f) in folds.iter().enumerate() {
                let below = folds.get(k + 1).copied().unwrap_or(bottom);
                if y - g < f && f < y + 1.0 && (y - h < f || g <= f - 4.0 - below) {
                    y = f - 4.0;
                }
            }
        }
        if let Some((page, seen)) = page.as_mut()
            && y - h >= bottom - 0.5
        {
            let style = Style {
                size: row.size,
                bold: row.bold,
                color: Color::Grey(if row.grey { GREY } else { 0.0 }),
            };
            page.text(seen, x + row.dx, y - row.size, &row.text, style);
        }
        y -= h;
        if page.is_none() && y < bottom {
            break;
        }
    }
    y
}

/// Where the wallet card's text goes
struct Space<'a> {
    x: f64,
    top: f64,
    bottom: f64,
    room: f64,
    folds: &'a [f64],
}

impl Space<'_> {
    fn fits(&self, laid: &Laid<'_>, shown: &[usize]) -> bool {
        let rows = laid.rows(shown);
        column(None, rows, self.x, self.top, self.bottom, self.folds) >= self.bottom
    }
}

/// The parts drawn in the largest of the sizes that fits; where even the smallest doesn't, parts show fewer lines, each
/// saying how many more there are: the sections of one's own first, at each size, then [`YIELD`]'s, then the longest of
/// the rest, then the last parts none, and [`KEEP`]'s only once all of those have given way. Says how many lines are left
/// out, and whether what is drawn still runs past the room, so that whole sections are missing.
fn fit(
    page: &mut Page,
    seen: &mut Watched,
    parts: &[&Part],
    space: &Space<'_>,
    sizes: &[f64],
    more: &str,
) -> (usize, bool) {
    let custom = |p: &Part| CUSTOM.contains(&p.id);
    let own: Vec<usize> = (0..parts.len())
        .filter(|&n| parts.get(n).is_some_and(|p| custom(p)))
        .collect();
    let all: Vec<usize> = parts.iter().map(|p| p.lines.len()).collect();
    let mut laid = lay(&[], 0.0, space.room, more);
    let mut shown = all.clone();
    let at = |shown: &[usize], n: usize| shown.get(n).copied().unwrap_or_default();
    let set = |shown: &mut Vec<usize>, n: usize, k: usize| {
        if let Some(slot) = shown.get_mut(n) {
            *slot = k;
        }
    };
    for &size in sizes {
        laid = lay(parts, size, space.room, more);
        shown.clone_from(&all);
        if space.fits(&laid, &shown) {
            break;
        }
        if !own.is_empty() {
            for &n in &own {
                set(&mut shown, n, 0);
            }
            if space.fits(&laid, &shown) {
                for &n in &own {
                    set(&mut shown, n, at(&all, n));
                }
                let mine: usize = own.iter().map(|&n| at(&all, n)).sum();
                for _ in 0..mine {
                    if space.fits(&laid, &shown) {
                        break;
                    }
                    // of two as long, the later one
                    if let Some(&n) = own.iter().max_by_key(|&&n| at(&shown, n)) {
                        let k = at(&shown, n).saturating_sub(1);
                        set(&mut shown, n, k);
                    }
                }
                break;
            }
        }
    }
    let given = shown.clone();
    let among = |inside: &dyn Fn(&str) -> bool| -> Vec<usize> {
        (0..parts.len())
            .filter(|&n| parts.get(n).is_some_and(|p| inside(p.id)))
            .collect()
    };
    let (yielding, keeping) = (
        |id: &str| YIELD.contains(&id),
        |id: &str| KEEP.contains(&id),
    );
    let steps = [
        (among(&yielding), 1),
        (among(&|id| !yielding(id) && !keeping(id)), 1),
        (among(&|id| !keeping(id)), 0),
        (among(&keeping), 1),
        (among(&keeping), 0),
    ];
    for (some, least) in steps {
        while some.iter().map(|&n| at(&shown, n)).max().unwrap_or(0) > least
            && !space.fits(&laid, &shown)
        {
            if least > 0 {
                // a line of the longest: of two as long the conditions', else the earlier one
                let weight = |n: usize| {
                    let conditions = parts.get(n).is_some_and(|p| p.id == "conditions");
                    (at(&shown, n), conditions)
                };
                if let Some(&n) = some.iter().rev().max_by_key(|&&n| weight(n)) {
                    let k = at(&shown, n).saturating_sub(1);
                    set(&mut shown, n, k);
                }
            } else if let Some(&n) = some.iter().rev().find(|&&n| at(&shown, n) > 0) {
                set(&mut shown, n, 0);
            }
        }
    }
    // what still fits beside what was cut
    if shown != given && space.fits(&laid, &shown) {
        let mut back = among(&|id| !CUSTOM.contains(&id));
        back.sort_by_key(|&n| {
            let id = parts.get(n).map_or("", |p| p.id);
            (!keeping(id), yielding(id), n)
        });
        for n in back {
            let least = at(&shown, n);
            for k in (least..=at(&all, n)).rev() {
                set(&mut shown, n, k);
                if space.fits(&laid, &shown) {
                    break;
                }
            }
        }
    }
    column(
        Some((page, seen)),
        laid.rows(&shown),
        space.x,
        space.top,
        space.bottom,
        space.folds,
    );
    let left = all
        .iter()
        .zip(&shown)
        .map(|(a, k)| a.saturating_sub(*k))
        .sum();
    (left, !space.fits(&laid, &shown))
}

/// The QR code's modules, dark on the paper, with their 4-module quiet zone, in a square `side` wide from (x, y) down
fn squares(page: &mut Page, modules: &[Box<str>], x: f64, y: f64, side: f64) {
    let count = u32::try_from(modules.len()).unwrap_or(u32::MAX);
    let m = side / (f64::from(count) + 8.0);
    let of = |n: usize| f64::from(u32::try_from(n).unwrap_or(u32::MAX));
    for (r, row) in modules.iter().enumerate() {
        let mut start = 0;
        for run in row.split('0') {
            if !run.is_empty() {
                page.rect(
                    x + (of(start) + 4.0) * m,
                    y - (of(r) + 5.0) * m,
                    of(run.len()) * m,
                    m * 1.02,
                    Color::Grey(0.0),
                );
            }
            start += run.len() + 1;
        }
    }
}

/// What's left out of a part, said
fn left_said(x: &Left) -> String {
    if CUSTOM.contains(&x.id) {
        if x.left == x.of {
            return x.heading.clone();
        }
        return format!("{} of {} lines of {}", x.left, x.of, x.heading);
    }
    let heading = lower(&x.heading);
    if x.left == x.of {
        heading
    } else {
        format!("{} of {} {heading}", x.left, x.of)
    }
}

fn qr_note(view: &View) -> String {
    if view.qr.left.is_empty() {
        return String::new();
    }
    let each: Vec<String> = view.qr.left.iter().map(left_said).collect();
    format!(
        "Not in the QR code (too long for one): {}.",
        each.join(", ")
    )
}

fn style(size: f64, bold: bool, grey: f64) -> Style {
    Style {
        size,
        bold,
        color: Color::Grey(grey),
    }
}

/// The QR code's rows, refused unless they are a square of 21 to 177 modules of "0" and "1"
fn check_code(rows: &[Box<str>]) -> Result<(), LogicError> {
    let n = rows.len();
    let module = |r: &str| r.len() == n && r.bytes().all(|b| matches!(b, b'0' | b'1'));
    if (21..=177).contains(&n)
        && (n.saturating_sub(17)).is_multiple_of(4)
        && rows.iter().all(|r| module(r))
    {
        return Ok(());
    }
    Err(LogicError::Refused(Refusal(NOT_A_CODE)))
}

/// The card on Letter or A4. `qr`: the rows of the code of the view's QR text, drawn only where the card has one on.
pub fn pdf(
    view: &View,
    paper: Paper,
    form: Form,
    qr: Option<&[Box<str>]>,
) -> Result<Vec<u8>, LogicError> {
    if let Some(rows) = qr {
        check_code(rows)?;
    }
    let size = paper.size();
    let title = format!("Emergency card for {}", view.name);
    let mut doc = Document::new(&title)
        .sized(size.0, size.1)
        .without_producer();
    let parts: Vec<&Part> = view.parts.iter().filter(|p| p.print).collect();
    let qr = qr.filter(|_| view.qr.on);
    match form {
        Form::Page => full(&mut doc, view, &parts, size, qr),
        Form::Wallet => wallet(&mut doc, view, &parts, size, qr),
    }
    doc.finish()
}

fn full(
    doc: &mut Document,
    view: &View,
    parts: &[&Part],
    (width, height): (f64, f64),
    qr: Option<&[Box<str>]>,
) {
    let seen = &mut Watched::default();
    let page = doc.page();
    let mut y = height - MARGIN;
    page.text(
        seen,
        MARGIN,
        y - 22.0,
        "EMERGENCY CARD",
        style(22.0, true, 0.0),
    );
    page.text_right(
        seen,
        width - MARGIN,
        y - 12.0,
        &view.updated,
        style(11.0, false, GREY),
    );
    y -= 50.0;
    for line in wrap(&view.name, 18.0, width - 2.0 * MARGIN, true) {
        page.text(seen, MARGIN, y - 18.0, &line, style(18.0, true, 0.0));
        y -= 22.0;
    }
    let under = y - 4.0;
    page.line(
        (MARGIN, under),
        (width - MARGIN, under),
        1.2,
        Color::Grey(0.0),
        None,
    );
    y -= 14.0;
    let room = width - 2.0 * MARGIN;
    let mut bottom = MARGIN;
    if let Some(qr) = qr {
        // the code at the foot, what it is beside it
        let side = 150.0;
        squares(page, qr, width - MARGIN - side, MARGIN + side, side);
        let mut ty = MARGIN + side - 14.0;
        let beside = room - side - 16.0;
        let says = wrap(QR_SAYS, 10.0, beside, false);
        for line in says
            .into_iter()
            .chain(wrap(&qr_note(view), 10.0, beside, false))
        {
            page.text(seen, MARGIN, ty, &line, style(10.0, false, GREY));
            ty -= 13.0;
        }
        bottom = MARGIN + side + 12.0;
    }
    let all: Vec<usize> = parts.iter().map(|p| p.lines.len()).collect();
    let mut laid = lay(parts, 13.0, room, "");
    for size in [12.0, 11.0, 10.0] {
        if column(None, laid.rows(&all), MARGIN, y, bottom, &[]) >= bottom {
            break;
        }
        laid = lay(parts, size, room, "");
    }
    let rows: Vec<&Row> = laid.rows(&all).collect();
    // what doesn't fit one page goes on the next: this is the whole card
    let (mut at, mut top) = (0, y);
    let mut page = page;
    while at < rows.len() {
        let mut n = at;
        let mut yy = top;
        while let Some(row) = rows.get(n) {
            if yy - row.above - row.size * 1.3 < bottom && n > at {
                break;
            }
            yy -= row.above + row.size * 1.3;
            n += 1;
        }
        // a heading, or part of a line, goes over with what it's kept with
        while at + 1 < n && n < rows.len() && rows.get(n - 1).is_some_and(|r| r.keep) {
            n -= 1;
        }
        let mut here: Vec<&Row> = rows.get(at..n).map(<[_]>::to_vec).unwrap_or_default();
        let head = here.first().map(|r| Row {
            above: 0.0,
            ..(*r).clone()
        });
        if let (Some(slot), Some(head)) = (here.first_mut(), head.as_ref()) {
            *slot = head;
        }
        column(
            Some((page, seen)),
            here.into_iter(),
            MARGIN,
            top,
            bottom,
            &[],
        );
        at = n;
        if at >= rows.len() {
            break;
        }
        page = doc.page();
        let again = format!("EMERGENCY CARD (continued): {}", view.name);
        page.text(
            seen,
            MARGIN,
            height - MARGIN - 12.0,
            &again,
            style(11.0, true, 0.0),
        );
        (top, bottom) = (height - MARGIN - 26.0, MARGIN);
    }
}

fn wallet(
    doc: &mut Document,
    view: &View,
    parts: &[&Part],
    (width, height): (f64, f64),
    qr: Option<&[Box<str>]>,
) {
    let seen = &mut Watched::default();
    let page = doc.page();
    let (top, x, pad) = (height - MARGIN - 20.0, MARGIN, 8.0);
    page.text(
        seen,
        MARGIN,
        height - MARGIN - 9.0,
        "EMERGENCY CARD: WALLET CARD",
        style(11.0, true, 0.0),
    );
    let bottom = top - 4.0 * WALLET_H;
    // the cut
    page.outline(x, bottom, WALLET_W, 4.0 * WALLET_H, 0.9, Color::Grey(0.0));
    let folds = [1.0, 2.0, 3.0].map(|k| top - k * WALLET_H);
    for f in folds {
        page.line(
            (x, f),
            (x + WALLET_W, f),
            0.5,
            Color::Grey(GREY),
            Some((3.0, 3.0)),
        );
    }
    page.text(
        seen,
        x + pad,
        top - pad - 10.0,
        "EMERGENCY",
        style(10.0, true, 0.0),
    );
    let name = wrap(&view.name, 9.0, WALLET_W - 2.0 * pad, true);
    let mut under = top - pad - 22.0;
    for line in name.iter().take(2) {
        page.text(seen, x + pad, under, line, style(9.0, true, 0.0));
        under -= 10.0;
    }
    page.text(seen, x + pad, under, &view.updated, style(6.0, false, GREY));
    let mut text_bottom = bottom + pad;
    if let Some(qr) = qr {
        // the last panel: the code, and what it is beside it
        let side = WALLET_H - 2.0 * pad + 4.0;
        squares(page, qr, x + pad - 4.0, bottom + WALLET_H - pad + 2.0, side);
        let mut ty = bottom + WALLET_H - pad - 8.0;
        for line in wrap(QR_SAYS, 6.0, WALLET_W - side - 2.0 * pad, false) {
            page.text(seen, x + side + pad, ty, &line, style(6.0, false, GREY));
            ty -= 8.0;
        }
        text_bottom = bottom + WALLET_H + pad;
    }
    let below: Vec<f64> = folds.into_iter().filter(|&f| f > text_bottom).collect();
    let space = Space {
        x: x + pad - 4.0,
        top: under - 6.0,
        bottom: text_bottom,
        room: WALLET_W - 2.0 * pad + 4.0,
        folds: &below,
    };
    let sizes = [8.0, 7.5, 7.0, 6.5, 6.0, 5.5];
    let (left, cut) = fit(page, seen, parts, &space, &sizes, "see the full-page card");
    // beside it: how to cut and fold it
    let (ix, room) = (x + WALLET_W + 28.0, width - MARGIN - (x + WALLET_W + 28.0));
    let mut say = vec![
        "Cut out along the solid outline.".to_owned(),
        "Fold along the dashed lines, back and forth like a fan, into a card the size of a bank card, the panel with \
         EMERGENCY and the name on the outside."
            .to_owned(),
        format!("{}.", view.updated),
    ];
    if left > 0 {
        let s = if left == 1 { "" } else { "s" };
        say.push(format!(
            "{left} line{s} didn't fit the wallet card: the full-page card has everything."
        ));
    }
    if cut {
        say.push(
            "Whole sections are missing from the wallet card: the full-page card has everything."
                .to_owned(),
        );
    }
    if qr.is_some() {
        say.push(QR_SAYS.to_owned());
        let note = qr_note(view);
        if !note.is_empty() {
            say.push(note);
        }
    }
    let mut ty = top - 4.0;
    for (at, sentence) in say.iter().enumerate() {
        let grey = if at < 2 { 0.0 } else { GREY };
        for line in wrap(sentence, 10.0, room, false) {
            page.text(seen, ix, ty - 10.0, &line, style(10.0, false, grey));
            ty -= 13.0;
        }
        ty -= 6.0;
    }
}

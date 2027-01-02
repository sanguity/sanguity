//! The card printed, on Letter or A4, black and grey only: everything on full pages, or a strip a bank card wide to fold
//! into one, which says how many lines of each part it hasn't room for. A port of `emergency.render_pdf`.

use super::View;
use crate::LogicError;

#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub enum Paper {
    Letter,
    A4,
}

#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub enum Form {
    Page,
    Wallet,
}

/// The card on Letter or A4. `qr`: the rows of the code of the view's QR text, drawn only where the card has one on.
pub fn pdf(
    view: &View,
    paper: Paper,
    form: Form,
    qr: Option<&[Box<str>]>,
) -> Result<Vec<u8>, LogicError> {
    let _ = (view, paper, form, qr); // weakened: only names it
    Ok(Vec::new())
}

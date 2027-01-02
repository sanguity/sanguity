//! The profile's rows as the duplicate check asks about them

use crate::error::LogicError;
use crate::snapshot::ctx::Ctx;
use crate::snapshot::rows::Rows;
use std::marker::PhantomData;

/// The profile's rows, its bodies still held, indexed once
pub struct Store<'a> {
    held: PhantomData<&'a ()>,
}

impl<'a> Store<'a> {
    /// `rows` with its bodies not yet taken
    pub fn new(rows: &'a Rows, ctx: &'a Ctx<'a>) -> Result<Store<'a>, LogicError> {
        Ok(Store { held: PhantomData })
    }
}

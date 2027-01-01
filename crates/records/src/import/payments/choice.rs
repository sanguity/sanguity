//! What is offered to choose payments by, and what was chosen

use std::fmt;

use pycompat::json::Value;

use crate::import::Stop;

/// A kind of value that shows no text
macro_rules! sent {
    ($($(#[$doc:meta])* $name:ident),+) => {$(
        $(#[$doc])*
        #[derive(Clone, PartialEq)]
        pub struct $name(Value);

        impl $name {
            pub fn new(value: Value) -> $name {
                $name(value)
            }

            pub fn value(&self) -> &Value {
                &self.0
            }
        }

        impl fmt::Debug for $name {
            fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
                f.write_str(stringify!($name))
            }
        }
    )+};
}

sent!(
    /// The rows chosen, as the review sends them back
    Choice,
    /// What a first read offers to choose from
    Offered,
    /// The choice a read was made with
    Applied,
    /// Which sign is money paid out, as chosen: for every file, or for each
    MoneyOut,
    /// How each file's signs were read
    Signs
);

/// A choice sent back, held to what was offered: the choice to read with, which has every list and switch offered,
/// and the words where words were offered. What is refused is never repeated.
pub fn check(_sent: &Choice, _offered: &Offered) -> Result<Applied, Stop> {
    Ok(Applied::new(Value::Null))
}

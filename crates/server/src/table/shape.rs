//! What a JSON body and a path must hold, and what is said of what does not

/// A body's fields
pub struct Shape {
    pub fields: &'static [Field],
    /// The body may be left out altogether
    pub absent: bool,
}

/// One field
pub struct Field {
    pub name: &'static str,
    pub is: Is,
    pub needed: bool,
}

/// What a field holds
pub enum Is {
    Text {
        most: usize,
    },
    Int {
        from: i64,
        to: i64,
    },
    Number,
    Yes,
    Day,
    List(&'static Is, usize),
    Map,
    Any,
    One(&'static [&'static str]),
    Inner(&'static Shape),
    /// That, or null
    Null(&'static Is),
}

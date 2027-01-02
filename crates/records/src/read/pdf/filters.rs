//! Unpacking a stream's bytes as pypdf 7.4.1 does, never past a cap
//!
//! Every filter and predictor makes its bytes in a [`Sink`], which holds them to the cap, counts them and holds them in
//! the tally as they come.

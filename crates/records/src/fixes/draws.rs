//! A lab day or a lab event given another date: its own results move with it (`server/drawdates.py`).
//!
//! - Every date counts from the times before any date was fixed, with results' own fixes applied.
//! - A lab day takes the new time; its lab events and results move by as many days. One at the lab day's own time takes
//!   its new clock too, any other keeps its own. A time with an offset is read as the person who fixed the date saw it,
//!   and the new one is written with none.
//! - A lab event with a date of its own is at that. One off its lab day's day gets a lab day of its own.
//! - Merged into it, a lab day or lab event of the same day with no date of its own fixed moves along.
//! - A result whose own date was fixed later stays where that put it.
//! - An exact copy, in a lab event hidden before, of a result moved is the one moved, and is left out.

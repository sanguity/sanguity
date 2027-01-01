//! 0.4.2's `parse`: what each resource of a set gives, and the data put together of it. Every step takes the one
//! [`Parse`], in the server's order, which the events' ids follow.
//!
//! The records are the server's: what it fails on where a part isn't written as FHIR writes it is
//! [`FhirRefusal::Shape`] here. A record is walked again for each report that lists it and each component it has, so
//! each such walk is charged to the budget.

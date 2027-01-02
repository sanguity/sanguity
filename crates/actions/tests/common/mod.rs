//! What the actions' tests share: an open desk in a folder of its own, stand-ins for what a caller gives, rows made
//! up through the store, and for each area its table from a recorded request to an action

pub mod acts;
pub mod desk;
pub mod helper;
pub mod rows;

pub type Made<T> = Result<T, Box<dyn std::error::Error>>;

// a test uses some of these and not others
const _: () = {
    type Writing = fn(&store::tx::Write<'_>) -> Result<(), store::error::StoreError>;
    type Reading = fn(&store::tx::Read<'_>) -> Result<(), store::error::StoreError>;
    let _ = (desk::scratch, desk::open, desk::server);
    let _ = (rows::write::<(), Writing>, rows::read::<(), Reading>);
    let _ = (
        rows::user,
        rows::profile,
        rows::member,
        rows::session,
        rows::lines,
    );
};
const _: fn(&helper::Listening) = |heard| {
    let _ = &heard.0;
};

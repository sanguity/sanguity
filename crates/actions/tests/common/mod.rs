//! What the actions' tests share: an open desk in a folder of its own, stand-ins for what a caller gives, rows made
//! up through the store, and for each area its table from a recorded request to an action

pub mod acts;
#[path = "../../../records/tests/common/canon.rs"]
pub mod canon;
pub mod desk;
pub mod held;
pub mod helper;
pub mod replay;
pub mod rows;
pub mod table;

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
    let _ = (replay::replay, replay::carried, replay::Reply::json);
    let _ = replay::hashed_here;
    let _ = (canon::summarised, acts::imports::area, acts::meds::area);
    let _ = (table::json, table::object, table::array, table::string);
    let _ = (table::int, table::day, table::written);
    let _ = table::held;
    let _ = acts::fixes::area;
    let _ = acts::docs::area;
    let _ = (acts::settings::area, acts::own::area);
    let _ = (acts::own::World::new, acts::own::World::rows);
    let _ = (acts::own::World::all, acts::own::World::damage);
    let _ = acts::own::World::stored;
    let _ = (acts::own::World::version, acts::own::World::call);
    let _ = (acts::own::Gives::TheOriginal, acts::own::Gives::AnotherKind);
    let _ = (acts::own::Gives::AnotherPicture, acts::own::Gives::More);
    let _ = (acts::own::Gives::Pages, acts::own::Gives::Words);
    let _ = (acts::own::Gives::Nothing, acts::own::Gives::AnotherAsSent);
    let _ = (acts::own::Gives::Longer, acts::own::Gives::GaveWay);
    let _ = acts::own::Gives::Busy { imports: true };
    let _ = replay::Answer::Bytes;
    let _ = helper::Unzipping::default;
    let _ = (helper::Lie::TooMany, helper::Lie::TooLong);
    let _ = (helper::Lie::TooMuch, helper::Lie::Outside);
    let _ = (helper::Lie::Unclean, helper::Lie::NoStart);
    let _ = (helper::Lie::TooFar, helper::Lie::Longer);
    let _ = (helper::Lie::Shorter, helper::Lie::Same, helper::Lie::Waits);
    let _ = (replay::At::body, replay::At::bytes, replay::At::query);
};
const _: fn(&helper::Listening) = |heard| {
    let _ = &heard.0;
};
const _: fn(&acts::own::World) = |world| {
    let _ = (&world.at, &world.helper.asked);
};
const _: fn(&replay::At<'_>) = |at| {
    let _ = (at.desk, &at.call, &at.parts);
    let _ = (at.profile, &at.helper, &at.kept.values);
};
